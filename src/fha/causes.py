"""Most likely cause of a hold or delay, with evidence, conflicts and the D&D split (POL-01 v2).

Works only on masked events (data/clean/events_masked.json) and system fields, so everything it returns can
be shown to staff or passed to the cloud model. All dates and days are worked out here, in code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from .dnd import Charge, job_charges, reconcile
from .ingest.link import Dataset, Shipment

# cause key -> (label, kinds that are evidence for it, who pays per POL-01 3, procedure, charges it can cause)
CAUSES: dict[str, dict] = {
    "hs_query": dict(label="Customs query on HS classification", kinds={"HS_QUERY"}, payer="Consignee",
                     sop="SOP-IMP-01", applies={"IMPORT_DND"}, end="release"),
    "valuation_query": dict(label="Customs query on declared value", kinds={"VALUATION_QUERY"}, payer="Consignee",
                            sop="SOP-IMP-02", applies={"IMPORT_DND"}, end="release"),
    "examination": dict(label="Customs physical examination", kinds={"EXAMINATION"},
                        payer="Consignee; waiver may be requested", sop="SOP-IMP-03", applies={"IMPORT_DND"},
                        end="release"),
    "permit": dict(label="Permit / agency approval pending", kinds={"PERMIT_PENDING"}, payer="Consignee",
                   sop="SOP-IMP-04", sop_export="SOP-EXP-02", payer_export="Exporter (customer)",
                   applies={"IMPORT_DND", "EXPORT_DETENTION", "PORT_STORAGE"}, end="release"),
    "duty": dict(label="Import duty / SST not paid", kinds={"DUTY_UNPAID"}, payer="Consignee", sop="SOP-IMP-05",
                 applies={"IMPORT_DND"}, end="release"),
    "do_hold": dict(label="D/O not released: freight or origin charges unpaid / original B/L not surrendered",
                    kinds={"DO_HOLD_FREIGHT"}, payer="Billed to consignee; recoverable from shipper",
                    sop="SOP-IMP-06", applies={"IMPORT_DND"}, end="release"),
    "doc_mismatch": dict(label="Document mismatch: B/L does not match invoice / packing list",
                         kinds={"DOC_DISCREPANCY", "AMENDMENT_WAIT", "DOC_MISMATCH"},
                         payer="Billed to consignee; recoverable from shipper", sop="SOP-IMP-07",
                         applies={"IMPORT_DND"}, end="release"),
    "vessel_delay": dict(label="Vessel delay", kinds={"VESSEL_DELAY"}, payer="No D&D effect (free time starts at "
                         "discharge)", sop="SOP-IMP-08", applies=set(), end="delay_days"),
    "congestion": dict(label="Port / yard congestion", kinds={"YARD_CONGESTION"},
                       payer="Claim from carrier or terminal", sop="SOP-IMP-08", applies={"IMPORT_DND"},
                       end="delay_days"),
    "haulier": dict(label="No haulier / trailer available", kinds={"NO_TRAILER"},
                    payer="Company (company-booked haulier), with supervisor approval", sop="SOP-IMP-09",
                    applies={"IMPORT_DND"}, end="gate_out"),
    "consignee_not_ready": dict(label="Consignee not ready to receive", kinds={"CONSIGNEE_NOT_READY"},
                                payer="Consignee", sop="SOP-IMP-09", applies={"IMPORT_DND"}, end="gate_out"),
    "missed_cutoff": dict(label="Missed vessel cut-off (late documents)", kinds={"MISSED_CUTOFF", "DOCS_LATE"},
                          payer="Exporter (customer)", sop="SOP-EXP-01", applies={"PORT_STORAGE", "EXPORT_DETENTION"},
                          end="sailing"),
    "vgm": dict(label="VGM certificate missing", kinds={"VGM_MISSING"}, payer="Exporter (customer)",
                sop="SOP-EXP-01", applies={"PORT_STORAGE", "EXPORT_DETENTION"}, end="sailing"),
    "k2_query": dict(label="Customs query on K2 export declaration", kinds={"K2_QUERY"}, payer="Exporter (customer)",
                     sop="SOP-EXP-02", applies={"EXPORT_DETENTION", "PORT_STORAGE"}, end="customs_approved"),
    "rolled": dict(label="Cargo rolled by carrier", kinds={"ROLLED"}, payer="Claim from carrier", sop="SOP-EXP-03",
                   applies={"PORT_STORAGE"}, end="sailing"),
    "empty_shortage": dict(label="No empty container at depot", kinds={"EMPTY_SHORTAGE"},
                           payer="Claim from carrier", sop="SOP-EXP-03", applies=set(), end="gate_out"),
}
KIND_TO_CAUSE = {k: c for c, d in CAUSES.items() for k in d["kinds"]}
# evidence weight by source: an authority's or carrier's own message counts most
WEIGHT = {"email_in": 3, "email_out": 2, "tracker": 2, "document": 2, "field": 1}
OPEN_STATUSES = {"HLD", "OPN", "BKD"}


@dataclass
class Hold:
    cause: str
    label: str
    payer: str
    procedure: str
    start: date | None
    end: date | None
    end_basis: str
    running: bool
    days: int | None
    evidence: list[dict] = field(default_factory=list)
    score: int = 0
    caused_days: int = 0
    caused_amount: Decimal = Decimal("0")
    notes: list[str] = field(default_factory=list)


@dataclass
class Answer:
    job: str
    direction: str
    status: str
    verdict: str                         # cause / not_enough_evidence
    main: Hold | None
    holds: list[Hold]
    charges: list[Charge]
    split: list[dict]
    unexplained_days: int
    unexplained_amount: Decimal
    reconciliation: list[dict]
    conflicts: list[str]
    missing: list[str]
    timeline: list[dict]
    confidence: str


def _day(s: str | None) -> date | None:
    return datetime.fromisoformat(s).date() if s else None


def _first(events, kind, after: date | None = None) -> date | None:
    ds = sorted(d for e in events if e["kind"] == kind and (d := _day(e["when"])) and (after is None or d >= after))
    return ds[0] if ds else None


def _sailing(events: list[dict], s: Shipment) -> tuple[date | None, bool, bool]:
    """(sailing date, missed the planned vessel, estimated) for exports."""
    nxt = [date.fromisoformat(e["facts"]["next_sailing"]) for e in events
           if e["kind"] in ("ROLLED", "MISSED_CUTOFF") and e["facts"].get("next_sailing")]
    missed = any(e["kind"] in ("ROLLED", "MISSED_CUTOFF", "DOCS_LATE", "VGM_MISSING") for e in events)
    if nxt:
        return max(nxt), True, False
    if missed and s.job.eta_etd:
        return s.job.eta_etd + timedelta(days=7), True, True
    return s.job.eta_etd, False, False


def _release(events, after: date | None) -> tuple[date | None, str]:
    """First release on or after the hold started (an earlier release belongs to an earlier step)."""
    for kind, basis in (("RELEASED", "release / D/O email"), ("CUSTOMS_APPROVED", "customs approval date"),
                        ("GATE_OUT", "first gate-out")):
        d = _first(events, kind, after=after)
        if d:
            return d, basis
    return None, ""


def _evidence_ref(e: dict) -> dict:
    return {"source_type": e["source_type"], "source": e["source"], "when": e["when"], "kind": e["kind"],
            "text": e.get("text", "")[:300], "facts": e.get("facts", {})}


def build_holds(events: list[dict], s: Shipment, today: date) -> tuple[list[Hold], list[str]]:
    conflicts: list[str] = []
    by_cause: dict[str, list[dict]] = {}
    for e in events:
        c = KIND_TO_CAUSE.get(e["kind"])
        if c:
            by_cause.setdefault(c, []).append(e)
    export = s.job.direction == "EXPORT"
    sail, missed, sail_est = _sailing(events, s) if export else (None, False, False)
    gate_ins = sorted(c.gate_in for c in s.containers if c.gate_in)
    cutoff = next((t.cutoff for t in s.tracker if t.cutoff), None)
    holds = []
    for cause, evs in by_cause.items():
        spec = CAUSES[cause]
        dated = sorted(d for e in evs if (d := _day(e["when"])))
        start = dated[0] if dated else None
        end, basis, running, days = None, "", False, None
        rule = spec["end"]
        if rule == "release":
            end, basis = _release(events, start)
            if export:
                end = _first(events, "CUSTOMS_APPROVED", after=start) or _first(events, "PERMIT_APPROVED", after=start)
                basis = "customs / permit approval date"
        elif rule == "customs_approved":
            end, basis = _first(events, "CUSTOMS_APPROVED", after=start), "customs approval date"
        elif rule == "gate_out":
            end, basis = (_first(events, "GATE_OUT", after=start) if start else None), "first gate-out after the hold"
        elif rule == "sailing":
            end, basis = sail, ("next weekly sailing (estimated)" if sail_est else "sailing date")
            start = s.job.eta_etd if s.job.eta_etd and (start is None or s.job.eta_etd < start) else start
            basis += "; hold counted from the planned sailing"
        elif rule == "delay_days":
            dd = max((e["facts"].get("delay_days") or 0 for e in evs), default=0)
            if start and dd:
                end, basis = start + timedelta(days=dd), f"{dd} days stated in the notice"
        if start and end is None and s.job.status in OPEN_STATUSES:
            end, running, basis = today, True, "still open today"
        if start and end:
            days = max(0, (end - start).days)
        # a terminal-wide advisory is context for every job in port, not a statement about this job: weight 1
        score = sum(1 if e.get("link") == "terminal and dates in port"
                    else WEIGHT["email_in" if e.get("direction") == "in" else "email_out"] if e["source_type"] == "email"
                    else WEIGHT.get(e["source_type"], 1) for e in evs)
        label = spec["label"]
        payer = spec.get("payer_export", spec["payer"]) if export else spec["payer"]
        sop = spec.get("sop_export", spec["sop"]) if export else spec["sop"]
        h = Hold(cause=cause, label=label, payer=payer, procedure=sop, start=start, end=end, end_basis=basis,
                 running=running, days=days, evidence=[_evidence_ref(e) for e in evs], score=score)
        if start is None:
            h.notes.append("only undated evidence (remark or document check): hold dates unknown")
        holds.append(h)

    # conflicts between sources
    for h in holds:
        if h.cause == "permit":
            approved = [p.approved for p in s.permits if p.approved]
            later = [e for e in h.evidence if e["when"] and approved and _day(e["when"]) > max(approved)]
            if later:
                conflicts.append(f"Permit approved on {max(approved)} in the permit master "
                                 f"({s.permits[0].src}), but {later[0]['source']} on {later[0]['when'][:10]} "
                                 f"still says it is pending")
        if h.cause == "permit" and s.permits and all(p.approved for p in s.permits)                 and all(e["when"] is None for e in h.evidence):
            approved = max(p.approved for p in s.permits)
            conflicts.append(f"A remark says the permit is pending, but the permit master ({s.permits[0].src}) "
                             f"shows it approved on {approved}")
            h.score -= 2
            h.notes.append("undated remark contradicted by the permit master")
        if h.cause == "missed_cutoff" and cutoff and gate_ins and gate_ins[-1] <= cutoff:
            carrier_says = [e for e in h.evidence if e["facts"].get("check")]
            if carrier_says:
                conflicts.append(f"{carrier_says[0]['source']} says the containers missed the cut-off, but they "
                                 f"gated in on {gate_ins[-1]}, on or before the cut-off {cutoff}")
                h.score -= 3
                h.notes.append("contradicted by gate-in date")
    return holds, conflicts


def split_charges(charges: list[Charge], holds: list[Hold]) -> tuple[list[dict], int, Decimal]:
    """POL-01 2.2/2.3 per container: days caused = min(chargeable days left, hold days); amount pro rata.
    Holds are applied in date order; days no hold explains stay unexplained."""
    split: dict[str, dict] = {}
    unexplained_days, unexplained_amt = 0, Decimal("0")
    ordered = sorted([h for h in holds if h.days], key=lambda h: (h.start or date.max, -h.score))
    for ch in charges:
        if not ch.chargeable:
            continue
        left = ch.chargeable
        for h in ordered:
            if ch.kind not in CAUSES[h.cause]["applies"] or left <= 0:
                continue
            if h.notes and "contradicted by gate-in date" in h.notes:
                continue
            n = min(left, h.days)
            amt = (ch.amount * n / ch.chargeable).quantize(Decimal("0.01"), ROUND_HALF_UP)
            left -= n
            row = split.setdefault(h.cause, {"cause": h.cause, "label": h.label, "payer": h.payer, "days": 0,
                                             "amount": Decimal("0"), "containers": []})
            row["days"] += n
            row["amount"] += amt
            row["containers"].append(f"{ch.container} {ch.kind} {n}d")
            h.caused_days += n
            h.caused_amount += amt
        if left:
            unexplained_days += left
            unexplained_amt += (ch.amount * left / ch.chargeable).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return list(split.values()), unexplained_days, unexplained_amt


def invoice_checks(events: list[dict], charges: list[Charge]) -> list[str]:
    out = []
    imp = [c for c in charges if c.kind == "IMPORT_DND"]
    for e in events:
        f = e["facts"]
        if e["kind"] == "DND_INVOICE" and imp and "amount_myr" in f:
            ours = sum((c.amount for c in imp), Decimal("0"))
            days = max(c.chargeable for c in imp)
            if Decimal(f["amount_myr"]) != ours or f.get("chargeable_days") not in (None, days):
                out.append(f"Carrier invoice {e['source']} says {f.get('chargeable_days')} day(s), "
                           f"RM {f['amount_myr']}; the tariff gives {days} day(s), RM {ours} "
                           f"(POL-01 5: dispute with written finding)")
        if e["kind"] == "RELEASED" and f.get("free_time_ends") and imp:
            # the release emails give the day charging starts (discharge + free days) as "free time ends"
            ends = (imp[0].start + timedelta(days=imp[0].free_days)).isoformat()
            if f["free_time_ends"] != ends:
                out.append(f"{e['source']} says free time ends {f['free_time_ends']}; from the discharge date "
                           f"and TAR-01 free days it is {ends}")
    return out


def explain_job(job: str, ds: Dataset, events: list[dict], general: list[dict], today: date) -> Answer:
    s = ds.shipments[job]
    export = s.job.direction == "EXPORT"
    # terminal-wide congestion advisories that fall while this job's boxes were in port
    terminals = {e["facts"].get("terminal", "") for e in events if e["kind"] == "ETA_NOTICE"}
    discharged = [c.discharged for c in s.containers if c.discharged]
    gate_outs = [c.gate_out for c in s.containers if c.gate_out]
    if discharged and not export:
        lo, hi = min(discharged), max(gate_outs) if gate_outs else today
        for g in general:
            d = _day(g["when"])
            t = g["facts"].get("terminal", "")
            if g["kind"] == "YARD_CONGESTION" and d and lo <= d <= hi and any(t and t in x for x in terminals):
                events = events + [dict(g, job=job, link="terminal and dates in port")]
    holds, conflicts = build_holds(events, s, today)
    # the carrier's "did not make cut-off" notice is a consequence: when a root cause (permit, K2 query, VGM ...)
    # is also recorded and nothing says documents were late, the root cause carries the days up to the sailing
    # actually taken, and the cut-off notice is shown as its consequence (step-11 error analysis)
    live = [h for h in holds if h.score > 0 and "contradicted by gate-in date" not in h.notes]
    outcome = [h for h in live if h.cause == "missed_cutoff"
               and not any(e["kind"] == "DOCS_LATE" for e in h.evidence)]
    roots = [h for h in live if h not in outcome]
    if outcome and roots:
        last = max((o.end for o in outcome if o.end), default=None)
        first = min((o.start for o in outcome if o.start), default=None)
        for r in roots:
            if last and r.start and first and r.start <= first and not r.running and (r.end is None or r.end < last):
                r.end = last
                r.days = (r.end - r.start).days
                r.end_basis += "; extended to the sailing taken after the cut-off it caused"
        for o in outcome:
            o.notes.append("consequence of the root cause: its days are counted under the root cause")
            o.days = 0
    sail, missed, _ = _sailing(events, s) if export else (None, False, False)
    charges, notes = job_charges(s, ds.reference, today, sail if missed else None, missed)
    split, un_days, un_amt = split_charges(charges, holds)
    recon = reconcile(charges, s)
    conflicts += invoice_checks(events, charges)
    for e in events:
        if "disagrees" in e.get("link", ""):
            conflicts.append(f"{e['source']}: linked by its containers; the {e['link'].split('(')[1].rstrip(')')}")
    missing = list(notes)

    real = roots if outcome and roots else live
    main = None
    if real:
        open_job = s.job.status in OPEN_STATUSES
        if open_job and any(h.running for h in real):
            main = max((h for h in real if h.running), key=lambda h: (h.score, h.start or date.min))
        else:
            main = max(real, key=lambda h: (h.caused_days, h.score, h.days or 0))
    verdict = "cause" if main else "not_enough_evidence"
    if not main:
        vague = [e for e in events if e["kind"] in ("VAGUE", "CUSTOMER_CHASE")]
        missing.append("No email, remark, document or field states a reason for the hold or delay"
                       + (f" ({len(vague)} message(s) or remark(s) only ask for status or give no reason)" if vague else ""))
    if un_days:
        missing.append(f"{un_days} chargeable day(s) (RM {un_amt}) are not explained by any recorded hold")
    sources = {e["source_type"] for e in (main.evidence if main else [])}
    if not main:
        confidence = "none"
    elif conflicts and any(main.cause in c or main.label.split()[0].lower() in c.lower() for c in conflicts):
        confidence = "low"
    elif len(sources) >= 2:
        confidence = "high"
    else:
        confidence = "medium"
    tl = [{"when": e["when"], "kind": e["kind"], "category": e["category"], "party": e["party"],
           "label": e["label"], "source": f"{e['source_type']}: {e['source']}"}
          for e in events if e["category"] in ("cause", "milestone") or e["kind"] == "DND_INVOICE"]
    return Answer(job=job, direction=s.job.direction, status=s.job.status, verdict=verdict, main=main,
                  holds=sorted(holds, key=lambda h: (h.start or date.max)), charges=charges, split=split,
                  unexplained_days=un_days, unexplained_amount=un_amt, reconciliation=recon,
                  conflicts=conflicts, missing=missing, timeline=tl, confidence=confidence)
