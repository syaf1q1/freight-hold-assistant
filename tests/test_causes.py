"""D&D arithmetic (TAR-01), day split by cause (POL-01), conflicts and the not-enough-evidence path.
Made-up data only."""
from datetime import date
from decimal import Decimal

import pytest

from fha.causes import explain_job
from fha.dnd import job_charges, reconcile, tier_amount
from fha.explain import render_text, to_record
from fha.ingest.legacy import Charge as Line
from fha.ingest.legacy import Container, Job
from fha.ingest.link import Dataset, Permit, Shipment
from fha.ingest.reference import CarrierTariff, Reference, StorageRule, TariffTier
from fha.ingest.tracker import TrackerRow

TODAY = date(2026, 11, 20)
PLCN = CarrierTariff("PLCN", "Pelican Shipping", 5, 4, date(2026, 1, 1),
                     [TariffTier(5, Decimal(90), Decimal(160)), TariffTier(None, Decimal(150), Decimal(260))],
                     "REF_carrier_free_time_and_tariff.csv:line 6")
REF = Reference({"PLCN": PLCN}, StorageRule(4, Decimal(30), Decimal(60), "REF:line 11"), {}, {})


def box(job, size="20", discharged=None, gate_out=None, gate_in=None, empty_return=None, n="ABCU1234560"):
    return Container(job, n, n, True, size, "GP", "S", discharged, gate_out, gate_in, empty_return,
                     f"LEGACY_CONTAINER_LIST.csv:line 1")


def ship(job, direction, boxes, eta, status="CLS", permits=(), tracker=(), charges=()):
    s = Shipment(job=Job(job, direction, "X", None, "PLCN", "PELICAN BAY", eta, status, "LEGACY_JOB_LIST.txt:line 1"),
                 customer_party_id="P1", containers=list(boxes), permits=list(permits), charges=list(charges))
    s.tracker = list(tracker)
    return s


def ds_of(*ships):
    return Dataset(shipments={s.job.job: s for s in ships}, by_bl={}, by_container={}, parties={}, reference=REF,
                   issues=[])


def ev(kind, when, category="cause", source_type="email", source="m.eml", direction="in", **facts):
    from fha.events import KINDS
    cat, party, label = KINDS[kind]
    return {"job": "IM260001", "when": when, "kind": kind, "category": cat, "party": party, "label": label,
            "source_type": source_type, "source": source, "text": "", "facts": facts, "link": "job number",
            "direction": direction}


def test_tiers_in_order_per_container():
    assert tier_amount(PLCN, "20", 6) == (Decimal(600), [(5, Decimal(90)), (1, Decimal(150))])
    assert tier_amount(PLCN, "40", 2)[0] == Decimal(320)


def test_import_free_time_starts_on_discharge_day_return_day_not_charged():
    s = ship("IM260001", "IMPORT", [box("IM260001", discharged=date(2026, 10, 24), empty_return=date(2026, 11, 4))],
             date(2026, 10, 23))
    (c,), _ = job_charges(s, REF, TODAY)
    assert (c.days, c.chargeable, c.amount, c.running) == (11, 6, Decimal(600), False)


def test_still_out_runs_to_today_and_export_storage_estimate():
    s = ship("IM260001", "IMPORT", [box("IM260001", discharged=date(2026, 11, 14))], date(2026, 11, 13), "REL")
    (c,), _ = job_charges(s, REF, TODAY)
    assert c.running and c.chargeable == 1 and c.amount == Decimal(90)
    # export that gated in after the cut-off: storage to the next weekly sailing, marked as an estimate
    e = ship("EX260002", "EXPORT", [box("EX260002", "40", gate_out=date(2026, 11, 15), gate_in=date(2026, 11, 20))],
             date(2026, 11, 21), "BKD",
             tracker=[TrackerRow("EXPORT", 2, "EX260002", None, [], None, date(2026, 11, 19), "", "", "", "", "T!R2")])
    charges, notes = job_charges(e, REF, TODAY)
    st = next(c for c in charges if c.kind == "PORT_STORAGE")
    assert (st.end, st.chargeable, st.amount, st.estimated) == (date(2026, 11, 28), 4, Decimal(240), True)
    assert any("next weekly sailing" in n for n in notes)


def test_reconcile_reports_legacy_line_whose_days_disagree_with_amount():
    s = ship("IM260001", "IMPORT", [box("IM260001", discharged=date(2026, 11, 14))], date(2026, 11, 13), "REL",
             charges=[Line("IM260001", 1, "DEM", "DEMURRAGE/DETENTION 4D", "MYR", Decimal("90.00"), None, "I1",
                           TODAY, 4, "LEGACY_CHARGES.csv:line 9")])
    charges, _ = job_charges(s, REF, TODAY)
    (row,) = reconcile(charges, s)
    assert row["calculated"] == "90" and row["billed"] == "90.00" and not row["match"] and row["note"]


def test_split_follows_pol01_and_names_payer():
    s = ship("IM260001", "IMPORT", [box("IM260001", discharged=date(2026, 10, 24), gate_out=date(2026, 10, 31),
                                        empty_return=date(2026, 11, 4))], date(2026, 10, 23))
    events = [ev("DOC_DISCREPANCY", "2026-10-23T13:25", direction="out"),
              ev("RELEASED", "2026-10-26T15:40", source="r.eml", direction="out"),
              ev("DOC_MISMATCH", None, source_type="document", source="BL.pdf#p1, PL.pdf#p1")]
    a = explain_job("IM260001", ds_of(s), events, [], TODAY)
    assert a.main.cause == "doc_mismatch" and a.main.days == 3 and a.confidence == "high"
    # 6 chargeable days, hold 3 days -> 3 days caused (min), 3 unexplained; amount pro rata of RM 600
    assert a.split[0]["days"] == 3 and a.split[0]["amount"] == Decimal("300.00")
    assert "recoverable from shipper" in a.split[0]["payer"]
    assert a.unexplained_days == 3
    text = render_text(a)
    assert "BL.pdf#p1" in text and "PL.pdf#p1" in text and "RM 600.00" in text


def test_not_enough_evidence_does_not_invent():
    s = ship("IM260001", "IMPORT", [box("IM260001", discharged=date(2026, 10, 1), empty_return=date(2026, 10, 10))],
             date(2026, 10, 1))
    events = [ev("CUSTOMER_CHASE", "2026-10-05T10:00"), ev("VAGUE", None, source_type="tracker", source="T!R1")]
    a = explain_job("IM260001", ds_of(s), events, [], TODAY)
    assert a.verdict == "not_enough_evidence" and a.main is None and a.split == []
    assert a.unexplained_days == 4
    assert "not enough evidence" in render_text(a)
    assert to_record(a)["main_cause"] is None


def test_permit_conflict_lowers_confidence():
    s = ship("IM260001", "IMPORT", [box("IM260001", discharged=date(2026, 8, 25))], date(2026, 8, 24),
             permits=[Permit("Import licence", "P1", date(2026, 8, 12), date(2026, 8, 20), "APR", "SE16_PRMMST.txt:line 2")])
    events = [ev("PERMIT_PENDING", "2026-08-25T10:43", direction="out"),
              ev("RELEASED", "2026-08-31T12:00", source="r.eml", direction="out")]
    a = explain_job("IM260001", ds_of(s), events, [], TODAY)
    assert a.main.cause == "permit" and a.confidence == "low"
    assert any("still says it is pending" in c for c in a.conflicts)


def test_carrier_cutoff_claim_contradicted_by_gate_in():
    s = ship("EX260002", "EXPORT", [box("EX260002", "40", gate_out=date(2026, 7, 27), gate_in=date(2026, 7, 31))],
             date(2026, 8, 3),
             tracker=[TrackerRow("EXPORT", 2, "EX260002", None, [], None, date(2026, 8, 1), "", "", "", "", "T!R2")])
    events = [ev("ROLLED", "2026-08-01T09:00", next_sailing="2026-08-10"),
              ev("MISSED_CUTOFF", "2026-08-02T12:00", source="c.eml", next_sailing="2026-08-10",
                 check="compare gate-in with cut-off")]
    a = explain_job("EX260002", ds_of(s), events, [], TODAY)
    assert a.main.cause == "rolled" and a.split[0]["payer"] == "Claim from carrier"
    assert any("gated in" in c for c in a.conflicts)


# --- rules added after the step-11 error analysis -------------------------------------------------------------
def test_carrier_cutoff_notice_is_a_consequence_of_a_root_cause():
    """Customs queried the K2 and the carrier then said the boxes missed cut-off: the K2 query is the answer."""
    s = ship("EX260002", "EXPORT", [box("EX260002", "40", gate_out=date(2026, 11, 5), gate_in=date(2026, 11, 9))],
             date(2026, 11, 8))
    events = [ev("K2_QUERY", "2026-11-04T10:30", direction="out"),
              ev("MISSED_CUTOFF", "2026-11-09T16:54", source="c.eml", next_sailing="2026-11-17")]
    a = explain_job("EX260002", ds_of(s), events, [], TODAY)
    assert a.main.cause == "k2_query"
    assert any(h.cause == "missed_cutoff" for h in a.holds)
    # the days after the missed cut-off are caused by the K2 query, not by "late documents"
    assert {r["cause"] for r in a.split} == {"k2_query"}
    # late documents stated in an email keep missed cut-off as the cause
    events.append(ev("DOCS_LATE", "2026-11-06T09:00", source="d.eml", direction="out"))
    assert explain_job("EX260002", ds_of(s), events, [], TODAY).main.cause == "missed_cutoff"


def test_undated_permit_remark_against_approved_permit_master():
    s = ship("EX260002", "EXPORT", [box("EX260002", "40", gate_out=date(2026, 11, 5), gate_in=date(2026, 11, 9))],
             date(2026, 11, 8),
             permits=[Permit("Export cert", "P1", date(2026, 10, 27), date(2026, 10, 30), "APR", "SE16_PRMMST.txt:line 4")])
    events = [ev("PERMIT_PENDING", None, source_type="tracker", source="T!R30"),
              ev("K2_QUERY", "2026-11-04T10:30", direction="out")]
    a = explain_job("EX260002", ds_of(s), events, [], TODAY)
    assert a.main.cause == "k2_query"
    assert any("permit master" in c for c in a.conflicts)


def test_terminal_advisory_does_not_outrank_the_jobs_own_evidence():
    s = ship("IM260001", "IMPORT", [box("IM260001", discharged=date(2026, 11, 14), gate_out=date(2026, 11, 20))],
             date(2026, 11, 13))
    events = [ev("ETA_NOTICE", "2026-11-08T14:36", direction="out", terminal="Westports (Pulau Indah)"),
              ev("HS_QUERY", "2026-11-15T16:42", direction="out")]
    advisory = dict(ev("YARD_CONGESTION", "2026-11-15T09:00", source="adv.eml", terminal="Westports"), job=None,
                    link="terminal-wide")
    a = explain_job("IM260001", ds_of(s), events, [advisory], TODAY)
    assert a.main.cause == "hs_query"
