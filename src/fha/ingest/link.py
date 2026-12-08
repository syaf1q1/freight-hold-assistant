"""Link all export sources into one record per shipment (job), keyed by job, B/L and container number.

Output goes to DATA_DIR/clean/ (ignored by git: it still holds personal data until the privacy
gateway masks it). Issues are written with ids only, never names.
"""

from __future__ import annotations

import csv
import dataclasses
import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from .legacy import Charge, Container, Issue, Job, read_legacy, read_se16
from .parse import find_containers, normalise_bl, normalise_job, parse_date
from .reference import Reference, read_reference
from .tracker import TrackerRow, read_tracker


@dataclass
class Customs:
    form_type: str  # K1 import, K2 export
    form_no: str
    submitted: date | None
    status: str  # SUB submitted, APR approved, REL released
    approved: date | None
    hs_code: str
    cif_myr: Decimal | None
    duty_myr: Decimal | None
    src: str


@dataclass
class Permit:
    permit_type: str
    permit_no: str
    applied: date | None
    approved: date | None
    status: str  # PND pending, APR approved
    src: str


@dataclass
class Shipment:
    job: Job
    customer_party_id: str | None
    containers: list[Container] = field(default_factory=list)
    charges: list[Charge] = field(default_factory=list)
    customs: Customs | None = None
    permits: list[Permit] = field(default_factory=list)
    tracker: list[TrackerRow] = field(default_factory=list)
    hs_permit_needed: str | None = None


@dataclass
class Dataset:
    shipments: dict[str, Shipment]
    by_bl: dict[str, str]
    by_container: dict[str, list[str]]
    parties: dict[str, dict]  # personal data: stays local, goes to the vault in the privacy step
    reference: Reference
    issues: list[Issue]

    def find(self, text: str) -> list[str]:
        """Jobs referred to by any job, B/L or container number in the text (in order, no duplicates)."""
        jobs: list[str] = []
        for m in re.finditer(r"(?:IM|EX)\d{6}", text or "", re.I):
            j = normalise_job(m[0])
            if j in self.shipments and j not in jobs:
                jobs.append(j)
        for m in re.finditer(r"[A-Za-z]{4}\d{8}", text or ""):
            j = self.by_bl.get(normalise_bl(m[0]) or "")
            if j and j not in jobs:
                jobs.append(j)
        for c in find_containers(text or ""):
            for j in self.by_container.get(c, []):
                if j not in jobs:
                    jobs.append(j)
        return jobs


def _norm_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def resolve_party(name: str, parties: dict[str, dict]) -> list[str]:
    """Job list names are cut short, so a party matches when its full name starts with the short name."""
    short = _norm_name(name)
    if not short:
        return []
    return [pid for pid, p in parties.items() if _norm_name(p["NAME"]).startswith(short)]


def _dec(value: str) -> Decimal | None:
    value = (value or "").strip()
    return Decimal(value) if value else None


def build(exports_dir: Path) -> Dataset:
    legacy = read_legacy(exports_dir)
    tracker = read_tracker(exports_dir / "Ops_Tracker.xlsx")
    ref = read_reference(exports_dir)
    issues = legacy.issues + tracker.issues

    parties = {r["PARTYID"]: r for r in read_se16(exports_dir / "SE16_PTYMST.txt") if r.get("PARTYID")}
    shipments: dict[str, Shipment] = {}
    for job in legacy.jobs.values():
        matches = resolve_party(job.customer_name, parties)
        if len(matches) != 1:
            issues.append(Issue(job.src, job.job, f"customer matches {len(matches)} parties in party master"))
        shipments[job.job] = Shipment(job=job, customer_party_id=matches[0] if len(matches) == 1 else None)

    for c in legacy.containers:
        if c.job in shipments:
            shipments[c.job].containers.append(c)
    for ch in legacy.charges:
        if ch.job in shipments:
            shipments[ch.job].charges.append(ch)

    for r in read_se16(exports_dir / "SE16_CUSREF.txt"):
        s = shipments.get(r["JOBNO"])
        if not s:
            issues.append(Issue(r["_src"], r["JOBNO"], "customs record for unknown job"))
            continue
        s.customs = Customs(r["FORMTYPE"], r["FORMNO"], parse_date(r["SUBMITDT"]), r["CUSSTATUS"],
                            parse_date(r["APPRDT"]), r["HSCODE"], _dec(r["CIFMYR"]), _dec(r["DUTYMYR"]), r["_src"])
        hs = ref.hs_codes.get(r["HSCODE"])
        if hs is None:
            issues.append(Issue(r["_src"], r["JOBNO"], f"HS code {r['HSCODE']} not in reference list"))
        else:
            s.hs_permit_needed = hs["permit"]
        expected = "K1" if s.job.direction == "IMPORT" else "K2"
        if r["FORMTYPE"] != expected:
            issues.append(Issue(r["_src"], r["JOBNO"], f"{r['FORMTYPE']} form on an {s.job.direction} job"))

    for r in read_se16(exports_dir / "SE16_PRMMST.txt"):
        s = shipments.get(r["JOBNO"])
        if not s:
            issues.append(Issue(r["_src"], r["JOBNO"], "permit record for unknown job"))
            continue
        s.permits.append(Permit(r["PRMTYPE"], r["PRMNO"], parse_date(r["APPLDT"]), parse_date(r["APPRDT"]),
                                r["STATUS"], r["_src"]))

    for s in shipments.values():
        if s.hs_permit_needed and not s.permits:
            issues.append(Issue(s.customs.src, s.job.job, "HS code needs a permit but no permit record"))

    for row in tracker.rows:
        s = shipments.get(row.job)
        if not s:
            issues.append(Issue(row.src, row.job, "tracker job not in job list"))
            continue
        s.tracker.append(row)
        if row.bl and row.bl != s.job.bl:
            issues.append(Issue(row.src, row.job, "tracker B/L differs from job list"))
        legacy_cntrs = {c.container for c in s.containers}
        if row.containers and set(row.containers) != legacy_cntrs:
            issues.append(Issue(row.src, row.job, "tracker containers differ from container list"))

    by_bl = {s.job.bl: j for j, s in shipments.items() if s.job.bl}
    by_container: dict[str, list[str]] = {}
    for j, s in shipments.items():
        for c in s.containers:
            by_container.setdefault(c.container, []).append(j)
    return Dataset(shipments, by_bl, by_container, parties, ref, issues)


def _json_default(o):
    if isinstance(o, (date, Decimal)):
        return str(o)
    if dataclasses.is_dataclass(o):
        return dataclasses.asdict(o)
    raise TypeError(type(o))


def save(ds: Dataset, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "shipments.json").write_text(
        json.dumps({j: dataclasses.asdict(s) for j, s in ds.shipments.items()}, default=_json_default, indent=1),
        encoding="utf-8")
    with open(out_dir / "issues.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["source", "key", "problem"])
        for i in ds.issues:
            w.writerow([i.source, i.key, i.problem])
