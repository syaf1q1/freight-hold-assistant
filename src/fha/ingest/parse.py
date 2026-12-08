"""Small parsers for the messy legacy formats: amounts, dates, container numbers, encodings."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
MONTHS.update({"mei": 5, "ogos": 8, "okt": 10, "dis": 12})  # Malay spellings


def read_text(path: Path) -> str:
    """Legacy reports are UTF-8 (sometimes with BOM) or cp1252. Never guess silently: try in order."""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def parse_amount(text: str | None) -> Decimal | None:
    """'1.234,56' / '830,00-' / '-12.50' / '12345.6' -> Decimal. Comma decimal and trailing minus."""
    if text is None:
        return None
    s = str(text).strip().replace(" ", "")
    if not s:
        return None
    negative = s.endswith("-") or s.startswith("-")
    s = s.strip("-")
    if "," in s:  # European style: dot = thousands, comma = decimal
        s = s.replace(".", "").replace(",", ".")
    try:
        value = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"not an amount: {text!r}") from exc
    return -value if negative else value


def parse_date(value, default_year: int = 2026) -> date | None:
    """Accepts date/datetime objects, dd.mm.yyyy, dd.mm.yy, dd/mm/yyyy, yyyy-mm-dd, dd-Mon, dd/mm.

    Malaysian practice is day first. A date without a year takes default_year.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2}|\d{4})", s)
    if m:
        year = int(m[3])
        year = year + 2000 if year < 100 else year
        return date(year, int(m[2]), int(m[1]))
    m = re.fullmatch(r"(\d{1,2})[ -]([A-Za-z]+)(?:[ -](\d{2,4}))?", s)
    if m:
        name = m[2].lower()
        month = MONTHS.get(name) or MONTHS.get(name[:4]) or MONTHS.get(name[:3])
        if month:
            year = int(m[3]) if m[3] else default_year
            year = year + 2000 if year < 100 else year
            return date(year, month, int(m[1]))
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})", s)
    if m:
        return date(default_year, int(m[2]), int(m[1]))
    raise ValueError(f"not a date: {value!r}")


# ISO 6346 letter values skip multiples of 11
_LETTER_VALUES: dict[str, int] = {}
_v = 10
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    if _v % 11 == 0:
        _v += 1
    _LETTER_VALUES[_c] = _v
    _v += 1

CONTAINER_RE = re.compile(r"\b([A-Za-z]{4})[\s-]?(\d{6})[\s-]?(\d)\b")


def container_check_digit(owner_serial: str) -> int:
    total = 0
    for i, ch in enumerate(owner_serial):
        value = _LETTER_VALUES[ch] if ch.isalpha() else int(ch)
        total += value * (2 ** i)
    return total % 11 % 10


def normalise_container(text: str) -> str | None:
    """'hrdu 123456 7' / 'HRDU-1234567' -> 'HRDU1234567'. None if it is not a container number."""
    m = CONTAINER_RE.search(text or "")
    if not m:
        return None
    return (m[1] + m[2] + m[3]).upper()


def container_valid(cntr: str) -> bool:
    return bool(re.fullmatch(r"[A-Z]{4}\d{7}", cntr)) and container_check_digit(cntr[:10]) == int(cntr[10])


def find_containers(text: str) -> list[str]:
    """All container numbers in a free-text cell, in order, without duplicates."""
    seen: list[str] = []
    for m in CONTAINER_RE.finditer(text or ""):
        c = (m[1] + m[2] + m[3]).upper()
        if c not in seen:
            seen.append(c)
    return seen


JOB_RE = re.compile(r"\b((?:IM|EX)\d{6})\b", re.I)
BL_RE = re.compile(r"\b((?:MRDN|ORCH|PLCN|TJMR)\d{8})\b", re.I)


def normalise_job(text: str | None) -> str | None:
    m = JOB_RE.search(text or "")
    return m[1].upper() if m else None


def normalise_bl(text: str | None) -> str | None:
    m = BL_RE.search(text or "")
    return m[1].upper() if m else None
