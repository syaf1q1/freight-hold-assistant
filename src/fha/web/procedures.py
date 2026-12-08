"""Admin: add a new version of a procedure document.

Safe file handling: only PDFs (magic bytes and PyMuPDF must open it), at most 10 MB, the file name is made by
the server (never taken from the upload), and the register is rewritten atomically. The previous Current
version is marked Superseded, so search and answers use only the new one after `rag-build`.
"""
from __future__ import annotations

import csv
import io
import os
import re
from datetime import date
from pathlib import Path

import pymupdf

from ..rag.chunks import read_register

MAX_BYTES = 10 * 1024 * 1024
DOC_CODE = re.compile(r"[A-Z]{2,4}(-[A-Z]{2,4})?-\d{2}")
FIELDS = ["doc_code", "version", "title", "effective_date", "status", "file"]


class UploadError(Exception):
    pass


def add_version(proc_dir: Path, doc_code: str, version: str, title: str, effective: date, data: bytes) -> str:
    doc_code, version, title = doc_code.strip().upper(), version.strip(), " ".join(title.split())
    if not DOC_CODE.fullmatch(doc_code):
        raise UploadError("document code must look like SOP-IMP-04 or POL-01")
    if not version.isdigit():
        raise UploadError("version must be a whole number")
    if not 3 <= len(title) <= 120:
        raise UploadError("title must have 3 to 120 characters")
    if len(data) > MAX_BYTES:
        raise UploadError("file is larger than 10 MB")
    if not data.startswith(b"%PDF-"):
        raise UploadError("file is not a PDF")
    try:
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if pdf.page_count == 0 or pdf.needs_pass:
                raise UploadError("PDF has no pages or is password protected")
    except UploadError:
        raise
    except Exception:
        raise UploadError("PDF could not be read") from None

    rows = read_register(proc_dir)
    same = [r for r in rows if r["doc_code"] == doc_code]
    if any(int(r["version"]) >= int(version) for r in same if r["version"].isdigit()):
        raise UploadError(f"version {version} is not newer than the versions already registered")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")[:40]
    name = f"{doc_code}_v{version}_{slug}.pdf"
    target = proc_dir / name
    if target.exists():
        raise UploadError("a file with that name already exists")

    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    for r in same:
        if r["status"].strip().lower() == "current":
            r["status"] = "Superseded"
    rows.append({"doc_code": doc_code, "version": version, "title": title,
                 "effective_date": effective.strftime("%d/%m/%Y"), "status": "Current", "file": name})
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    reg = proc_dir / "PROCEDURE_REGISTER.csv"
    tmp = reg.with_suffix(".tmp")
    tmp.write_text(buf.getvalue(), encoding="utf-8")
    os.replace(tmp, reg)
    return name
