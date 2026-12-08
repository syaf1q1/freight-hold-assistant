"""Turn emails, tracker remarks, system fields and document checks into dated events per shipment.

Everything here is rules in code: the same input always gives the same events, and every event keeps a
source reference (email file, tracker row, export line, document file) so an answer can cite it.
Event text is stored masked; raw text never leaves this module.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .emails.reader import Email, strip_signature
from .ingest.link import Dataset, resolve_party
from .ingest.parse import find_containers, normalise_bl, normalise_job

# kind -> (category, party who must act / caused it, plain label)
# category: cause (can explain a hold or delay), milestone (progress), chase (someone asking), info
KINDS: dict[str, tuple[str, str, str]] = {
    "JOB_OPENED": ("milestone", "forwarder", "Job opened, documents requested from customer"),
    "ETA_NOTICE": ("milestone", "carrier", "Pre-alert: vessel ETA and free time"),
    "RELEASED": ("milestone", "customs", "Customs release obtained and D/O issued"),
    "DND_INVOICE": ("info", "carrier", "Carrier D&D invoice"),
    "DND_BILLED": ("info", "forwarder", "D&D charges passed to customer"),
    "FREE_TIME_WARNING": ("info", "forwarder", "Free time warning sent"),
    "CUSTOMER_CHASE": ("chase", "customer", "Customer asked for an update"),
    "HS_QUERY": ("cause", "customer", "Customs query on HS classification (product spec needed)"),
    "VALUATION_QUERY": ("cause", "customer", "Customs valuation query (PO / payment proof needed)"),
    "K2_QUERY": ("cause", "customer", "Customs query on K2 export declaration"),
    "DUTY_UNPAID": ("cause", "customer", "Import duty / SST not yet paid"),
    "PERMIT_PENDING": ("cause", "agency", "Permit / licence not yet approved"),
    "EXAMINATION": ("cause", "customs", "Container selected for customs physical examination"),
    "DOC_DISCREPANCY": ("cause", "shipper", "B/L does not match invoice / packing list"),
    "AMENDMENT_WAIT": ("cause", "shipper", "Waiting for shipper to amend B/L"),
    "DO_HOLD_FREIGHT": ("cause", "shipper", "D/O held: freight / origin charges unpaid or original B/L not surrendered"),
    "VESSEL_DELAY": ("cause", "carrier", "Vessel delayed, revised ETA"),
    "YARD_CONGESTION": ("cause", "terminal", "Terminal yard congestion advisory"),
    "NO_TRAILER": ("cause", "haulier", "No trailer / haulier available"),
    "CONSIGNEE_NOT_READY": ("cause", "consignee", "Consignee not ready to receive (warehouse full)"),
    "DOCS_LATE": ("cause", "customer", "Export documents missing before cut-off"),
    "MISSED_CUTOFF": ("cause", "customer", "Cargo missed the vessel cut-off"),
    "ROLLED": ("cause", "carrier", "Cargo rolled to next sailing by carrier"),
    "VGM_MISSING": ("cause", "customer", "VGM certificate missing, gate-in refused"),
    "EMPTY_SHORTAGE": ("cause", "depot", "No empty container available at depot"),
    "DOC_MISMATCH": ("cause", "shipper", "Document check: fields differ between documents"),
    "STATUS_NOTE": ("info", "forwarder", "Tracker status note"),
    "VAGUE": ("info", "forwarder", "Remark or message with no stated reason"),
    "GENERAL": ("info", "none", "Not about a shipment"),
    # system fields
    "ETA": ("milestone", "carrier", "ETA / ETD in job list"),
    "DISCHARGED": ("milestone", "terminal", "Container discharged"),
    "GATE_OUT": ("milestone", "haulier", "Container gated out"),
    "GATE_IN": ("milestone", "haulier", "Container gated in"),
    "EMPTY_RETURNED": ("milestone", "haulier", "Empty container returned"),
    "CUSTOMS_SUBMITTED": ("milestone", "forwarder", "Customs declaration submitted"),
    "CUSTOMS_APPROVED": ("milestone", "customs", "Customs declaration approved"),
    "PERMIT_APPLIED": ("milestone", "forwarder", "Permit applied"),
    "PERMIT_APPROVED": ("milestone", "agency", "Permit approved"),
    "CHARGE_DND": ("info", "carrier", "D&D / storage charge posted"),
}

D = r"(\d{1,2}/\d{1,2}/\d{4})"
# (kind, pattern on subject + body without signature). First match wins, so specific rules come first.
EMAIL_RULES: list[tuple[str, re.Pattern]] = [(k, re.compile(p, re.I | re.S)) for k, p in [
    ("GENERAL", r"lunch|holiday schedule|office closed on public holidays|quotation request|can you quote|"
                r"unavailable .{0,30}for maintenance|revised terminal handling charges"),
    ("HS_QUERY", r"tariff classification|hs classification"),
    ("VALUATION_QUERY", r"valuation (?:unit|query)|lower than reference price"),
    ("K2_QUERY", r"k2 export declaration queried"),
    ("DUTY_UNPAID", r"duty and sst payable|not received funds"),
    ("EXAMINATION", r"physical examination"),
    ("DOC_DISCREPANCY", r"do not match the invoice|discrepancy b/l"),
    ("AMENDMENT_WAIT", r"waiting for the shipper to amend"),
    ("DO_HOLD_FREIGHT", r"d/o .{0,40}cannot be released|freight .{0,40}unpaid|outstanding charges at origin|d/o pending"),
    ("PERMIT_PENDING", r"permit.{0,80}(?:not been approved|pending approval)|licence.{0,40}pending|"
                       r"application still processing|permit pending|permit not approved"),
    ("VESSEL_DELAY", r"is delayed due to"),
    ("YARD_CONGESTION", r"yard utilisation|congestion advisory"),
    ("NO_TRAILER", r"no trailer"),
    ("CONSIGNEE_NOT_READY", r"warehouse is full|gudang penuh|hold the container"),
    ("ROLLED", r"rolled to the next sailing|roll notice"),
    ("MISSED_CUTOFF", r"did not make cut-?off|after the cut-?off|missed cut-?off"),
    ("DOCS_LATE", r"vessel cut-?off is .{0,80}do not have"),
    ("VGM_MISSING", r"\bvgm\b"),
    ("EMPTY_SHORTAGE", r"no empty"),
    ("DND_INVOICE", r"d&d invoice for"),
    ("DND_BILLED", r"d&d (?:of rm|invoice\.)|attached the carrier d&d invoice"),
    ("FREE_TIME_WARNING", r"demurrage and detention will apply"),
    ("RELEASED", r"customs release obtained"),
    ("ETA_NOTICE", r"\beta port klang\b"),
    ("JOB_OPENED", r"we have opened the job"),
    ("CUSTOMER_CHASE", r"any update on|any news on|boleh update|please advise eta|still waiting|pls check this one|"
                       r"where is my container|what is the reason|gate out time\?"),
]]

# Tracker remarks: short, English and Malay, no dates
REMARK_RULES: list[tuple[str, re.Pattern]] = [(k, re.compile(p, re.I)) for k, p in [
    ("VGM_MISSING", r"\bvgm\b"),
    ("ROLLED", r"\brolled\b"),
    ("EMPTY_SHORTAGE", r"kontena kosong|no empty"),
    ("K2_QUERY", r"\bk2\b.*(?:query|mismatch)|k2 kena query"),
    ("MISSED_CUTOFF", r"late docs|next vsl|missed cut"),
    ("DOC_DISCREPANCY", r"mismatch|amend bl"),
    ("VALUATION_QUERY", r"valuation|value low|bayar\b.*dokumen|dokumen bayar"),
    ("HS_QUERY", r"\bhs\b"),
    ("DUTY_UNPAID", r"duty"),
    ("DO_HOLD_FREIGHT", r"d/?o (?:belum|hold)|frt|do hold"),
    ("PERMIT_PENDING", r"permit|lesen|\boga\b"),
    ("EXAMINATION", r"\bexam\b|\bce selected\b|physical exam"),
    ("NO_TRAILER", r"trailer"),
    ("YARD_CONGESTION", r"yard full|congest"),
    ("VESSEL_DELAY", r"vessel late|new eta"),
    ("STATUS_NOTE", r"^(?:ok|delivered|all ok.*|closed)$"),
    ("VAGUE", r"."),
]]


@dataclass
class Event:
    job: str | None
    when: datetime | None       # None for undated tracker remarks and document checks
    kind: str
    category: str
    party: str
    label: str
    source_type: str            # email / tracker / field / document
    source: str                 # file name, "Ops_Tracker.xlsx!SHEET!R12", "LEGACY_CONTAINER_LIST.csv:line 4"
    text: str = ""              # masked quote
    facts: dict = field(default_factory=dict)
    link: str = ""              # how the event was tied to the job
    direction: str = ""         # in / out for emails


def _event(kind: str, **kw) -> Event:
    cat, party, label = KINDS[kind]
    return Event(kind=kind, category=cat, party=party, label=label, **kw)


def _d(s: str | None) -> str | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def email_facts(kind: str, text: str) -> dict:
    """Dates, days, amounts and codes stated in the message (as written; checked against data in step 5)."""
    f: dict = {}
    if m := re.search(rf"discharge date {D}", text, re.I):
        f["discharge"] = _d(m[1])
    if m := re.search(rf"empty return {D}", text, re.I):
        f["empty_return"] = _d(m[1])
    if m := re.search(r"combined free time (\d+) days?", text, re.I) or \
            re.search(r"free time \(combined d&d\) is (\d+) days", text, re.I):
        f["free_days"] = int(m[1])
    if m := re.search(r"(\d+) chargeable day", text, re.I):
        f["chargeable_days"] = int(m[1])
    if m := re.search(r"(?:total|d&d of) RM ?([\d,]+(?:\.\d\d)?)", text, re.I):
        f["amount_myr"] = m[1].replace(",", "")
    if m := re.search(rf"free time ends {D}", text, re.I):
        f["free_time_ends"] = _d(m[1])
    if m := re.search(rf"ETA Port Klang \(([^)]*\)?)\)\s*{D}", text, re.I):
        f["terminal"], f["eta"] = m[1].strip(), _d(m[2])
    if m := re.search(rf"revised ETA Port Klang:\s*{D}\s*\(previously {D}\)", text, re.I):
        f["eta"], f["previous_eta"] = _d(m[1]), _d(m[2])
        f["delay_days"] = (date.fromisoformat(f["eta"]) - date.fromisoformat(f["previous_eta"])).days
    if m := re.search(r"delayed due to ([^.]+)\.", text, re.I):
        f["reason"] = m[1].strip()
    if m := re.search(r"delays of up to (\d+) days", text, re.I):
        f["delay_days"] = int(m[1])
    if m := re.search(rf"examination scheduled {D}", text, re.I):
        f["scheduled"] = _d(m[1])
    if m := re.search(r"declared under HS (\d{6,10})", text, re.I):
        f["declared_hs"] = m[1]
    if m := re.search(r"suggests HS (\d{6,10})", text, re.I):
        f["suggested_hs"] = m[1]
    if m := re.search(rf"(?:next available sailing|next sailing|next vessel)\s*{D}", text, re.I):
        f["next_sailing"] = _d(m[1])
    if m := re.search(rf"cut-?off is {D}", text, re.I):
        f["cutoff"] = _d(m[1])
    if m := re.search(r"(?:earliest pickup|until) (\d{1,2}/\d{1,2})\b(?!/)", text, re.I):
        f["until_day_month"] = m[1]
    if m := re.search(r"storage applies after (\d+) days", text, re.I):
        f["storage_free_days"] = int(m[1])
    return f


def classify_email(subject: str, body: str) -> str | None:
    text = f"{subject}\n{strip_signature(body)}"
    for kind, rx in EMAIL_RULES:
        if rx.search(text):
            return kind
    return None


def classify_remark(remark: str) -> str | None:
    r = (remark or "").strip()
    if not r:
        return None
    for kind, rx in REMARK_RULES:
        if rx.search(r):
            return kind
    return None


VESSEL_VOY = re.compile(r"\b([A-Z]{4,}(?: [A-Z]{3,})?) (?:V\.)?(\d{1,3}[NSEW])\b")


def _pick_by_date(jobs: list[str], ds: Dataset, when: datetime) -> list[str]:
    """When a container number was reused, keep the job whose ETA/ETD is nearest the email date."""
    if len(jobs) < 2:
        return jobs

    def gap(j):
        eta = ds.shipments[j].job.eta_etd
        return abs((eta - when.date()).days) if eta else 9999
    return [min(jobs, key=gap)]


def link_email(e: Email, ds: Dataset) -> tuple[list[str], str]:
    """Jobs an email is about, and how we know. Uses the raw subject/body locally; nothing is stored raw."""
    text = f"{e.subject}\n{e.body}"
    jobs, how = [], ""
    for m in re.finditer(r"\b(?:IM|EX)\d{6}\b", text, re.I):
        j = normalise_job(m[0])
        if j in ds.shipments and j not in jobs:
            jobs.append(j)
            how = "job number"
    if jobs:
        # a typed job number can be wrong: if every container named belongs to one other job, trust the
        # containers and record the disagreement
        boxes = find_containers(text)
        any_job = {j for c in boxes for j in ds.by_container.get(c, [])}  # reused boxes: every job they were on
        by_box = {j for c in boxes for j in _pick_by_date(ds.by_container.get(c, []), ds, e.sent)}
        if len(by_box) == 1 and not any_job & set(jobs):
            return sorted(by_box), f"container number (job number {', '.join(jobs)} in the email disagrees)"
        return jobs, how
    for m in re.finditer(r"\b[A-Za-z]{4}\d{8}\b", text):
        j = ds.by_bl.get(normalise_bl(m[0]) or "")
        if j and j not in jobs:
            jobs.append(j)
    if jobs:
        return jobs, "B/L number"
    cands: list[str] = []
    for c in find_containers(text):
        for j in _pick_by_date(ds.by_container.get(c, []), ds, e.sent):
            if j not in cands:
                cands.append(j)
    if cands:
        return cands, "container number"
    # "PELICAN BAY V.45S / <customer>" in the subject
    m = re.search(r"([A-Z][A-Z ]+?) V\.\d{1,3}[NSEW] / (.+?)(?: - |$)", e.subject)
    if m:
        vessel, name = m[1].strip(), m[2].strip()
        pids = set(resolve_party(name, ds.parties))
        hits = [j for j, s in ds.shipments.items() if s.job.vessel == vessel and s.customer_party_id in pids]
        hits = _pick_by_date(hits, ds, e.sent)
        if hits:
            return hits, "vessel and customer"
    return [], ""


def unknown_jobs(e: Email, ds: Dataset) -> list[str]:
    """Job numbers written in the email that are not in the job list (never guess a nearby job)."""
    found = {normalise_job(m[0]) for m in re.finditer(r"\b(?:IM|EX)\d{6}\b", e.subject + " " + e.body, re.I)}
    return sorted(j for j in found if j and j not in ds.shipments)


def party_from_domain(domain: str, ds: Dataset) -> str | None:
    """Customer e-mail domains are the company name squashed ("lumvan.test")."""
    key = re.sub(r"[^a-z]", "", domain.split(".")[0].lower())
    if len(key) < 6:
        return None
    hits = [pid for pid, p in ds.parties.items() if re.sub(r"[^a-z]", "", p["NAME"].lower()).startswith(key)]
    return hits[0] if len(hits) == 1 else None


def permit_jobs(party: str, when: datetime, ds: Dataset, window: int = 30) -> list[str]:
    """Jobs of this customer that need a permit, with ETA/ETD within `window` days of the email.
    The permit's status in the system is not used to pick: an email can disagree with it (a conflict)."""
    d = when.date()
    return sorted(j for j, s in ds.shipments.items() if s.customer_party_id == party and s.permits
                  and s.job.eta_etd and abs((s.job.eta_etd - d).days) <= window)


def vessel_jobs(vessel: str, previous_eta: str | None, ds: Dataset, window: int = 10, voyage: str = "",
                voyages: dict[str, set[str]] | None = None) -> list[str]:
    """Imports on a delayed vessel: same vessel name, ETA within `window` days of the old ETA, and - when both the
    notice and the job's own emails name a voyage - the same voyage (a vessel name is reused every few weeks and
    in both directions, so 'PELICAN CREST 47S' must not be linked to a job on 'PELICAN CREST 47E')."""
    if not previous_eta:
        return []
    old = date.fromisoformat(previous_eta)
    voyages = voyages or {}
    return sorted(j for j, s in ds.shipments.items()
                  if s.job.direction == "IMPORT" and s.job.vessel == vessel and s.job.eta_etd
                  and abs((s.job.eta_etd - old).days) <= window
                  and not (voyage and voyages.get(j) and voyage not in voyages[j]))


def job_voyages(emails: list[Email], ds: Dataset) -> dict[str, set[str]]:
    """Voyage numbers each job's own emails name (job-opening and ETA notices: 'Vessel X V.44N', 'X 28N ETA')."""
    out: dict[str, set[str]] = {}
    for e in emails:
        jobs, _ = link_email(e, ds)
        for j in jobs:
            vessel = ds.shipments[j].job.vessel
            for m in VESSEL_VOY.finditer(e.body):
                if m[1] == vessel:
                    out.setdefault(j, set()).add(m[2])
    return out


def email_events(emails: list[Email], ds: Dataset, mask) -> tuple[list[Event], list[dict]]:
    """mask(str) -> masked str. Returns events and a list of emails that gave no shipment event."""
    events: list[Event] = []
    skipped: list[dict] = []
    voyages = job_voyages(emails, ds)
    for e in emails:
        kind = classify_email(e.subject, e.body)
        body = strip_signature(e.body)
        facts = email_facts(kind or "", body) if kind else {}
        quote = mask(re.sub(r"\s+", " ", body).strip())[:400]
        common = dict(when=e.sent, source_type="email", source=e.file, text=quote,
                      direction="in" if e.inbound else "out")
        if kind == "GENERAL":
            skipped.append({"file": e.file, "reason": "not about a shipment"})
            continue
        jobs, how = link_email(e, ds)
        if kind == "VESSEL_DELAY" and not jobs:
            m = VESSEL_VOY.search(body)
            vessel = m[1] if m else ""
            voyage = m[2] if m else ""
            jobs, how = vessel_jobs(vessel, facts.get("previous_eta"), ds, voyage=voyage, voyages=voyages),                 "vessel, voyage and old ETA"
            facts["vessel"] = vessel
        if kind == "MISSED_CUTOFF" and e.inbound:
            # carrier "did not make cut-off" notices can be wrong: the cause step compares gate-in with cut-off
            facts["check"] = "compare gate-in with cut-off"
        if kind == "YARD_CONGESTION":
            m = re.search(r"advisory\s+(\w+)", e.subject, re.I)
            facts["terminal"] = m[1] if m else ""
            events.append(_event(kind, job=None, facts=facts, link="terminal-wide", **common))
            continue
        if not jobs and kind == "PERMIT_PENDING" and e.outside:
            party = party_from_domain(e.outside.domain, ds)
            cands = permit_jobs(party, e.sent, ds) if party else []
            if len(cands) == 1:
                jobs, how = cands, "customer e-mail domain and permit job"
        if not jobs:
            unknown = unknown_jobs(e, ds)
            reason = (f"job number not in job list: {', '.join(unknown)}" if unknown
                      else "no shipment reference")
            skipped.append({"file": e.file, "reason": f"{reason} ({kind or 'unclassified'})", "jobs": unknown})
            continue
        for j in jobs:
            events.append(_event(kind or "VAGUE", job=j, facts=dict(facts), link=how, **common))
    return events, skipped


def tracker_events(ds: Dataset, mask) -> list[Event]:
    out = []
    for j, s in ds.shipments.items():
        for r in s.tracker:
            kind = classify_remark(r.remarks)
            if not kind:
                continue
            facts = {"status": r.status, "sheet": r.sheet}
            if r.cutoff:
                facts["cutoff"] = r.cutoff.isoformat()
            out.append(_event(kind, job=j, when=None, source_type="tracker", source=r.src,
                              text=mask(r.remarks), facts=facts, link="tracker row"))
    return out


def _at(d: date | None) -> datetime | None:
    return datetime(d.year, d.month, d.day) if d else None


def field_events(ds: Dataset) -> list[Event]:
    """Dated facts from the exports. These are system fields: no free text, nothing to mask."""
    out: list[Event] = []
    for j, s in ds.shipments.items():
        if s.job.eta_etd:
            out.append(_event("ETA", job=j, when=_at(s.job.eta_etd), source_type="field", source=s.job.src,
                              facts={"vessel": s.job.vessel, "status": s.job.status}, link="job"))
        for c in s.containers:
            for kind, d in (("DISCHARGED", c.discharged), ("GATE_OUT", c.gate_out), ("GATE_IN", c.gate_in),
                            ("EMPTY_RETURNED", c.empty_return)):
                if d:
                    out.append(_event(kind, job=j, when=_at(d), source_type="field", source=c.src,
                                      facts={"container": c.container}, link="container list"))
        if s.customs:
            cu = s.customs
            if cu.submitted:
                out.append(_event("CUSTOMS_SUBMITTED", job=j, when=_at(cu.submitted), source_type="field",
                                  source=cu.src, facts={"form": cu.form_type, "status": cu.status}, link="customs ref"))
            if cu.approved:
                out.append(_event("CUSTOMS_APPROVED", job=j, when=_at(cu.approved), source_type="field",
                                  source=cu.src, facts={"form": cu.form_type, "status": cu.status}, link="customs ref"))
        for p in s.permits:
            if p.applied:
                out.append(_event("PERMIT_APPLIED", job=j, when=_at(p.applied), source_type="field", source=p.src,
                                  facts={"permit_type": p.permit_type, "status": p.status}, link="permit master"))
            if p.approved:
                out.append(_event("PERMIT_APPROVED", job=j, when=_at(p.approved), source_type="field", source=p.src,
                                  facts={"permit_type": p.permit_type, "status": p.status}, link="permit master"))
        for ch in s.charges:
            if ch.days and ch.posted:
                out.append(_event("CHARGE_DND", job=j, when=_at(ch.posted), source_type="field", source=ch.src,
                                  facts={"code": ch.code, "days": ch.days, "amount": str(ch.amount),
                                         "currency": ch.currency}, link="charges"))
    return out


def document_events(mismatches: list[dict]) -> list[Event]:
    out = []
    for f in mismatches:
        if f["severity"] != "mismatch":
            continue
        out.append(_event("DOC_MISMATCH", job=f["job"], when=None, source_type="document",
                          source=", ".join(f["documents"]), text=f["detail"],
                          facts={"field": f["field"]}, link="document check"))
    return out


def timeline(events: list[Event]) -> list[Event]:
    """Dated events in time order, undated ones (remarks, document checks) after them."""
    return sorted(events, key=lambda e: (e.when is None, e.when or datetime.max, e.source))
