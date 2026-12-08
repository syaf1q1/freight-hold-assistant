"""Turn a cause Answer into a masked, JSON-safe record and a short staff-facing explanation.

The explanation here is a deterministic template built only from the Answer (masked events, system fields
and code arithmetic). A cloud model may later rewrite it more naturally, but only from this same record, and
its text is checked against it; this template is the fallback whenever the model is off or fails the check.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from .causes import Answer, Hold


def _d(x: date | None) -> str:
    return x.strftime("%d %b %Y") if x else "unknown date"


def _rm(x: Decimal) -> str:
    return f"RM {x:,.2f}"


def _hold_dict(h: Hold) -> dict:
    return {"cause": h.cause, "label": h.label, "payer": h.payer, "procedure": h.procedure,
            "start": h.start.isoformat() if h.start else None, "end": h.end.isoformat() if h.end else None,
            "end_basis": h.end_basis, "running": h.running, "days": h.days, "score": h.score,
            "caused_days": h.caused_days, "caused_amount": str(h.caused_amount), "notes": h.notes,
            "evidence": h.evidence}


def to_record(a: Answer) -> dict:
    total_days = sum(c.chargeable for c in a.charges)
    total_amt = sum((c.amount for c in a.charges), Decimal("0"))
    return {
        "job": a.job, "direction": a.direction, "status": a.status, "verdict": a.verdict,
        "confidence": a.confidence, "main_cause": _hold_dict(a.main) if a.main else None,
        "other_holds": [_hold_dict(h) for h in a.holds if h is not a.main],
        "dnd": {
            "total_chargeable_days": total_days, "total_amount": str(total_amt),
            "running": any(c.running for c in a.charges), "estimated": any(c.estimated for c in a.charges),
            "containers": [{"container": c.container, "size": c.size, "kind": c.kind, "start": c.start.isoformat(),
                            "end": c.end.isoformat(), "running": c.running, "estimated": c.estimated,
                            "days": c.days, "free_days": c.free_days, "chargeable": c.chargeable,
                            "amount": str(c.amount), "tiers": [[n, str(r)] for n, r in c.tiers],
                            "sources": c.sources} for c in a.charges],
            "split": [dict(r, amount=str(r["amount"])) for r in a.split],
            "unexplained_days": a.unexplained_days, "unexplained_amount": str(a.unexplained_amount),
            "rules": "TAR-01 v3 (free time, tiers, storage); POL-01 v2 2.2-2.3 (days by cause), 3 (who pays)",
            "reconciliation": a.reconciliation,
        },
        "conflicts": a.conflicts, "missing": a.missing, "timeline": a.timeline,
        "explanation": render_text(a),
    }


def render_text(a: Answer) -> str:
    lines: list[str] = []
    if a.main:
        h = a.main
        when = f"from {_d(h.start)}" + (f" to {_d(h.end)} ({h.end_basis}, {h.days} days)" if h.end else "")
        if h.running:
            when = f"since {_d(h.start)}, still open today ({h.days} day(s) so far)"
        lines.append(f"{a.job}: most likely cause: {h.label} ({h.procedure}), {when}. "
                     f"Confidence {a.confidence}.")
        refs = ", ".join(sorted({r.strip() for e in h.evidence for r in e["source"].split(",")}))
        lines.append(f"Evidence: {refs}.")
        others = [x for x in a.holds if x is not h and x.score > 0]
        if others:
            lines.append("Also recorded: " + "; ".join(
                f"{x.label} ({_d(x.start) if x.start else 'undated'})" for x in others) + ".")
    else:
        lines.append(f"{a.job}: not enough evidence to state a cause. " + " ".join(a.missing[:1]))

    total_days = sum(c.chargeable for c in a.charges)
    total_amt = sum((c.amount for c in a.charges), Decimal("0"))
    if total_days:
        running = " so far (still running)" if any(c.running for c in a.charges) else ""
        est = " (estimated to the next weekly sailing)" if any(c.estimated for c in a.charges) else ""
        lines.append(f"D&D: {total_days} chargeable container-day(s), {_rm(total_amt)}{running}{est}.")
        for r in a.split:
            lines.append(f"- {r['days']} day(s), {_rm(r['amount'])}: {r['label']}. Paid by: {r['payer']}.")
        if a.unexplained_days:
            lines.append(f"- {a.unexplained_days} day(s), {_rm(a.unexplained_amount)}: no recorded hold explains "
                         f"these days.")
    elif a.charges:
        lines.append("D&D: none, all containers within free time.")
    for c in a.conflicts:
        lines.append(f"Check: {c}.")
    for m in a.missing[1 if not a.main else 0:]:
        if not m.startswith(f"{a.unexplained_days} chargeable"):
            lines.append(f"Note: {m}.")
    return "\n".join(lines)
