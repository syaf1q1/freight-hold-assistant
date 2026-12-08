"""Read PDF pages: text layer when there is one, otherwise local OCR (RapidOCR, ONNX, on this machine).

Scans can be rotated by 90/180/270 degrees inside the image, so a page whose first OCR pass is weak
is tried at the other rotations and the best reading is kept. OCR results are cached per page in
DATA_DIR/ocr_cache (local only; never committed).
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pymupdf

from .classify import is_id_card

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_PAGES = 30


@dataclass
class Box:
    text: str
    conf: float
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass
class Page:
    file: str
    page: int  # 1-based
    method: str  # "text" or "ocr"
    rotation: int  # degrees the image was turned to read it
    text: str
    confidence: float  # mean OCR confidence, 1.0 for a text layer
    boxes: list[Box] = field(default_factory=list)  # OCR line boxes in the rotated image (pixels)
    id_card: bool = False  # ID card copy: text and boxes are dropped, never cached or shown


class UnsafeFile(Exception):
    pass


def check_pdf(path: Path) -> pymupdf.Document:
    """Safe file handling: size, real PDF header, page count, no encryption."""
    if path.suffix.lower() != ".pdf":
        raise UnsafeFile("not a .pdf file")
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise UnsafeFile(f"file too large ({size} bytes)")
    with open(path, "rb") as f:
        if f.read(5) != b"%PDF-":
            raise UnsafeFile("not a PDF (bad header)")
    doc = pymupdf.open(path)
    if doc.needs_pass or doc.is_encrypted:
        raise UnsafeFile("encrypted PDF")
    if doc.page_count > MAX_PAGES:
        raise UnsafeFile(f"too many pages ({doc.page_count})")
    return doc


_ocr = None
_ocr_lock = threading.Lock()


def _engine():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
    return _ocr


def render(page: pymupdf.Page, dpi: int = 200) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3).copy()


def ocr_image(img: np.ndarray) -> list[Box]:
    with _ocr_lock:
        result, _ = _engine()(img)
    boxes = []
    for pts, text, conf in result or []:
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        boxes.append(Box(text, float(conf), min(xs), min(ys), max(xs), max(ys)))
    boxes.sort(key=lambda b: (round(b.y0 / 12), b.x0))  # reading order: rows, then left to right
    return boxes


def _vertical_share(boxes: list[Box]) -> float:
    """Share of text lines standing upright: a sign the page is turned 90 degrees."""
    long_ = [b for b in boxes if len(b.text) >= 4]
    if not long_:
        return 0.0
    return sum((b.y1 - b.y0) > 1.5 * (b.x1 - b.x0) for b in long_) / len(long_)


def _score(boxes: list[Box]) -> float:
    # text read from upright lines counts fully; text read along vertical lines is usually a turned page
    return sum(b.conf * len(b.text) for b in boxes) * (1 - 0.7 * _vertical_share(boxes))


def best_rotation(img: np.ndarray) -> tuple[int, list[Box]]:
    """OCR upright first; if the reading is weak or the lines stand vertically, try 90/180/270."""
    boxes = ocr_image(img)
    best = (0, boxes)
    mean = sum(b.conf for b in boxes) / len(boxes) if boxes else 0
    if len(boxes) >= 8 and mean >= 0.85 and _vertical_share(boxes) < 0.5:
        return best
    cands = [best]
    for k in (1, 2, 3):  # np.rot90 turns counter-clockwise
        cands.append((90 * k, ocr_image(np.rot90(img, k).copy())))
    top = max(_score(c[1]) for c in cands)
    # the OCR can often read a page that is upside down line by line, so 90 and 270 (or 0 and 180)
    # score alike; among near-equal readings prefer the one with a document title at the top
    close = [c for c in cands if _score(c[1]) >= top * 0.9]
    from .classify import page_type
    titled = [c for c in close if page_type("\n".join(boxes_to_text(c[1]).splitlines()[:2])) != "UNKNOWN"]
    pool = titled or close
    return max(pool, key=lambda c: _score(c[1]))


def boxes_to_text(boxes: list[Box]) -> str:
    lines, current, last_row = [], [], None
    for b in boxes:
        row = round(b.y0 / 12)
        if last_row is not None and row != last_row:
            lines.append("  ".join(current))
            current = []
        current.append(b.text)
        last_row = row
    if current:
        lines.append("  ".join(current))
    return "\n".join(lines)


def _drop_id_card(page: Page) -> Page:
    return Page(page.file, page.page, page.method, page.rotation, "[ID CARD COPY REMOVED]", page.confidence, [], True)


def read_pdf(path: Path, cache_dir: Path | None = None) -> list[Page]:
    doc = check_pdf(path)
    pages = []
    for i, p in enumerate(doc, start=1):
        text = p.get_text().strip()
        if len(text) > 20:
            pages.append(Page(path.name, i, "text", 0, text, 1.0))
            continue
        key = None
        if cache_dir is not None:
            key = hashlib.sha256(path.read_bytes() + str(i).encode()).hexdigest()[:32]
            cached = cache_dir / f"{key}.json"
            if cached.exists():
                d = json.loads(cached.read_text(encoding="utf-8"))
                d["boxes"] = [Box(**b) for b in d["boxes"]]
                page = Page(**d)
                if not page.id_card and is_id_card(page.text):  # scrub caches written before this check
                    page = _drop_id_card(page)
                    cached.write_text(json.dumps(asdict(page)), encoding="utf-8")
                pages.append(page)
                continue
        rotation, boxes = best_rotation(render(p))
        conf = sum(b.conf for b in boxes) / len(boxes) if boxes else 0.0
        page = Page(path.name, i, "ocr", rotation, boxes_to_text(boxes), round(conf, 3), boxes)
        if is_id_card(page.text):
            page = _drop_id_card(page)
        if key:
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / f"{key}.json").write_text(json.dumps(asdict(page)), encoding="utf-8")
        pages.append(page)
    return pages
