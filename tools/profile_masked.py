"""Print a MASKED structural profile of export files, so a developer (or a cloud coding assistant)
can see formats without seeing personal data.

Masking: every token is replaced by its shape (letters -> A/a, digits -> 9, punctuation kept),
except tokens that repeat often across the file (page headers, column names, status codes, common
remark words). Columns whose name suggests personal data are always shape-masked.

Usage: python tools/profile_masked.py <file> [--lines N]
"""

from __future__ import annotations

import argparse
import collections
import re
import sys
from pathlib import Path

PD_COLUMN = re.compile(r"NAME|NAMA|ADDR|ALAMAT|TEL|PHONE|MOBILE|HP|EMAIL|MAIL|IC|NRIC|KP|PASSPORT|CONTACT|PIC|ATTN|CHAT", re.I)
TOKEN = re.compile(r"[A-Za-zÀ-ɏ]+|\d+")


def shape(text: str, keep: set[str]) -> str:
    def repl(m: re.Match) -> str:
        t = m.group(0)
        if t in keep:
            return t
        if t.isdigit():
            return "9" * len(t)
        return "".join("A" if c.isupper() else "a" for c in t)

    return TOKEN.sub(repl, text)


def read_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1"), "latin-1"


def frequent_tokens(lines: list[str], min_count: int) -> set[str]:
    counts = collections.Counter(t for line in lines for t in set(TOKEN.findall(line)) if not t.isdigit())
    return {t for t, c in counts.items() if c >= min_count and len(t) >= 2}


def profile_text(path: Path, n: int, min_count: int) -> None:
    text, enc = read_text(path)
    lines = text.splitlines()
    print(f"# {path.name}: encoding={enc} lines={len(lines)} CRLF={'\r\n' in text}")
    keep = frequent_tokens(lines, min_count)
    hdr_idx = next((i for i, l in enumerate(lines) if l.count("\t") > 2), None)
    delim = "\t" if path.suffix == ".txt" and hdr_idx is not None else None
    if delim:
        header = lines[hdr_idx].split(delim)
        print("HEADER:", header)
        cols = list(zip(*[l.split(delim) for l in lines[hdr_idx + 1:] if l.count(delim) == len(header) - 1]))
        for name, values in zip(header, cols):
            distinct = collections.Counter(values)
            safe = not PD_COLUMN.search(name) and len(distinct) <= 15
            shown = dict(distinct.most_common(15)) if safe else {shape(v, set()): c for v, c in collections.Counter(shape(v, set()) for v in values).most_common(5)}
            print(f"  {name}: distinct={len(distinct)} {'values' if safe else 'shapes'}={shown}")
        keep = set()  # tables: rows below are fully shape-masked
    for line in lines[:n]:
        print(shape(line, keep))


def profile_xlsx(path: Path, n: int, min_count: int) -> None:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=False, data_only=False)
    for ws in wb.worksheets:
        rows = [["" if v is None else str(v) for v in r] for r in ws.iter_rows(values_only=True)]
        print(f"# sheet {ws.title!r}: dims={ws.dimensions} rows={len(rows)} merged={len(ws.merged_cells.ranges)}")
        flat = [" | ".join(r) for r in rows]
        # Capitalised words may be names: keep only frequent lowercase words and ALL-CAPS codes
        keep = {t for t in frequent_tokens(flat, min_count) if t.islower() or (t.isupper() and len(t) <= 4)}
        for row, line in zip(rows[:n], flat[:n]):
            is_header = bool(row) and re.match(r"(?i)\s*(job|no|cust)", row[0] or "") and not re.search(r"\d{4}", line)
            print("  " + (f"[HEADER] {line}" if is_header else shape(line, keep)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--lines", type=int, default=40)
    ap.add_argument("--min-count", type=int, default=5)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    for f in a.files:
        if f.suffix.lower() == ".xlsx":
            profile_xlsx(f, a.lines, a.min_count)
        else:
            profile_text(f, a.lines, a.min_count)
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
