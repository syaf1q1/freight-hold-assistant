"""Ingest tests on small made-up files in the same messy formats as the real exports.
No project data is used or committed."""

from datetime import date
from decimal import Decimal

import openpyxl
import pytest

from fha.ingest.legacy import LegacyData, read_charges, read_container_list, read_job_list, read_se16
from fha.ingest.link import build
from fha.ingest.parse import (container_check_digit, container_valid, find_containers, normalise_container,
                              parse_amount, parse_date)
from fha.ingest.tracker import read_tracker

# check digits computed with ISO 6346: CSQU305438 -> 3 is the standard worked example
GOOD = "CSQU3054383"


def test_iso6346_check_digit():
    assert container_check_digit("CSQU305438") == 3
    assert container_valid(GOOD)
    assert not container_valid("CSQU3054384")


@pytest.mark.parametrize("raw", ["CSQU3054383", "csqu3054383", "CSQU 305438 3", "CSQU-3054383"])
def test_container_formats(raw):
    assert normalise_container(raw) == GOOD


def test_find_containers_in_free_text():
    assert find_containers("box csqu 305438 3, CSQU-3054383 and ABCU1234560") == [GOOD, "ABCU1234560"]


@pytest.mark.parametrize("text,value", [
    ("1.234,56", Decimal("1234.56")), ("830,00-", Decimal("-830.00")), ("12345.6", Decimal("12345.6")),
    ("4,1625", Decimal("4.1625")), ("", None),
])
def test_amounts(text, value):
    assert parse_amount(text) == value


@pytest.mark.parametrize("text,value", [
    ("03.07.2026", date(2026, 7, 3)), ("03.07.26", date(2026, 7, 3)), ("03/07/2026", date(2026, 7, 3)),
    ("2026-07-03 00:00:00", date(2026, 7, 3)), ("3-Jul", date(2026, 7, 3)), ("03/07", date(2026, 7, 3)),
    ("12 Ogos", date(2026, 8, 12)),
])
def test_dates(text, value):
    assert parse_date(text) == value


def test_bad_date_is_an_error_not_a_guess():
    with pytest.raises(ValueError):
        parse_date("next week")


JOB_LIST = """﻿SELATBESTARI LOGISTICS   JOB LISTING (ZJOBLST)     RUN 20.11.2026   PAGE 001

JOB NO     T CUSTOMER NAME           B/L NO               VESSEL            ETA/ETD    STAT
--------------------------------------------------------------------------------------------
IM260001   I Alpha Trading Sdn Bhd   ORCH26000001         ORCHID SUN        01.11.2026 HLD
EX260001   E Beta Long Name Industri PLCN26000002         PELICAN BAY       15.11.2026 BKD
                        *** SUBTOTAL ***     2 JOBS
"""

CONTAINERS = """CONTAINER MOVEMENT LISTING;;;;;;;RUN 20.11.26
JOB;CNTR NO;SZ;TY;SEAL;DISCH;GATE OUT;GATE IN;EMPTY RTN
IM260001;csqu 305438 3;40;GP;S123456;02.11.26;;;
-- page break --
CONTAINER MOVEMENT LISTING;;;;;;;RUN 20.11.26
JOB;CNTR NO;SZ;TY;SEAL;DISCH;GATE OUT;GATE IN;EMPTY RTN
EX260001;ABCU-1234560;20;GP;S654321;;10.11.26;;
"""

CHARGES = """JOB;LN;CODE;DESCRIPTION;CUR;AMOUNT;RATE;INVOICE;POSTED
IM260001;1;THC;TERMINAL HANDLING 40';MYR;1.050,00;1;INV00001;05.11.2026
IM260001;2;DEM;DEMURRAGE/DETENTION 12D;MYR;2.100,00;1;INV00001;05.11.2026
IM260001;3;CRD;CREDIT NOTE DEM WAIVER;MYR;300,00-;1;INV00002;06.11.2026
IM260001;4;OFR;OCEAN FREIGHT 40' Ningbo;USD;100,00;4,2;INV00001;05.11.2026
TOTAL IM260001;;;;;3.270,00;;;
"""


def write_exports(tmp_path):
    (tmp_path / "LEGACY_JOB_LIST.txt").write_text(JOB_LIST, encoding="utf-8")
    (tmp_path / "LEGACY_CONTAINER_LIST.csv").write_text(CONTAINERS, encoding="cp1252")
    (tmp_path / "LEGACY_CHARGES.csv").write_text(CHARGES, encoding="utf-8")
    (tmp_path / "SE16_PTYMST.txt").write_text(
        "Table Display: Table PTYMST\nNumber of rows: 2\n\n"
        "PARTYID\tNAME\tPTYPE\tCOUNTRY\tADDR\tREGNO\tNRIC\tCONTACT\tPHONE\tEMAIL\n"
        "C0001\tAlpha Trading Sdn Bhd\tLOCAL\tMY\tLot 1\t200001000001\t\tTest Person\t+60 3-000 0000\ta@x.test\n"
        "C0002\tBeta Long Name Industries Sdn Bhd\tLOCAL\tMY\tLot 2\t200001000002\t\tTest Two\t+60 3-000 0001\tb@x.test\n",
        encoding="utf-8")
    (tmp_path / "SE16_CUSREF.txt").write_text(
        "Table Display: Table CUSREF\n\nJOBNO\tFORMTYPE\tFORMNO\tSUBMITDT\tCUSSTATUS\tAPPRDT\tHSCODE\tCIFMYR\tDUTYMYR\n"
        "IM260001\tK1\tK1/26/PKL/0000001\t2026-11-02\tSUB\t\t29033900\t50000.00\t0\n"
        "EX260001\tK2\tK2/26/PKL/0000002\t2026-11-08\tAPR\t2026-11-09\t40151900\t20000.00\t0\n",
        encoding="utf-8")
    (tmp_path / "SE16_PRMMST.txt").write_text(
        "Table Display: Table PRMMST\n\nJOBNO\tPRMTYPE\tPRMNO\tAPPLDT\tAPPRDT\tSTATUS\n"
        "IM260001\tImport permit (hazardous / MITI-OGA)\tPRM000001\t2026-10-30\t\tPND\n", encoding="utf-8")
    (tmp_path / "REF_carrier_free_time_and_tariff.csv").write_text(
        "carrier_code,carrier,import_combined_free_days,export_empty_detention_free_days,tier_days,"
        "rate_20ft_RM_per_day,rate_40ft_RM_per_day,valid_from\n"
        "ORCH,Orchid Container Line,10,5,5,75,140,2026-01-01\n"
        "ORCH,Orchid Container Line,10,5,thereafter,125,225,2026-01-01\n\n"
        '"Port storage for rolled export boxes (after 4 free days): 20ft RM30/day, 40ft RM60/day"\n',
        encoding="utf-8")
    (tmp_path / "REF_hs_codes_and_permits.csv").write_text(
        "hs_code,description,direction,permit_or_approval_needed\n"
        "29033900,Refrigerant gas,IMPORT,Import permit (hazardous / MITI-OGA)\n"
        "40151900,Nitrile gloves,EXPORT,\n", encoding="utf-8")
    (tmp_path / "REF_terminals.csv").write_text("code,terminal\nWPT,Westports\n", encoding="utf-8")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "NOV 26 (current)"
    ws.append(["job", "customer", "bl", "container", "eta", "status", "notes", "pic"])
    ws.append(["im260001", "ALPHA TRADING SDN BHD", "ORCH26000001", "CSQU-3054383", "01/11/2026", "HOLD",
               "permit pending - tunggu MITI", "Staff A"])
    ws2 = wb.create_sheet("SEP-OCT 26")
    ws2.append(["Job No", "Company", "Cont #", "ETA PKL", "Status / Remarks", "Staff"])
    ws2.append(["EX260001", "Beta", "ABCU1234560", "15-Nov", "closed - delay - vessel late", "Staff B"])
    wb.save(tmp_path / "Ops_Tracker.xlsx")


def test_legacy_reports(tmp_path):
    write_exports(tmp_path)
    data = LegacyData()
    read_job_list(tmp_path / "LEGACY_JOB_LIST.txt", data)
    read_container_list(tmp_path / "LEGACY_CONTAINER_LIST.csv", data)
    read_charges(tmp_path / "LEGACY_CHARGES.csv", data)
    assert set(data.jobs) == {"IM260001", "EX260001"}
    im = data.jobs["IM260001"]
    assert (im.direction, im.bl, im.carrier_code, im.vessel, im.eta_etd, im.status) == (
        "IMPORT", "ORCH26000001", "ORCH", "ORCHID SUN", date(2026, 11, 1), "HLD")
    assert [c.container for c in data.containers] == [GOOD, "ABCU1234560"]
    assert data.containers[0].discharged == date(2026, 11, 2)
    dem = next(c for c in data.charges if c.code == "DEM")
    assert (dem.days, dem.amount) == (12, Decimal("2100.00"))
    assert next(c for c in data.charges if c.code == "CRD").amount == Decimal("-300.00")
    assert data.issues == []  # TOTAL 1050 + 2100 - 300 + 100 x 4.2 = 3270 matches


def test_total_mismatch_is_reported(tmp_path):
    write_exports(tmp_path)
    p = tmp_path / "LEGACY_CHARGES.csv"
    p.write_text(CHARGES.replace("3.270,00", "3.999,00"), encoding="utf-8")
    data = LegacyData()
    read_job_list(tmp_path / "LEGACY_JOB_LIST.txt", data)
    read_charges(p, data)
    assert any("TOTAL" in i.problem for i in data.issues)


def test_se16_preamble(tmp_path):
    write_exports(tmp_path)
    rows = read_se16(tmp_path / "SE16_CUSREF.txt")
    assert [r["JOBNO"] for r in rows] == ["IM260001", "EX260001"]
    assert rows[0]["_src"] == "SE16_CUSREF.txt:line 4"


def test_tracker_layouts(tmp_path):
    write_exports(tmp_path)
    t = read_tracker(tmp_path / "Ops_Tracker.xlsx")
    by_job = {r.job: r for r in t.rows}
    assert by_job["IM260001"].status == "hold" and by_job["IM260001"].containers == [GOOD]
    assert by_job["EX260001"].status == "closed"
    assert by_job["EX260001"].remarks == "delay - vessel late"
    assert by_job["EX260001"].eta_etd == date(2026, 11, 15)
    assert by_job["IM260001"].src == "Ops_Tracker.xlsx!NOV 26 (current)!R2"


def test_link_and_find(tmp_path):
    write_exports(tmp_path)
    ds = build(tmp_path)
    assert ds.issues == []
    s = ds.shipments["IM260001"]
    assert s.customer_party_id == "C0001"
    assert ds.shipments["EX260001"].customer_party_id == "C0002"  # truncated name still matches
    assert s.customs.status == "SUB" and s.permits[0].status == "PND"
    assert s.hs_permit_needed == "Import permit (hazardous / MITI-OGA)"
    assert len(s.tracker) == 1
    assert ds.reference.storage.free_days == 4
    assert ds.find("where is csqu 305438 3?") == ["IM260001"]
    assert ds.find("bl orch26000001 and job ex260001") == ["EX260001", "IM260001"]
    assert ds.find("nothing here") == []
