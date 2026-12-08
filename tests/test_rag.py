"""RAG: chunking, superseded versions, keyword index, answers with citations, no-match, case warnings,
cited-sentence check, Malay glossary, redacted PDFs and the document routes. All data here is made up."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pymupdf
import pytest

from fha import config
from fha.app import create_app
from fha.rag.answer import answer, check_cited, render
from fha.rag.chunks import Chunk, case_chunks, read_procedures
from fha.rag.glossary import expand
from fha.rag.index import BM25, Index, tokens
from fha.rag.redact_pdf import redact_case


def make_pdf(path: Path, pages: list[list[str]]) -> Path:
    pdf = pymupdf.open()
    for lines in pages:
        page = pdf.new_page()
        y = 72
        for ln in lines:
            page.insert_text((72, y), ln, fontsize=10)
            y += 14
    pdf.save(path)
    pdf.close()
    return path


PERMIT = [["Import permits", "1. Purpose and scope", "1.1 This procedure applies to import permits.",
           "5. Charges and responsibility"],
          ["5.1 Delay and D&D while waiting for a permit are for the consignee's account.",
           "7. Escalation", "7.1 Escalate to the supervisor on day 3 of waiting."]]


@pytest.fixture
def proc_dir(tmp_path):
    d = tmp_path / "procedures"
    d.mkdir()
    make_pdf(d / "SOP-X_v3.pdf", PERMIT)
    make_pdf(d / "SOP-X_v2.pdf", [["Import permits", "5. Charges", "5.1 The company pays D&D for late permits."]])
    (d / "PROCEDURE_REGISTER.csv").write_text(
        "doc_code,version,title,effective_date,status,file\n"
        "SOP-X,3,Import permits,01/03/2026,Current,SOP-X_v3.pdf\n"
        "SOP-X,2,Import permits,01/01/2025,Superseded,SOP-X_v2.pdf\n", encoding="utf-8")
    return d


def test_procedure_chunks_keep_section_and_page(proc_dir):
    chunks, superseded = read_procedures(proc_dir)
    by_sec = {c.section: c for c in chunks}
    assert by_sec["5.1"].page == 2 and by_sec["5.1"].text.startswith("Charges and responsibility - 5.1")
    assert by_sec["7.1"].section_title == "Escalation"
    assert by_sec["5.1"].cite() == "SOP-X v3, section 5.1 (Charges and responsibility), page 2"


def test_superseded_version_is_not_indexed(proc_dir):
    chunks, superseded = read_procedures(proc_dir)
    assert {c.version for c in chunks} == {"3"}
    assert not any("company pays" in c.text for c in chunks)
    assert [r["version"] for r in superseded] == ["2"]


CASE = ["Closed case CC-2099-001", "Handler: Zarith Binti Omar",
        "1. Customer question", "Why is my permit container still held?",
        "2. What happened", "The permit was pending for 6 days.",
        "3. Cause found", "Import permit not approved.",
        "4. Action taken", "Promised the customer a waiver.",
        "Supervisor note: do not repeat - staff may not promise waivers.",
        "5. Outcome", "TBC - handler left",
        "6. Reply sent and lesson", "Sent reply."]


def fake_mask(text: str) -> str:
    return text.replace("Zarith Binti Omar", "[PERSON_1]")


def test_case_chunks_are_masked_and_flagged(tmp_path):
    p = make_pdf(tmp_path / "CC-2099-001.pdf", [CASE])
    chunks = case_chunks(p, fake_mask, {"closed_date": "2026-01-02", "direction": "IMPORT"})
    assert len(chunks) == 6
    assert not any("Zarith" in c.text or "Zarith" in c.meta["header"] for c in chunks)
    meta = chunks[0].meta
    assert meta["bad_practice"] and "do not repeat" in meta["supervisor_note"]
    assert meta["incomplete"] == ["5"]


def test_bm25_ranks_shared_words_and_drops_stopwords():
    assert tokens("What is the D&D for a 40ft box?") == ["d&d", "40ft", "box"]
    s = BM25(["permit delay charges consignee", "vessel delay arrival", "canteen menu"]).scores("permit charges")
    assert s.argmax() == 0 and s[2] == 0


# A tiny bag-of-words "embedding" so the answer tests run offline.
VOCAB = ["permit", "d&d", "consignee", "waiting", "supervisor", "escalate", "waiver", "promise", "held",
         "pending", "approved", "pay", "pays", "charges"]


def bow(texts):
    v = np.array([[float(w in tokens(t)) for w in VOCAB] for t in texts], dtype=np.float32)
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)


@pytest.fixture
def index(proc_dir, tmp_path):
    chunks, _ = read_procedures(proc_dir)
    chunks += case_chunks(make_pdf(tmp_path / "CC-2099-001.pdf", [CASE]), fake_mask,
                          {"closed_date": "2026-01-02", "direction": "IMPORT"})
    return Index(chunks, bow([c.text for c in chunks]))


def test_answer_cites_document_section_page_and_link(index):
    a = answer("Who pays D&D while the permit is pending?", index, bow, fake_mask, "http://app")
    assert a.found and a.citations[0]["doc"] == "SOP-X" and a.citations[0]["section"] == "5.1"
    assert a.citations[0]["link"] == "http://app/docs/procedures/SOP-X_v3.pdf#page=2"
    assert re.search(r"consignee's account\. \[1\]", a.answer)


def test_no_matching_procedure_or_case(index):
    a = answer("What time does the canteen close?", index, bow, fake_mask, "http://app")
    assert not a.found and a.citations == [] and a.cases == []
    text = render(a)
    assert "No matching procedure" in text and "No matching closed case." in text


def test_similar_case_is_history_with_warnings(index):
    a = answer("Permit pending, container held. Who pays D&D?", index, bow, fake_mask, "http://app")
    assert [h.case for h in a.cases] == ["CC-2099-001"]
    h = a.cases[0]
    assert any(w.startswith("Bad practice, do not repeat") for w in h.warnings)
    assert any("Outcome" in w for w in h.warnings if w.startswith("Incomplete"))
    text = render(a)
    assert "history only, not rules and not evidence" in text and "WARNING: Bad practice" in text
    assert "Zarith" not in text


def test_check_cited():
    assert check_cited("Consignee pays. [1] Escalate on day 3. [2]", 2) == ""
    assert check_cited("Consignee pays. [1] Escalate on day 3.", 2) == "sentence without citation"
    assert check_cited("Consignee pays. [3]", 2) == "citation number not given"
    assert check_cited("NO_ANSWER", 2) == ""  # a final reply, shown as "no answer"


def test_malay_glossary_appends_english_terms():
    q = expand("Siapa tanggung caj kalau kapal lambat?")
    assert q.startswith("Siapa tanggung caj kalau kapal lambat?")
    for w in ("absorbs", "charges", "vessel", "delay"):
        assert w in q
    assert expand("Who pays?") == "Who pays?"


@dataclass
class Span:
    value: str
    kind: str


class FakeGateway:
    def __init__(self, leak: bool = False):
        self.leak = leak

    def find(self, text, use_local_model=False):
        return ([Span("Zarith Binti Omar", "PERSON")] if "Zarith Binti Omar" in text else []), None

    def leaks(self, text):
        return [Span("x", "PERSON")] if self.leak or "Zarith" in text else []


def test_redacted_case_removes_text(tmp_path):
    src = make_pdf(tmp_path / "CC-2099-001.pdf", [CASE])
    dst = tmp_path / "out" / "CC-2099-001.pdf"
    assert redact_case(src, dst, FakeGateway()) >= 1
    with pymupdf.open(dst) as pdf:
        text = "".join(p.get_text() for p in pdf)
    assert "Zarith" not in text and "Import permit not approved." in text


def test_redacted_copy_not_written_if_it_still_leaks(tmp_path):
    src = make_pdf(tmp_path / "CC-2099-001.pdf", [CASE])
    dst = tmp_path / "out" / "CC-2099-001.pdf"
    with pytest.raises(ValueError, match="still shows"):
        redact_case(src, dst, FakeGateway(leak=True))
    assert not dst.exists()


def test_document_routes(proc_dir, tmp_path, monkeypatch):
    for k, v in {"LLM_API_KEY": "k", "LLM_MODEL": "m", "EMBEDDING_MODEL": "e", "TELEGRAM_BOT_TOKEN": "t",
                 "EXPORTS_DIR": "x", "COMPANY_DIR": str(tmp_path), "APP_SECRET_KEY": "s",
                 "DATA_DIR": str(tmp_path / "data"),
                 "VAULT_KEY": "zR5x0lD3PZ0b8l2Hc9K1QyvL3u0yXQ1rYJm4tW6sF2E="}.items():
        monkeypatch.setenv(k, v)
    (tmp_path / "data" / "redacted_cases").mkdir(parents=True)
    make_pdf(tmp_path / "data" / "redacted_cases" / "CC-2099-001.pdf", [["Closed case"]])
    app = create_app(config.load(env_file=None))
    app.extensions["fha"].users.create("ops1", "Ops", "ops", "Test-pass-2026!", "cli", must_change=False)
    client = app.test_client()
    assert client.get("/docs/procedures/SOP-X_v3.pdf").status_code == 302          # sign in first
    page = client.get("/login").get_data(as_text=True)
    tok = re.search(r'name="csrf" value="([^"]+)"', page)[1]
    client.post("/login", data={"username": "ops1", "password": "Test-pass-2026!", "csrf": tok})
    r = client.get("/docs/procedures/SOP-X_v3.pdf")
    assert r.status_code == 200 and r.mimetype == "application/pdf"
    r.close()
    assert client.get("/docs/procedures/SOP-X_v2.pdf").status_code == 404           # superseded
    assert client.get("/docs/procedures/PROCEDURE_REGISTER.csv").status_code == 404
    r = client.get("/docs/cases/CC-2099-001.pdf")
    assert r.status_code == 200
    r.close()
    assert client.get("/docs/cases/CASE_INDEX.csv").status_code == 404
    assert client.get("/docs/cases/..%2F..%2F.env").status_code == 404
