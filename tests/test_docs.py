"""Document tests on generated PDFs (made-up content). Scans are generated as images, so OCR runs."""

from decimal import Decimal

import cv2
import numpy as np
import pymupdf
import pytest

from fha.docs.classify import is_id_card, page_type
from fha.docs.documents import Document, segment
from fha.docs.extract import extract, to_decimal
from fha.docs.mismatch import check_job, norm_name
from fha.docs.reader import UnsafeFile, read_pdf
from fha.docs.redact import redact
from fha.privacy.detect import Dictionary
from fha.privacy.gateway import PrivacyGateway
from fha.privacy.vault import Vault, new_key

BL_TEXT = """BILL OF LADING
Orchid Container Line - Non-negotiable copy
B/L NO.
ORCH26000001
SHIPPER
Ningbo Example Co., Ltd
CONSIGNEE
Alpha Trading Sdn. Bhd.
NOTIFY PARTY
Alpha Trading Sdn Bhd
PORT OF LOADING
Ningbo
CONTAINER / SEAL
CSQU3054383 / S123456 / 40'GP
PACKAGES
120 CARTONS
GROSS WEIGHT
23,175.1 KGS
"""

PL_TEXT = """PACKING LIST
Ningbo Example Co., Ltd
INVOICE REF.
SI-26-0001
B/L
ORCH26000001
CONSIGNEE
ALPHA TRADING SDN BHD
CONTAINER(S)
CSQU3054383
TOTAL: 120 cartons   Net 21,137.9 kg   Gross 23175.10 kg   25.96 CBM
"""

INV_TEXT = """COMMERCIAL INVOICE
Ningbo Example Co., Ltd
INVOICE NO.
SI-26-0001
SELLER
Ningbo Example Co., Ltd
BUYER
Beta Other Sdn Bhd
Description
Qty
Unit USD
Amount USD
Widget A
1,000
1.250
1,250.00
Widget B
500
2.000
1,000.00
TOTAL (CIF): USD 2,250.00
"""


def text_pdf(path, *pages):
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((50, 60), text, fontsize=10)
    doc.save(path)
    return path


def image_pdf(path, lines, rotate_k=0, ink_blob=False):
    img = np.full((1400, 1000, 3), 255, np.uint8)
    for i, line in enumerate(lines):
        cv2.putText(img, line, (60, 100 + i * 60), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 2)
    if ink_blob:  # a "signature": scribble no OCR can read
        pts = np.array([[600, 1200], [650, 1150], [700, 1230], [760, 1160], [820, 1220]], np.int32)
        cv2.polylines(img, [pts], False, (0, 0, 0), 6)
    img = np.rot90(img, rotate_k).copy()
    ok, png = cv2.imencode(".png", img)
    doc = pymupdf.open()
    page = doc.new_page(width=img.shape[1] * 0.72, height=img.shape[0] * 0.72)
    page.insert_image(page.rect, stream=png.tobytes())
    doc.save(path)
    return path


def test_text_pdf_and_fields(tmp_path):
    pages = read_pdf(text_pdf(tmp_path / "bl.pdf", BL_TEXT))
    assert pages[0].method == "text" and page_type(pages[0].text) == "BL"
    f = extract("BL", pages[0].text)
    assert f.bls == ["ORCH26000001"] and f.containers == ["CSQU3054383"]
    assert f.packages == 120 and f.gross_kg == Decimal("23175.1")
    assert f.parties["consignee"].startswith("Alpha Trading")
    inv = extract("INVOICE", INV_TEXT)
    assert inv.quantity == 1500 and inv.invoice_no == "SI-26-0001" and inv.parties["buyer"] == "Beta Other Sdn Bhd"


@pytest.mark.parametrize("text,value", [("23,175.1", "23175.1"), ("23175.10", "23175.10"), ("1.250,50", "1250.50"), ("120", "120")])
def test_numbers(text, value):
    assert to_decimal(text) == Decimal(value)


def test_noisy_titles_and_k1_k2():
    assert page_type("BILLOFLADING\nxx") == "BL"
    assert page_type("PACKINGLIST\n12062026") == "PACKING_LIST"
    assert page_type("CUSTOMS DECLARATION FORM K2\nK2/26/PKL/123") == "K2"
    assert page_type("CUSTOMS DECLARATION FORM K1\nK1/26/PKL/123") == "K1"
    assert page_type("CUSTOMS DECLARAT1ON FORM K? \nK2/26/PKL/123") == "K2"  # OCR-damaged: decided by the number


def test_id_card_detection():
    assert is_id_card("MyKad\nKAD PENGENALAN MALAYSIA\n900101-14-1234\nTEST NAME")
    assert is_id_card("IDENTITY CARD\n900101141234")
    assert not is_id_card(BL_TEXT)
    assert not is_id_card("CUSTOMS DECLARATION FORM K1\nID: 900101-14-1234\nDECLARANT")


def test_unsafe_files(tmp_path):
    fake = tmp_path / "x.pdf"
    fake.write_bytes(b"MZ not a pdf")
    with pytest.raises(UnsafeFile):
        read_pdf(fake)
    exe = tmp_path / "x.exe"
    exe.write_bytes(b"%PDF-")
    with pytest.raises(UnsafeFile):
        read_pdf(exe)


def test_bundle_is_split(tmp_path):
    pages = read_pdf(text_pdf(tmp_path / "b.pdf", BL_TEXT, "continued page without a title", PL_TEXT))
    groups = segment(pages)
    assert [[p.page for p in g] for g in groups] == [[1, 2], [3]]


def _doc(doc_type, text, job="IM260001", method="text", conf=1.0):
    return Document(f"{doc_type}#1", "f.pdf", [1], doc_type, method, conf, text, extract(doc_type, text), job=job)


def test_mismatch_real_vs_cosmetic():
    bl, pl = _doc("BL", BL_TEXT), _doc("PACKING_LIST", PL_TEXT)
    inv = _doc("INVOICE", INV_TEXT)
    found = check_job("IM260001", "IMPORT", [bl, pl, inv], {"CSQU3054383"})
    # BL vs PL: "Sdn. Bhd." vs "SDN BHD" and 23,175.1 vs 23175.10 are cosmetic -> nothing
    # invoice buyer is a different company -> real mismatch
    assert [(f.field, f.severity) for f in found] == [("consignee", "mismatch")]
    assert "Beta" not in found[0].detail and "Alpha" not in found[0].detail  # no names in findings
    heavy = _doc("PACKING_LIST", PL_TEXT.replace("23175.10", "26000.00"))
    assert [f.field for f in check_job("IM260001", "IMPORT", [bl, heavy], {"CSQU3054383"})] == ["gross_weight"]


def test_weak_ocr_difference_is_check_original():
    bl = _doc("BL", BL_TEXT)
    pl = _doc("PACKING_LIST", PL_TEXT.replace("23175.10", "28175.10"), method="ocr", conf=0.7)
    found = check_job("IM260001", "IMPORT", [bl, pl], {"CSQU3054383"})
    assert [(f.field, f.severity) for f in found] == [("gross_weight", "check_original")]


def test_norm_name():
    assert norm_name("Alpha Trading Sdn. Bhd.") == norm_name("ALPHA TRADING SDN BHD")


@pytest.mark.slow
def test_scan_ocr_rotated_and_redacted(tmp_path):
    lines = ["PACKING LIST", "B/L ORCH26000001", "CONTAINER CSQU3054383", "TOTAL 120 CARTONS",
             "Contact: Encik Rahman 012-345 6789"]
    path = image_pdf(tmp_path / "scan.pdf", lines, rotate_k=1, ink_blob=False)
    page = read_pdf(path, tmp_path / "cache")[0]
    assert page.method == "ocr" and page.rotation in (90, 270)
    assert page_type(page.text) == "PACKING_LIST" and page.text.startswith("PACKING")
    assert extract("PACKING_LIST", page.text).bls == ["ORCH26000001"]  # "0RCH" OCR damage repaired
    # redaction on the upright image: the contact line is blacked out, the B/L line is not
    upright = image_pdf(tmp_path / "up.pdf", lines, ink_blob=True)
    from fha.docs.reader import render, ocr_image
    img = render(pymupdf.open(upright)[0])
    boxes = ocr_image(img)
    v = Vault(tmp_path / "v.db", new_key())
    out, counts = redact(img, boxes, PrivacyGateway(v, Dictionary()))
    assert counts["text_lines"] >= 1 and counts["unreadable_ink"] >= 1
    bl_box = next(b for b in boxes if "26000001" in b.text)
    assert out[int(bl_box.y0):int(bl_box.y1), int(bl_box.x0):int(bl_box.x1)].mean() > 100  # business line kept
    contact = next(b for b in boxes if "012" in b.text or "Rahman" in b.text)
    patch = out[int(contact.y0):int(contact.y1), int(contact.x0):int(contact.x1)]
    assert patch.mean() < 10  # blacked out
    v.close()


@pytest.mark.slow
def test_scanned_id_card_is_dropped(tmp_path):
    path = image_pdf(tmp_path / "ic.pdf", ["MyKad", "KAD PENGENALAN MALAYSIA", "900101-14-1234", "TEST PERSON BIN TEST"])
    page = read_pdf(path, tmp_path / "cache")[0]
    assert page.id_card and page.text == "[ID CARD COPY REMOVED]" and page.boxes == []
    cached = list((tmp_path / "cache").glob("*.json"))[0].read_text()
    assert "900101" not in cached and "TEST PERSON" not in cached


def test_bl_weight_when_ocr_garbles_the_header():
    from fha.docs.extract import extract

    assert str(extract("BL", "GROSS WEIGRT PREIGRT TERNS PACKAGRS\nPREPAID  44CARTONS  1,555.8 KGS\n").gross_kg) == "1555.8"
    # "1,739.3" read as "L739.3": unreadable, not a different weight
    assert extract("BL", "OSS WEIGHT\nFREIGHTTERMS  PACKAGES\nCOLLECT  40CARTONS  L739.3KGS\n").gross_kg is None
