"""Demurrage, detention and port storage in code (TAR-01 v3 and POL-01 v2). Never estimated by a model.

Rules used (cited in answers):
- Import free time is combined D&D and starts on the day of discharge (TAR-01 1.2). Days are counted
  from discharge to empty return; the return day itself is not charged.
- Export detention starts when the empty container is picked up (TAR-01 1.3), until the full box gates in.
- Rolled export boxes pay port storage after 4 free days from gate-in until the vessel they sail on (TAR-01 4.1).
- Tiers are applied in order, per container (TAR-01 3.1).
- Containers still out on `today` are charged up to today and marked as still running.
- An export box that missed its vessel (gated in after the cut-off, or a roll / missed cut-off notice) sails
  on the next sailing named in the notice; when none is named we assume the next weekly sailing (ETD + 7
  days) and mark the amount as an estimate. The legacy system's storage accruals follow the same rule.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from .ingest.link import Shipment
from .ingest.reference import CarrierTariff, Reference

TARIFF_DOC = "TAR-01 v3"


@dataclass
class Charge:
    container: str
    size: str
    kind: str                 # IMPORT_DND / EXPORT_DETENTION / PORT_STORAGE
    start: date
    end: date
    running: bool             # end is "today": container not yet returned / gated in / loaded
    estimated: bool
    days: int
    free_days: int
    chargeable: int
    amount: Decimal
    tiers: list[tuple[int, Decimal]] = field(default_factory=list)  # (days, rate) per tier used
    sources: list[str] = field(default_factory=list)

    @property
    def chargeable_start(self) -> date:
        return self.start + timedelta(days=self.free_days)


def tier_amount(tariff: CarrierTariff, size: str, days: int) -> tuple[Decimal, list[tuple[int, Decimal]]]:
    left, total, used = days, Decimal("0"), []
    for t in tariff.tiers:
        if left <= 0:
            break
        rate = t.rate_40 if size.startswith("4") else t.rate_20
        n = left if t.up_to_days is None else min(left, t.up_to_days)
        total += rate * n
        used.append((n, rate))
        left -= n
    return total, used


def _charge(kind, c, start, end, running, free, tariff=None, flat_rate=None, sources=(), estimated=False):
    days = max(0, (end - start).days)
    chargeable = max(0, days - free)
    if tariff is not None:
        amount, tiers = tier_amount(tariff, c.size, chargeable)
    else:
        amount, tiers = flat_rate * chargeable, ([(chargeable, flat_rate)] if chargeable else [])
    return Charge(container=c.container, size=c.size, kind=kind, start=start, end=end, running=running,
                  estimated=estimated,
                  days=days, free_days=free, chargeable=chargeable, amount=amount, tiers=tiers,
                  sources=[c.src, *sources])


WEEKLY = timedelta(days=7)


def job_charges(s: Shipment, ref: Reference, today: date, next_sailing: date | None = None,
                missed_vessel: bool = False) -> tuple[list[Charge], list[str]]:
    """D&D for every container of a job. For exports, `next_sailing` / `missed_vessel` come from roll and
    missed cut-off events. Returns charges and notes about anything that could not be calculated."""
    notes: list[str] = []
    tariff = ref.tariffs.get(s.job.carrier_code or "")
    out: list[Charge] = []
    if tariff is None:
        return [], [f"no tariff for carrier {s.job.carrier_code!r}"]
    tsrc = f"{TARIFF_DOC} / {tariff.src}"
    for c in s.containers:
        if s.job.direction == "IMPORT":
            if not c.discharged:
                notes.append(f"{c.container}: not discharged yet, no D&D")
                continue
            end, running = (c.empty_return, False) if c.empty_return else (today, True)
            out.append(_charge("IMPORT_DND", c, c.discharged, end, running, tariff.import_free_days, tariff,
                               sources=[tsrc]))
        else:
            if c.gate_out:
                end, running = (c.gate_in, False) if c.gate_in else (today, True)
                out.append(_charge("EXPORT_DETENTION", c, c.gate_out, end, running, tariff.export_free_days,
                                   tariff, sources=[tsrc]))
            if c.gate_in and ref.storage:
                etd = s.job.eta_etd
                cutoff = next((t.cutoff for t in s.tracker if t.cutoff), None)
                missed = missed_vessel or bool(cutoff and c.gate_in > cutoff) or bool(etd and c.gate_in > etd)
                estimated = False
                if next_sailing:
                    sail = next_sailing
                elif missed and etd:
                    sail, estimated = etd + WEEKLY, True
                    notes.append(f"{c.container}: missed the {etd} sailing; storage estimated to the next weekly "
                                 f"sailing {sail} (no sailing date given yet)")
                else:
                    sail = etd
                if sail is None:
                    notes.append(f"{c.container}: no sailing date, port storage not calculated")
                    continue
                rate = ref.storage.rate_40 if c.size.startswith("4") else ref.storage.rate_20
                ch = _charge("PORT_STORAGE", c, c.gate_in, sail, sail > today, ref.storage.free_days,
                             flat_rate=rate, sources=[f"{TARIFF_DOC} 4.1 / {ref.storage.src}"], estimated=estimated)
                if ch.days > 0:
                    out.append(ch)
    return out, notes


def legacy_dnd(s: Shipment) -> dict[str, list]:
    """What the legacy system billed: DEM (import D&D), DET (export detention), STO (port storage)."""
    kinds = {"DEM": "IMPORT_DND", "DET": "EXPORT_DETENTION", "STO": "PORT_STORAGE"}
    out: dict[str, list] = {}
    for ch in s.charges:
        if ch.code in kinds:
            out.setdefault(kinds[ch.code], []).append(ch)
    return out


def reconcile(charges: list[Charge], s: Shipment) -> list[dict]:
    """Compare our totals per kind with the legacy charge lines. Differences are reported, not hidden."""
    billed = legacy_dnd(s)
    rows = []
    for kind in sorted({c.kind for c in charges if c.chargeable} | set(billed)):
        ours = [c for c in charges if c.kind == kind]
        ours_amt = sum((c.amount for c in ours), Decimal("0"))
        theirs = billed.get(kind, [])
        theirs_amt = sum((c.amount for c in theirs), Decimal("0"))
        ours_days = sorted(c.chargeable for c in ours if c.chargeable)
        theirs_days = sorted(c.days or 0 for c in theirs)
        note = ""
        if ours_amt == theirs_amt and ours_days != theirs_days:
            note = "amounts agree; the billed line's day count does not match its amount"
        rows.append({"kind": kind, "calculated": str(ours_amt), "billed": str(theirs_amt), "note": note,
                     "estimated": any(c.estimated for c in ours),
                     "calculated_days": ours_days, "billed_days": theirs_days,
                     "running": any(c.running for c in ours),
                     "match": ours_amt == theirs_amt and ours_days == theirs_days,
                     "billed_sources": [c.src for c in theirs]})
    return rows
