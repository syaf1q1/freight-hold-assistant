"""Reader for the operations team's Ops_Tracker.xlsx.

Every sheet has its own layout (title rows, different column names, combined "Status / Remarks",
upper/lower case). Columns are found by name, not position. Each row keeps `src`
("Ops_Tracker.xlsx!SHEET!R<row>") for evidence. Remarks and contacts may hold personal data:
they are kept here as-is and masked by the privacy gateway before any model sees them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .legacy import Issue
from .parse import find_containers, normalise_bl, normalise_job, parse_date

# canonical column -> header names seen in the tracker (lower case, punctuation collapsed)
COLUMNS = {
    "job": ["job", "job no", "job no."],
    "party": ["customer", "shipper", "consignee", "company"],
    "bl": ["bl", "b/l no", "booking/bl"],
    "containers": ["container", "cntr no", "cont #"],
    "eta": ["eta", "arrival", "eta pkl"],
    "etd": ["etd"],
    "cutoff": ["cut-off", "cutoff"],
    "status": ["status"],
    "remarks": ["remarks", "remark", "notes"],
    "status_remarks": ["status / remarks"],
    "pic": ["pic", "handler", "staff"],
    "contact": ["cust contact"],
}
_LOOKUP = {name: canon for canon, names in COLUMNS.items() for name in names}


@dataclass
class TrackerRow:
    sheet: str
    row: int
    job: str
    bl: str | None
    containers: list[str]
    eta_etd: date | None
    cutoff: date | None
    status: str
    remarks: str
    pic: str
    contact: str
    src: str


@dataclass
class TrackerData:
    rows: list[TrackerRow] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)


def _norm_header(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def _find_header(rows: list[tuple]) -> tuple[int, dict[str, int]] | None:
    for i, row in enumerate(rows[:10]):
        mapping = {}
        for j, cell in enumerate(row):
            canon = _LOOKUP.get(_norm_header(cell))
            if canon and canon not in mapping:
                mapping[canon] = j
        if "job" in mapping and len(mapping) >= 3:
            return i, mapping
    return None


def _date(value, src: str, job: str, issues: list[Issue]) -> date | None:
    try:
        return parse_date(value)
    except ValueError:
        issues.append(Issue(src, job, "date not understood"))
        return None


def read_tracker(path: Path) -> TrackerData:
    import openpyxl

    out = TrackerData()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        found = _find_header(rows)
        if not found:
            out.issues.append(Issue(f"{path.name}!{ws.title}", "-", "no header row found; sheet skipped"))
            continue
        hdr, cols = found

        def cell(row, canon):
            j = cols.get(canon)
            return row[j] if j is not None and j < len(row) else None

        for i, row in enumerate(rows[hdr + 1:], start=hdr + 2):
            src = f"{path.name}!{ws.title}!R{i}"
            job = normalise_job(str(cell(row, "job") or ""))
            if not job:
                if any(v not in (None, "") for v in row):
                    out.issues.append(Issue(src, "-", "row without a job number skipped"))
                continue
            status = str(cell(row, "status") or "").strip()
            remarks = str(cell(row, "remarks") or "").strip()
            combined = str(cell(row, "status_remarks") or "").strip()
            if combined:  # "closed - delay - waiting DO" -> status "closed", remarks "delay - waiting DO"
                head, _, tail = combined.partition(" - ")
                status, remarks = status or head.strip(), (remarks or tail.strip())
            date_value = cell(row, "eta") if "eta" in cols else cell(row, "etd")
            out.rows.append(TrackerRow(
                sheet=ws.title, row=i, job=job,
                bl=normalise_bl(str(cell(row, "bl") or "")),
                containers=find_containers(str(cell(row, "containers") or "")),
                eta_etd=_date(date_value, src, job, out.issues),
                cutoff=_date(cell(row, "cutoff"), src, job, out.issues),
                status=status.lower(),
                remarks=remarks,
                pic=str(cell(row, "pic") or "").strip(),
                contact=str(cell(row, "contact") or "").strip(),
                src=src,
            ))
    wb.close()
    return out
