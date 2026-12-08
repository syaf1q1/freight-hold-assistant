"""Split procedures and closed cases into citable chunks (document, section, page).

Procedures: only versions marked Current in PROCEDURE_REGISTER.csv are indexed; superseded files are listed so
an answer can say they were skipped. Each numbered item ("3.2 ...") is one chunk, prefixed with its section
heading; text in a section before its first item (tables) is a chunk of its own.
Closed cases: masked by the privacy gateway before anything else happens to them. One chunk per numbered
section. Cases with a "Supervisor note: do not repeat" are flagged bad practice; "TBC" / "not recorded"
sections are flagged incomplete.
"""
from __future__ import annotations

import csv
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import pymupdf

FOOTER = re.compile(r"^(Selat Bestari Logistics \|.*|Fictional document for a training exercise\..*|Page \d+ of \d+)$")
SECTION = re.compile(r"^(\d{1,2})\.\s+(\S.*)$")
ITEM = re.compile(r"^(\d{1,2}\.\d{1,2})\s+(\S.*)$")
INCOMPLETE = re.compile(r"TBC - handler left|not recorded", re.I)


@dataclass
class Chunk:
    id: str
    kind: str                 # procedure / case
    doc: str                  # SOP-IMP-04 / CC-2025-001
    version: str              # "3" for procedures, "" for cases
    title: str
    section: str              # "3.2" / "3" / case section "4"
    section_title: str
    page: int
    text: str                 # masked for cases; procedures hold no personal data
    file: str
    meta: dict = field(default_factory=dict)

    def cite(self) -> str:
        v = f" v{self.version}" if self.version else ""
        return f"{self.doc}{v}, section {self.section} ({self.section_title}), page {self.page}"

    def to_dict(self) -> dict:
        return asdict(self)


def read_register(proc_dir: Path) -> list[dict]:
    with (proc_dir / "PROCEDURE_REGISTER.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["effective"] = datetime.strptime(r["effective_date"], "%d/%m/%Y").date().isoformat()
    return rows


def _lines(page) -> list[str]:
    return [ln.strip() for ln in page.get_text().splitlines() if ln.strip() and not FOOTER.match(ln.strip())]


def procedure_chunks(path: Path, doc: str, version: str, title: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    sec, sec_title = "0", "Header"
    cur: dict | None = None

    def flush():
        nonlocal cur
        if cur and cur["text"].strip():
            n = sum(1 for c in chunks if c.section == cur["section"])
            chunks.append(Chunk(id=f"{doc}-v{version}-{cur['section']}" + (f"-{n}" if n else ""), kind="procedure",
                                doc=doc, version=version, title=title, section=cur["section"],
                                section_title=cur["section_title"], page=cur["page"],
                                text=re.sub(r"\s+", " ", cur["text"]).strip(), file=path.name))
        cur = None

    with pymupdf.open(path) as pdf:
        for pno, page in enumerate(pdf, start=1):
            for ln in _lines(page):
                if pno == 1 and (ln == title or ln.startswith("Document ") or ln.startswith("Supervisor.")):
                    continue
                if m := ITEM.match(ln):
                    flush()
                    cur = {"section": m[1], "section_title": sec_title, "page": pno, "text": ln}
                elif (m := SECTION.match(ln)) and not re.match(r"^\d+\.\d", ln):
                    flush()
                    sec, sec_title = m[1], m[2]
                    cur = {"section": sec, "section_title": sec_title, "page": pno, "text": ""}
                elif cur is not None:
                    if cur["section"] == sec and not cur["text"]:
                        cur["page"] = pno
                    cur["text"] += " " + ln
            # a section's table continues across pages as the same chunk; an item never spans a heading
    flush()
    for c in chunks:
        if c.section == c.section.split(".")[0] and not c.text.startswith(c.section_title):
            c.text = f"{c.section_title}: {c.text}"
        elif "." in c.section:
            c.text = f"{c.section_title} - {c.text}"
    return chunks


def read_procedures(proc_dir: Path) -> tuple[list[Chunk], list[dict]]:
    """(chunks of current versions, register rows of superseded versions)."""
    chunks, superseded = [], []
    for r in read_register(proc_dir):
        if r["status"].strip().lower() != "current":
            superseded.append(r)
            continue
        for c in procedure_chunks(proc_dir / r["file"], r["doc_code"], r["version"], r["title"]):
            c.meta = {"effective": r["effective"], "status": "Current"}
            chunks.append(c)
    return chunks, superseded


CASE_SECTIONS = {"1": "Customer question", "2": "What happened", "3": "Cause found", "4": "Action taken",
                 "5": "Outcome", "6": "Reply sent and lesson"}


def case_chunks(path: Path, mask, index_row: dict | None = None) -> list[Chunk]:
    """mask(str) -> masked str, applied to the whole case before it is split."""
    with pymupdf.open(path) as pdf:
        pages = [_lines(p) for p in pdf]
    raw = "\n".join("\n".join(p) for p in pages)
    masked = mask(raw)
    # page of each line, so sections keep the page they start on (masking keeps line breaks)
    page_of: list[int] = [i for i, p in enumerate(pages, start=1) for _ in p]
    lines = masked.split("\n")
    if len(lines) != len(page_of):
        page_of = [1] * len(lines)
    case_id = path.stem
    meta = dict(index_row or {})
    header = lines[:lines.index(next((l for l in lines if l.startswith("1. ")), lines[-1]))]
    sections: dict[str, dict] = {}
    cur = None
    note = ""
    for ln, pno in zip(lines, page_of):
        if m := re.match(r"^([1-6])\.\s+(.*)$", ln):
            cur = m[1]
            sections[cur] = {"page": pno, "text": []}
        elif ln.startswith("Supervisor note:"):
            note = ln
            if cur:
                sections[cur]["text"].append(ln)
        elif cur:
            sections[cur]["text"].append(ln)
    texts = {k: " ".join(v["text"]).strip() for k, v in sections.items()}
    flags = {"bad_practice": bool(note), "supervisor_note": note,
             "incomplete": [k for k, t in texts.items() if INCOMPLETE.search(t)]}
    meta.update(flags)
    meta["header"] = " | ".join(header[1:])
    out = []
    for k, v in sections.items():
        out.append(Chunk(id=f"{case_id}-{k}", kind="case", doc=case_id, version="", title=f"Closed case {case_id}",
                         section=k, section_title=CASE_SECTIONS.get(k, ""), page=v["page"],
                         text=f"{CASE_SECTIONS.get(k, '')}: {texts[k]}", file=path.name, meta=dict(meta)))
    return out


def read_cases(case_dir: Path, mask) -> list[Chunk]:
    with (case_dir / "CASE_INDEX.csv").open(encoding="utf-8-sig") as f:
        index = {r["case_id"]: r for r in csv.DictReader(f)}
    chunks = []
    for p in sorted(case_dir.glob("CC-*.pdf")):
        row = index.get(p.stem, {})
        chunks += case_chunks(p, mask, {k: row.get(k, "") for k in ("closed_date", "direction", "carrier", "job_no")})
    return chunks
