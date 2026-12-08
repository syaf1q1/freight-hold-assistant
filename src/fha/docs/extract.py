"""Pull the fields needed for linking and mismatch checks out of a page's text (text layer or OCR).

Labels are matched loosely because OCR drops spaces and swaps letters. A value we cannot read is
None, never a guess; the mismatch check treats None as "cannot compare", not as a difference.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from ..ingest.parse import BL_RE, JOB_RE, find_containers

INVOICE_NO = re.compile(r"\b([S5E])[I1lL|]\s?-\s?(\d{2})\s?-\s?(\d{4})\b")  # OCR: S1-26-.., EL-26-..
DECL_NO = re.compile(r"\b(K[12]/\d{2}/[A-Z]{3}/\d{5,8})\b")
NUMBER = r"(\d{1,3}(?:[,.]\d{3})*(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"


@dataclass
class Fields:
    doc_type: str
    jobs: list[str] = field(default_factory=list)
    bls: list[str] = field(default_factory=list)
    containers: list[str] = field(default_factory=list)
    invoice_no: str | None = None
    decl_no: str | None = None
    parties: dict[str, str] = field(default_factory=dict)  # role -> name as written (personal data: local only)
    packages: int | None = None
    gross_kg: Decimal | None = None
    quantity: int | None = None  # units (invoice lines, customs quantity)
    hs_code: str | None = None
    total_value: Decimal | None = None  # invoice total in its currency
    fx_rate: Decimal | None = None  # customs form exchange rate
    status: str | None = None


def to_decimal(text: str | None) -> Decimal | None:
    """'23,175.1' / '23175.10' / '2.332' -> Decimal. A comma before 3 digits is a thousands mark."""
    if not text:
        return None
    s = text.strip()
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", s) or re.fullmatch(r"\d+\.\d+", s) or s.isdigit():
        s = s.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", s) or re.fullmatch(r"\d+,\d+", s):
        s = s.replace(".", "").replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _flat(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text)


def _after_label(text: str, label: str, stop: str) -> str | None:
    """Text on the lines after a label (e.g. CONSIGNEE) up to the next label."""
    m = re.search(rf"(?is)(?:{label})\s*\n(.*?)(?:\n\s*(?:{stop})\b|$)", text)
    if not m:
        return None
    lines = [l.strip() for l in m[1].splitlines() if l.strip()]
    return lines[0] if lines else None


def _below_label(boxes, label: str) -> str | None:
    """OCR pages: the value is the nearest text line under the label, in the same column.
    Scans put two labels side by side ("SELLER   BUYER"), so "the next line" is not enough."""
    keys = [re.sub(r"[^A-Z]", "", k.upper()) for k in label.split("|")]
    for b in boxes:
        flat = re.sub(r"[^A-Z]", "", b.text.upper())
        for key in keys:
            i = flat.find(key)
            if i < 0:
                continue
            width = b.x1 - b.x0
            lx0 = b.x0 + width * i / max(1, len(flat))  # label may share a box with the next label
            lx1 = b.x0 + width * (i + len(key)) / max(1, len(flat))
            height = b.y1 - b.y0
            below = [c for c in boxes if c is not b and c.y0 >= b.y0 + 0.6 * height and c.y0 - b.y1 < 6 * height
                     and c.x0 < lx1 + 40 and c.x1 > lx0 - 10 and abs(c.x0 - lx0) < 120]
            if below:
                best = min(below, key=lambda c: (round(c.y0 / 10), abs(c.x0 - lx0)))
                return best.text.strip()
    return None


def _roles(text: str, boxes=None, **labels: tuple[str, str]) -> dict[str, str]:
    out = {}
    for role, (label, stop) in labels.items():
        value = _below_label(boxes, label) if boxes else None
        value = value or _after_label(text, label, stop)
        if value:
            out[role] = value
    return out


_DIGIT_AS_LETTER = str.maketrans("0158", "OISB")


def fix_ocr_ids(text: str) -> str:
    """OCR reads O as 0 in B/L and container prefixes ("0RCH26000001"): the first 4 characters
    of these numbers are always letters, so digits there are turned back into letters."""
    return re.sub(r"\b([A-Z0-9]{4})(?=\s?-?\d{6,8}\b)",
                  lambda m: m[1].translate(_DIGIT_AS_LETTER) if re.search(r"[A-Z]", m[1]) else m[1], text)


def extract(doc_type: str, text: str, boxes=None) -> Fields:
    t = fix_ocr_ids(_flat(text))
    up = t.upper()
    f = Fields(doc_type)
    f.jobs = list(dict.fromkeys(m.upper() for m in JOB_RE.findall(t)))
    f.bls = list(dict.fromkeys(m.upper() for m in BL_RE.findall(t)))
    f.containers = find_containers(t)
    m = INVOICE_NO.search(t)
    f.invoice_no = f"{'E' if m[1] == 'E' else 'S'}I-{m[2]}-{m[3]}" if m else None
    m = DECL_NO.search(t)
    f.decl_no = m[1] if m else None

    if doc_type == "BL":
        f.parties = _roles(t, boxes, consignee=(r"CONSIGNEE", r"NOTIFY|PORT OF"), shipper=(r"SHIPPER", r"CONSIGNEE"))
        m = re.search(rf"(?is)PACKAGES\s*\n?\s*{NUMBER}", t)
        f.packages = int(to_decimal(m[1])) if m and to_decimal(m[1]) is not None else None
        m = re.search(rf"(?is)GROSS\s*WEIGHT\s*\n?\s*{NUMBER}\s*K", t)
        if not m:  # OCR garbles the header ("GROSS WEIGRT") and puts the value after the table row; a B/L
            # carries one weight, the only figure in KGS (step 11); a figure glued to a letter ("L739.3KGS" for
            # "1,739.3") is unreadable, not a different weight, so it is left out rather than guessed
            m = re.search(rf"(?i)(?<![A-Za-z\d,.]){NUMBER}\s*KGS\b", t)
        f.gross_kg = to_decimal(m[1]) if m else None
    elif doc_type == "PACKING_LIST":
        f.parties = _roles(t, boxes, consignee=(r"CONSIGNEE", r"CONTAINER|DESCRIPTION|B/L"))
        m = re.search(rf"(?i)TOTAL\W*{NUMBER}\s*(?:CARTONS|CTNS|PKGS|PACKAGES|PALLETS|BAGS|DRUMS|ROLLS)", t)
        f.packages = int(to_decimal(m[1])) if m and to_decimal(m[1]) is not None else None
        m = re.search(rf"(?i)GROSS\s*{NUMBER}\s*KG", t)
        f.gross_kg = to_decimal(m[1]) if m else None
    elif doc_type == "INVOICE":
        f.parties = _roles(t, boxes, buyer=(r"BUYER", r"CONTACT|DESCRIPTION|TEL"), seller=(r"SELLER", r"CONTACT|BUYER|TEL"))
        # quantity = sum of the "Qty" values in the item rows: description, qty, unit price, amount
        qty = 0
        found = False
        for m in re.finditer(r"(?m)^\s*(\d{1,3}(?:,\d{3})*|\d+)\s*\n\s*\d+[.,]\d{2,4}\s*\n\s*[\d,]+\.\d{2}\s*$", t):
            qty += int(m[1].replace(",", ""))
            found = True
        f.quantity = qty if found else None
        m = re.search(r"(?i)TOTAL\s*\(?[A-Z]*\)?\s*:?\s*(?:USD|EUR|CNY|JPY|SGD|MYR)?\s*([\d,]+\.\d{2})", t)
        f.total_value = to_decimal(m[1]) if m else None
    elif doc_type in ("K1", "K2"):
        role = "importer" if doc_type == "K1" else "exporter"
        f.parties = _roles(t, boxes, **{role: (r"IMPORTER|EXPORTER", r"ID|DECLARANT")})
        m = re.search(r"(?is)EXCHANG\w*\s*RATE[^\d]{0,40}?(\d\.\d{3,4})", t)
        f.fx_rate = to_decimal(m[1]) if m else None
        m = re.search(r"(?is)HS\s*CODE\s*\n?\s*(\d{8})", t)
        f.hs_code = m[1] if m else None
        m = re.search(rf"(?is)QUANTITY\s*\n?\s*{NUMBER}", t)
        f.quantity = int(to_decimal(m[1])) if m and to_decimal(m[1]) is not None else None
        m = re.search(r"(?i)STATUS\s*[:：]\s*([A-Z /]+)", t)
        f.status = m[1].strip() if m else None
    elif doc_type == "DO":
        f.parties = _roles(t, boxes, deliver_to=(r"DELIVER TO", r"CONTAINERS|HAULIER"))
    elif doc_type == "PERMIT":
        m = re.search(r"(?i)STATUS\s*[:：]\s*([A-Z ]+)", t)
        f.status = m[1].strip() if m else None
        f.parties = _roles(t, boxes, applicant=(r"APPLICANT", r"GOODS|STATUS"))
    if "STATUS" in up and f.status is None:
        m = re.search(r"(?i)STATUS\s*[:：]\s*([A-Z /]+)", t)
        f.status = m[1].strip() if m else None
    return f
