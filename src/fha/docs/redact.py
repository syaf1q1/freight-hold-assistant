"""Redact page images for the staff evidence viewer. Images never go to a model; this makes the
picture a person sees in the app as safe as the text the model sees.

Rules (plain code, no model):
1. ID card page -> the whole page is blacked out.
2. An OCR line that contains personal data (the privacy gateway changes it) -> black box.
3. Ink that OCR could not read as text (signatures, handwriting, stamps, photos) -> black box.
"""

from __future__ import annotations

import cv2
import numpy as np

from ..privacy.gateway import PrivacyGateway
from .reader import Box


def _ink_outside_text(img: np.ndarray, boxes: list[Box], pad: int = 6, min_area: int = 400) -> list[tuple[int, int, int, int]]:
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    ink = (gray < 140).astype(np.uint8)
    for b in boxes:  # remove what OCR read as text
        ink[max(0, int(b.y0) - pad):int(b.y1) + pad, max(0, int(b.x0) - pad):int(b.x1) + pad] = 0
    ink = cv2.dilate(ink, np.ones((15, 15), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(ink)
    out = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area >= min_area and not (w > img.shape[1] * 0.9 or h > img.shape[0] * 0.9):  # skip page borders
            out.append((x, y, x + w, y + h))
    return out


def redact(img: np.ndarray, boxes: list[Box], gw: PrivacyGateway, id_card: bool = False) -> tuple[np.ndarray, dict]:
    out = img.copy()
    if id_card:
        out[:] = 0
        cv2.putText(out, "ID CARD COPY REMOVED", (40, out.shape[0] // 2), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 4)
        return out, {"id_card": 1}
    counts = {"text_lines": 0, "unreadable_ink": 0}
    # find personal data on the whole page (labels in one box give context to values in the next),
    # then black out every box a finding touches; plus any box that holds personal data on its own
    joined, offsets, pos = [], [], 0
    for b in boxes:
        offsets.append((pos, pos + len(b.text)))
        joined.append(b.text)
        pos += len(b.text) + 1
    page_text = "\n".join(joined)
    spans, _ = gw.find(page_text, use_local_model=False, ocr=True)
    hit = {i for i, (a, z) in enumerate(offsets) for s in spans if a < s.end and s.start < z}
    hit |= {i for i, b in enumerate(boxes) if gw.leaks(b.text) or gw.dictionary.fuzzy_lines(b.text)}
    for i in sorted(hit):
        b = boxes[i]
        cv2.rectangle(out, (int(b.x0) - 4, int(b.y0) - 4), (int(b.x1) + 4, int(b.y1) + 4), (0, 0, 0), -1)
        counts["text_lines"] += 1
    for x0, y0, x1, y1 in _ink_outside_text(img, boxes):
        cv2.rectangle(out, (x0, y0), (x1, y1), (0, 0, 0), -1)
        counts["unreadable_ink"] += 1
    return out, counts


def redacted_page_png(path, page_no: int, gw: PrivacyGateway, cache_dir=None, dpi: int = 200) -> bytes:
    """PNG of one page as staff may see it: turned upright, personal data and unreadable ink blacked out.
    Text-layer pages are redacted using the text positions PyMuPDF gives for each line."""
    from .reader import Box, check_pdf, ocr_image, read_pdf, render

    doc = check_pdf(path)
    page = read_pdf(path, cache_dir)[page_no - 1]
    img = render(doc[page_no - 1], dpi)
    if page.method == "ocr":
        img = np.rot90(img, page.rotation // 90).copy()
        boxes = page.boxes or ([] if page.id_card else ocr_image(img))
    else:
        scale = dpi / 72
        boxes = []
        for block in doc[page_no - 1].get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                text = "".join(s["text"] for s in line["spans"])
                x0, y0, x1, y1 = line["bbox"]
                boxes.append(Box(text, 1.0, x0 * scale, y0 * scale, x1 * scale, y1 * scale))
    out, _ = redact(img, boxes, gw, id_card=page.id_card)
    ok, png = cv2.imencode(".png", cv2.cvtColor(out, cv2.COLOR_RGB2BGR))
    return png.tobytes()
