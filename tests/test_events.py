"""Email reading, event rules, linking and timeline order, on made-up data only."""
from datetime import date, datetime
from pathlib import Path

import pytest

from fha.emails.reader import read_email, register_names, strip_signature
from fha.events import (classify_email, classify_remark, email_events, email_facts, field_events, link_email,
                        timeline, tracker_events)
from fha.ingest.legacy import Container, Job
from fha.ingest.link import Dataset, Permit, Shipment
from fha.ingest.tracker import TrackerRow

C1 = "ABCU1234560"  # valid check digit


def eml(tmp_path: Path, name: str, frm: str, to: str, subject: str, body: str,
        date_hdr: str = "Tue, 15 Sep 2026 14:30:00 +0800") -> Path:
    p = tmp_path / name
    p.write_text(f"From: {frm}\nTo: {to}\nDate: {date_hdr}\nSubject: {subject}\nMessage-ID: <x@y>\n"
                 f"MIME-Version: 1.0\nContent-Type: text/plain; charset=utf-8\n\n{body}", encoding="utf-8")
    return p


@pytest.fixture
def ds():
    def ship(job, direction, vessel, eta, party, bl=None, containers=(), permits=()):
        j = Job(job, direction, "X", bl, "PLCN", vessel, eta, "HLD", f"LEGACY_JOB_LIST.txt:line {job[-2:]}")
        cs = [Container(job, c, c, True, "40", "GP", "S1", date(2026, 9, 20), date(2026, 9, 28), None,
                        date(2026, 10, 2), f"LEGACY_CONTAINER_LIST.csv:line {i}") for i, c in enumerate(containers)]
        return Shipment(job=j, customer_party_id=party, containers=cs, permits=list(permits))
    sh = {
        "IM260001": ship("IM260001", "IMPORT", "PELICAN BAY", date(2026, 9, 18), "P1", "PLCN26000001", [C1],
                         [Permit("Import permit", "PRM1", date(2026, 9, 1), None, "PND", "SE16_PRMMST.txt:line 2")]),
        "IM260002": ship("IM260002", "IMPORT", "PELICAN BAY", date(2026, 9, 20), "P2"),
        "EX260003": ship("EX260003", "EXPORT", "ORCHID SUN", date(2026, 9, 25), "P2"),
    }
    sh["IM260001"].tracker = [TrackerRow("AUG 26", 5, "IM260001", None, [], None, None, "hold",
                                         "permit pnd - agency want more doc", "", "", "Ops_Tracker.xlsx!AUG 26!R5")]
    parties = {"P1": {"NAME": "Alpha Trading Sdn Bhd"}, "P2": {"NAME": "Zorvan Quillet Sdn Bhd"}}
    return Dataset(shipments=sh, by_bl={"PLCN26000001": "IM260001"}, by_container={C1: ["IM260001"]},
                   parties=parties, reference=None, issues=[])


def test_read_email_parses_headers_time_and_body(tmp_path):
    p = eml(tmp_path, "a.eml", "Brenwick Tan <brenwick@alpha.test>", "Ops <ops@ourco.test>",
            "Update please IM260001", "Hi team,\nany update?\n\nBest regards,\nBrenwick Tan\nTel: 012-3456789",
            date_hdr="Tue, 15 Sep 2026 06:30:00 +0000")
    e = read_email(p)
    assert e.sent == datetime(2026, 9, 15, 14, 30)  # shown in Malaysia time
    assert e.sender.domain == "alpha.test" and e.inbound
    assert strip_signature(e.body) == "Hi team,\nany update?"


@pytest.mark.parametrize("subject,body,kind", [
    ("Customs query HS code - IM260001", "Tariff classification of 'X' declared under HS 69072100 is doubtful. "
                                         "Customs suggests HS 69072110.", "HS_QUERY"),
    ("Valuation query - IM260001", "declared CIF value is lower than reference price", "VALUATION_QUERY"),
    ("Duty payment required - IM260001", "Import duty and SST payable; release only after payment", "DUTY_UNPAID"),
    ("Permit not approved yet - IM260001", "The Import permit has not been approved.", "PERMIT_PENDING"),
    ("D/O hold - PLCN26000001", "D/O for B/L PLCN26000001 cannot be released. Ocean freight unpaid", "DO_HOLD_FREIGHT"),
    ("Vessel delay notice", "PELICAN BAY V.33N is delayed due to adverse weather.", "VESSEL_DELAY"),
    ("RE: trailer IM260001", "Boss, no trailer available this week", "NO_TRAILER"),
    ("RE: Released IM260001", "our warehouse is full until 12/07. Gudang penuh.", "CONSIGNEE_NOT_READY"),
    ("VGM missing - EX260003", "We have not received the VGM certificate", "VGM_MISSING"),
    ("Booking PLCN26000001 - vessel update", "container(s) did not make cut-off", "MISSED_CUTOFF"),
    ("Update please IM260001", "Boleh update status kontena? Customer dah marah.", "CUSTOMER_CHASE"),
    ("Lunch on Friday?", "Hi team, lunch at the kopitiam?", "GENERAL"),
    ("D/O status PLCN26000001", "Pls see attached.", None),
])
def test_email_rules(subject, body, kind):
    assert classify_email(subject, body) == kind


def test_facts_are_read_from_text():
    f = email_facts("DND_INVOICE", "Discharge date 17/06/2026, empty return 28/06/2026. Combined free time 5 days, "
                                   "6 chargeable day(s). Total RM 1,060.00.")
    assert f == {"discharge": "2026-06-17", "empty_return": "2026-06-28", "free_days": 5,
                 "chargeable_days": 6, "amount_myr": "1060.00"}
    f = email_facts("VESSEL_DELAY", "Revised ETA Port Klang: 28/06/2026 (previously 22/06/2026).")
    assert f["delay_days"] == 6


@pytest.mark.parametrize("remark,kind", [
    ("lesen eksport tunggu", "PERMIT_PENDING"), ("tunggu VGM", "VGM_MISSING"), ("kontena kosong takde", "EMPTY_SHORTAGE"),
    ("D/O belum release, frt origin tak bayar", "DO_HOLD_FREIGHT"), ("k2 kena query kastam", "K2_QUERY"),
    ("BL vs inv mismatch. shipper amend BL", "DOC_DISCREPANCY"), ("CE selected, consignee attend", "EXAMINATION"),
    ("delay - pls chase", "VAGUE"), ("delivered", "STATUS_NOTE"), ("", None),
])
def test_remark_rules(remark, kind):
    assert classify_remark(remark) == kind


def test_linking_by_each_reference(tmp_path, ds):
    def link(subject, body=""):
        return link_email(read_email(eml(tmp_path, "l.eml", "a <a@x.test>", "b <b@ourco.test>",
                                         subject, body)), ds)
    assert link("Update please IM260001") == (["IM260001"], "job number")
    assert link("D&D invoice PLCN26000001") == (["IM260001"], "B/L number")
    assert link("pls check", "pls check this one abcu-123456-0") == (["IM260001"], "container number")
    assert link("RE: PELICAN BAY V.33N / Zorvan Quillet Sdn - status?") == (["IM260002"], "vessel and customer")
    assert link("Update please IM269999") == ([], "")


def test_email_events_report_unknown_jobs_and_broadcasts(tmp_path, ds):
    folder = tmp_path / "mail"
    folder.mkdir()
    eml(folder, "1.eml", "Cust <c@zorvanquillet.test>", "ops <o@ourco.test>",
        "Update please IM269999", "any update on IM269999?")
    eml(folder, "2.eml", "Line <l@pelican.test>", "ops <o@ourco.test>", "Vessel delay notice",
        "Please be informed PELICAN BAY V.33N is delayed due to adverse weather. Revised ETA Port Klang: "
        "24/09/2026 (previously 19/09/2026).")
    from fha.emails.reader import read_emails
    events, skipped = email_events(read_emails(folder), ds, mask=lambda t: t)
    assert skipped == [{"file": "1.eml", "reason": "job number not in job list: IM269999 (CUSTOMER_CHASE)",
                        "jobs": ["IM269999"]}]
    assert sorted(e.job for e in events) == ["IM260001", "IM260002"]  # both on that vessel near the old ETA
    assert all(e.kind == "VESSEL_DELAY" and e.facts["delay_days"] == 5 for e in events)


def test_tracker_and_field_events_keep_sources(ds):
    ev = tracker_events(ds, mask=lambda t: t) + field_events(ds)
    t = [e for e in ev if e.source_type == "tracker"]
    assert t[0].kind == "PERMIT_PENDING" and t[0].source == "Ops_Tracker.xlsx!AUG 26!R5" and t[0].when is None
    kinds = {e.kind for e in ev if e.job == "IM260001"}
    assert {"ETA", "DISCHARGED", "GATE_OUT", "EMPTY_RETURNED", "PERMIT_APPLIED"} <= kinds
    order = [e.kind for e in timeline([e for e in ev if e.job == "IM260001"])]
    assert order.index("PERMIT_APPLIED") < order.index("ETA") < order.index("DISCHARGED") < order.index("GATE_OUT")
    assert order[-1] == "PERMIT_PENDING"  # undated remark goes last


def test_header_names_are_masked_in_greeting_and_signature(tmp_path):
    from fha.emails.reader import mask_email
    from fha.privacy.gateway import PrivacyGateway, build_dictionary
    from fha.privacy.vault import Vault, new_key
    gw = PrivacyGateway(Vault(tmp_path / "v.db", new_key()), build_dictionary({}))
    p = eml(tmp_path, "n.eml", "Chia Soon Huat <csh@alpha.test>", "Pellara Hajar <pellara@ourco.test>",
            "Update please IM260001", "Dear Pellara,\nany update?\n\nBest regards,\nChia Soon Huat")
    e = read_email(p)
    register_names([e], gw)
    m = mask_email(e, gw)
    text = str(m).lower()
    assert "chia" not in text and "pellara" not in text and "csh@" not in text


def test_typed_job_number_that_disagrees_with_containers(tmp_path, ds):
    e = read_email(eml(tmp_path, "t.eml", "ops <o@ourco.test>", "c <c@x.test>",
                       "Released - D/O ready IM260002", "D/O issued for ABCU 123456 0."))
    assert link_email(e, ds) == (["IM260001"], "container number (job number IM260002 in the email disagrees)")


def test_delay_notice_needs_matching_voyage_and_an_import():
    from fha.events import vessel_jobs
    from fha.ingest.legacy import Job
    from fha.ingest.link import Dataset, Shipment
    from datetime import date as d

    def sh(job, direction):
        return Shipment(job=Job(job, direction, "X", None, "PLCN", "PELICAN CREST", d(2026, 11, 21), "OPN", "L:1"),
                        customer_party_id="P1", containers=[], permits=[], charges=[])
    ds = Dataset(shipments={j: sh(j, dr) for j, dr in [("IM260093", "IMPORT"), ("IM260098", "IMPORT"),
                                                         ("EX260060", "EXPORT")]},
                 by_bl={}, by_container={}, parties={}, reference=None, issues=[])
    voy = {"IM260093": {"47S"}, "IM260098": {"47E"}, "EX260060": {"47S"}}
    assert vessel_jobs("PELICAN CREST", "2026-11-21", ds, voyage="47S", voyages=voy) == ["IM260093"]
    # a job whose emails name no voyage is still linked by vessel and date
    assert vessel_jobs("PELICAN CREST", "2026-11-21", ds, voyage="47S", voyages={}) == ["IM260093", "IM260098"]
