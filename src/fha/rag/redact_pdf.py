"""Redacted copies of closed-case PDFs, so a citation link can open the page without showing personal data.

Personal values are found by the privacy gateway on the case text, then removed from the PDF with PyMuPDF
redaction (the text is deleted, not just covered). The result is re-read and checked; a copy that still shows
personal data is not written.
"""
from __future__ import annotations

from pathlib import Path

import pymupdf


def redact_case(src: Path, dst: Path, gw, use_local_model: bool = False) -> int:
    """Returns the number of areas removed. Raises ValueError if the redacted copy still leaks."""
    removed = 0
    with pymupdf.open(src) as pdf:
        full = "\n".join(p.get_text() for p in pdf)
        spans, _ = gw.find(full, use_local_model=use_local_model)
        values = sorted({s.value.strip() for s in spans if len(s.value.strip()) >= 3}, key=len, reverse=True)
        for page in pdf:
            for v in values:
                for rect in page.search_for(v):
                    page.add_redact_annot(rect, fill=(0, 0, 0))
                    removed += 1
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE)
        after = "\n".join(p.get_text() for p in pdf)
        left = gw.leaks(after)
        if left:
            raise ValueError(f"{src.name}: redacted copy still shows {sorted({s.kind for s in left})}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        pdf.save(dst, garbage=4, deflate=True)
    return removed
