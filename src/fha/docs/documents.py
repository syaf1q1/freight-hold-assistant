"""Turn PDF files into documents linked to jobs.

- A scanned file can be a bundle: a new document starts at each page with a recognised title;
  a page without a title continues the document before it.
- Each document is linked to a job by the strongest evidence it carries, in this order:
  job number, customs declaration number, permit number, B/L, container, invoice number (through
  the packing list that names the same invoice), and last the file name. OCR damage is tolerated
  by a small edit distance against the known numbers (containers must still pass the check digit).
- Conflicting links are reported, never silently resolved.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..ingest.link import Dataset
from ..ingest.parse import container_valid, normalise_job
from .classify import page_type
from .extract import Fields, extract
from .reader import Page, UnsafeFile, read_pdf

LOW_CONFIDENCE = 0.85


@dataclass
class Document:
    doc_id: str  # "<file>#p<first>-<last>"
    file: str
    pages: list[int]
    doc_type: str
    method: str  # text / ocr
    confidence: float
    text: str  # raw page text (personal data: local only, masked before any model/index)
    fields: Fields
    job: str | None = None
    link_evidence: list[str] = field(default_factory=list)
    link_conflict: list[str] = field(default_factory=list)
    id_card_pages: list[int] = field(default_factory=list)
    unreadable: bool = False


def _lev(a: str, b: str, limit: int = 2) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


class Linker:
    def __init__(self, ds: Dataset):
        self.ds = ds
        self.decl = {s.customs.form_no: j for j, s in ds.shipments.items() if s.customs}
        self.permit = {p.permit_no: j for j, s in ds.shipments.items() for p in s.permits}
        self.invoice: dict[str, str] = {}

    def _fuzzy(self, text: str, known: dict[str, str] | dict[str, list[str]], length: int, check_digit=False) -> list[str]:
        out = []
        tokens = set(re.findall(rf"[A-Z0-9]{{{length - 1},{length + 1}}}", re.sub(r"[\s\-/]", "", text.upper())))
        tokens |= set(re.findall(rf"\b[A-Z0-9]{{{length - 1},{length + 1}}}\b", text.upper()))
        for tok in tokens:
            if tok in known:
                continue  # exact hits are handled separately
            close = [k for k in known if _lev(tok, k) <= 1 + (length >= 11)]
            if len(close) == 1 and (not check_digit or container_valid(close[0])):
                hit = known[close[0]]
                out.extend(hit if isinstance(hit, list) else [hit])
        return out

    def link(self, doc: Document, file_hint: str) -> None:
        f, votes, evidence = doc.fields, Counter(), []

        def vote(jobs, why, weight):
            for j in jobs:
                if j in self.ds.shipments:
                    votes[j] += weight
                    evidence.append(f"{why} -> {j}")

        vote(f.jobs, "job number", 5)
        if f.decl_no:
            vote([self.decl[f.decl_no]] if f.decl_no in self.decl else [], f"declaration {f.decl_no}", 5)
        for pn in re.findall(r"PRM\d{6}", doc.text):
            vote([self.permit[pn]] if pn in self.permit else [], f"permit {pn}", 5)
        vote([self.ds.by_bl[b] for b in f.bls if b in self.ds.by_bl], "B/L", 4)
        for c in f.containers:
            vote(self.ds.by_container.get(c, []), f"container {c}", 3)
        if f.invoice_no and f.invoice_no in self.invoice:
            vote([self.invoice[f.invoice_no]], f"invoice {f.invoice_no} (via packing list)", 3)
        if not votes and doc.method == "ocr":  # OCR damage: nearest known number
            vote(self._fuzzy(doc.text, self.ds.by_bl, 12), "B/L (OCR, approximate)", 2)
            vote(self._fuzzy(doc.text, self.ds.by_container, 11, check_digit=True), "container (OCR, approximate)", 2)
            vote(self._fuzzy(doc.text, {j: j for j in self.ds.shipments}, 8), "job number (OCR, approximate)", 2)
        hint = normalise_job(file_hint) or self.ds.by_bl.get(re.sub(r"^[A-Z]+_", "", file_hint.split(".")[0]))
        if hint and not votes:
            vote([hint], f"file name {file_hint}", 1)
        if votes:
            best, score = votes.most_common(1)[0]
            doc.job = best
            doc.link_evidence = sorted(set(evidence))
            doc.link_conflict = sorted(j for j, v in votes.items() if j != best and v >= 3)


def segment(pages: list[Page]) -> list[list[Page]]:
    groups: list[list[Page]] = []
    for p in pages:
        t = "ID_CARD" if p.id_card else page_type(p.text)
        if groups and t == "UNKNOWN" and not groups[-1][-1].id_card:
            groups[-1].append(p)
        else:
            groups.append([p])
    return groups


def read_documents(doc_dir: Path, ds: Dataset, cache_dir: Path | None = None, only: list[Path] | None = None) -> tuple[list[Document], list[str]]:
    docs: list[Document] = []
    problems: list[str] = []
    for path in only if only is not None else sorted(doc_dir.glob("*")):
        try:
            pages = read_pdf(path, cache_dir)
        except (UnsafeFile, RuntimeError) as exc:  # unsafe or broken file: skipped and reported
            problems.append(f"{path.name}: skipped ({exc})")
            continue
        for group in segment(pages):
            first = group[0]
            if first.id_card:
                docs.append(Document(f"{path.name}#p{first.page}", path.name, [first.page], "ID_CARD", first.method,
                                     first.confidence, "", Fields("ID_CARD"), id_card_pages=[first.page]))
                continue
            text = "\n".join(p.text for p in group)
            dtype = page_type(first.text)
            conf = min(p.confidence for p in group)
            docs.append(Document(
                f"{path.name}#p{first.page}-{group[-1].page}", path.name, [p.page for p in group], dtype,
                first.method, conf, text, extract(dtype, text, [b for p in group[:1] for b in p.boxes] or None),
                unreadable=first.method == "ocr" and (conf < 0.8 or len(text) < 40)))
    linker = Linker(ds)
    # first pass: packing lists and B/L-carrying docs teach the invoice -> job map
    for d in docs:
        if d.doc_type != "ID_CARD":
            linker.link(d, d.file)
            if d.job and d.fields.invoice_no and d.doc_type == "PACKING_LIST":
                linker.invoice.setdefault(d.fields.invoice_no, d.job)
    for d in docs:  # second pass: invoices link through the packing list's invoice number
        if d.doc_type != "ID_CARD" and (d.job is None or d.doc_type == "INVOICE"):
            linker.link(d, d.file)
    # ID card pages inside a bundle belong to the bundle's job (needed for retention/deletion only)
    by_file = {}
    for d in docs:
        if d.job:
            by_file.setdefault(d.file, d.job)
    for d in docs:
        if d.doc_type == "ID_CARD":
            d.job = by_file.get(d.file)
    return docs, problems
