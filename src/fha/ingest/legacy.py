"""Readers for the legacy job system reports and SE16 table downloads in exports/.

Every record keeps `src` ("FILE:line N") so later answers can cite the exact line as evidence.
Problems are collected as Issue rows (ids only, never names) instead of being silently dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from .parse import (container_valid, normalise_bl, normalise_container, normalise_job, parse_amount,
                    parse_date, read_text)


@dataclass
class Issue:
    source: str
    key: str
    problem: str


@dataclass
class Job:
    job: str
    direction: str  # IMPORT / EXPORT
    customer_name: str  # truncated to 23 characters by the report
    bl: str | None
    carrier_code: str | None
    vessel: str
    eta_etd: date | None
    status: str
    src: str


@dataclass
class Container:
    job: str
    container: str
    raw: str
    valid_check_digit: bool
    size: str
    type: str
    seal: str
    discharged: date | None
    gate_out: date | None
    gate_in: date | None
    empty_return: date | None
    src: str


@dataclass
class Charge:
    job: str
    line: int
    code: str
    description: str
    currency: str
    amount: Decimal
    rate: Decimal | None
    invoice: str
    posted: date | None
    days: int | None  # parsed from "DEMURRAGE/DETENTION 12D", "PORT STORAGE 3D"
    src: str


@dataclass
class LegacyData:
    jobs: dict[str, Job] = field(default_factory=dict)
    containers: list[Container] = field(default_factory=list)
    charges: list[Charge] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)


def read_job_list(path: Path, data: LegacyData) -> None:
    """Fixed-width report with repeated page headers and subtotal lines. Column starts come from the header."""
    lines = read_text(path).splitlines()
    # Parse by pattern, not by position: job, type, customer (cut short by the report),
    # B/L (may be blank for a booking), vessel, date, status
    with_bl = re.compile(r"^((?:IM|EX)\d{6})\s+([IE])\s(.*?)\s+([A-Z]{4}\d{8})\s+(.*?)\s+"
                         r"(\d{2}\.\d{2}\.\d{4})?\s*([A-Z]{3})?\s*$")
    no_bl = re.compile(r"^((?:IM|EX)\d{6})\s+([IE])\s(.{23})()\s*(.*?)\s+"
                       r"(\d{2}\.\d{2}\.\d{4})?\s*([A-Z]{3})?\s*$")
    reported_total = None
    for n, line in enumerate(lines, start=1):
        m = re.search(r"SUBTOTAL \*+\s+(\d+) JOBS", line)
        if m:
            reported_total = int(m[1])  # subtotals are cumulative per page
            continue
        if not re.match(r"(IM|EX)\d{6}\b", line):
            continue  # page header, column header, ruler, blank
        src = f"{path.name}:line {n}"
        m = with_bl.match(line) or no_bl.match(line)
        if not m:
            data.issues.append(Issue(src, line[:8], "job list line not understood"))
            continue
        job, t, customer, bl_raw, vessel, eta, status = (g.strip() if g else "" for g in m.groups())
        bl = normalise_bl(bl_raw)
        if job in data.jobs:
            data.issues.append(Issue(src, job, "job listed twice in job list"))
            continue
        data.jobs[job] = Job(
            job=job,
            direction={"I": "IMPORT", "E": "EXPORT"}.get(t, "UNKNOWN"),
            customer_name=customer,
            bl=bl,
            carrier_code=bl[:4] if bl else None,
            vessel=vessel,
            eta_etd=parse_date(eta),
            status=status,
            src=src,
        )
        if bl_raw and not bl:
            data.issues.append(Issue(src, job, f"B/L number not recognised: {bl_raw!r}"))
    if reported_total is not None and reported_total != len(data.jobs):
        data.issues.append(Issue(path.name, "-", f"subtotal says {reported_total} jobs, read {len(data.jobs)}"))


def read_container_list(path: Path, data: LegacyData) -> None:
    """';'-separated, page breaks with repeated headers, mixed container formats, dd.mm.yy dates."""
    for n, line in enumerate(read_text(path).splitlines(), start=1):
        parts = line.split(";")
        if len(parts) < 9 or not normalise_job(parts[0]) or parts[0].upper().startswith("JOB"):
            continue
        job = normalise_job(parts[0])
        src = f"{path.name}:line {n}"
        cntr = normalise_container(parts[1])
        if not cntr:
            data.issues.append(Issue(src, job, f"container number not recognised: {parts[1]!r}"))
            continue
        valid = container_valid(cntr)
        if not valid:
            data.issues.append(Issue(src, job, f"container {cntr} fails ISO 6346 check digit"))
        data.containers.append(Container(
            job=job, container=cntr, raw=parts[1], valid_check_digit=valid,
            size=parts[2].strip(), type=parts[3].strip(), seal=parts[4].strip(),
            discharged=parse_date(parts[5]), gate_out=parse_date(parts[6]),
            gate_in=parse_date(parts[7]), empty_return=parse_date(parts[8]), src=src,
        ))
        if job not in data.jobs:
            data.issues.append(Issue(src, job, "container list job not in job list"))


def read_charges(path: Path, data: LegacyData) -> None:
    """';'-separated, comma decimals, trailing minus for credits, TOTAL lines checked against the sum."""
    sums: dict[str, Decimal] = {}
    for n, line in enumerate(read_text(path).splitlines(), start=1):
        parts = line.split(";")
        src = f"{path.name}:line {n}"
        if parts[0].startswith("TOTAL"):
            job = normalise_job(parts[0])
            total = parse_amount(parts[5]) if len(parts) > 5 else None
            # the system rounds the TOTAL once, so a foreign-currency job can be 1 sen off per FX line
            fx_lines = sum(1 for c in data.charges if c.job == job and c.currency != "MYR")
            if job and total is not None and abs(sums.get(job, Decimal(0)) - total) > Decimal("0.01") * fx_lines:
                data.issues.append(Issue(src, job, f"TOTAL {total} differs from sum of lines {sums.get(job)}"))
            continue
        if len(parts) < 9 or not normalise_job(parts[0]) or parts[0] == "JOB":
            continue
        job = normalise_job(parts[0])
        amount = parse_amount(parts[5])
        days = re.search(r"(\d+)D\b", parts[3])
        data.charges.append(Charge(
            job=job, line=int(parts[1]), code=parts[2].strip(), description=parts[3].strip(),
            currency=parts[4].strip(), amount=amount, rate=parse_amount(parts[6]),
            invoice=parts[7].strip(), posted=parse_date(parts[8]),
            days=int(days[1]) if days else None, src=src,
        ))
        # TOTAL lines are in MYR: foreign-currency lines count at amount x rate
        rate = parse_amount(parts[6]) or Decimal(1)
        sums[job] = sums.get(job, Decimal(0)) + (amount * rate).quantize(Decimal("0.01"))
        if job not in data.jobs:
            data.issues.append(Issue(src, job, "charge job not in job list"))


def read_se16(path: Path) -> list[dict]:
    """Tab-separated SE16 download with a short preamble. Returns rows as dicts plus `_src`."""
    lines = read_text(path).splitlines()
    hdr = next(i for i, l in enumerate(lines) if l.count("\t") >= 2)
    header = [h.strip() for h in lines[hdr].split("\t")]
    rows = []
    for n, line in enumerate(lines[hdr + 1:], start=hdr + 2):
        if not line.strip():
            continue
        values = line.split("\t")
        values += [""] * (len(header) - len(values))
        row = {h: v.strip() for h, v in zip(header, values)}
        row["_src"] = f"{path.name}:line {n}"
        rows.append(row)
    return rows


def read_legacy(exports_dir: Path) -> LegacyData:
    data = LegacyData()
    read_job_list(exports_dir / "LEGACY_JOB_LIST.txt", data)
    read_container_list(exports_dir / "LEGACY_CONTAINER_LIST.csv", data)
    read_charges(exports_dir / "LEGACY_CHARGES.csv", data)
    return data
