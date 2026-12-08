"""AI harness and load controls: prompt versions, structured-output checks, retries with back-off, cache,
circuit breaker, token budget, parallel-call limit, text-free run log, checked draft wording, keyword fallback
when embeddings are down, message bursts and rate limits. Made-up data only."""
from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
import requests
from cryptography.fernet import Fernet

from fha.llm import LLMClient
from fha.prompts import ALL, DRAFT, Prompt
from fha.rag.answer import answer
from fha.rag.chunks import Chunk
from fha.rag.index import Index
from fha.ratelimit import RateLimit
from fha.tickets.agent import Context, Outcome, check_polish, polish
from fha.tickets.service import CHAT_BURST, process_new
from fha.tickets.store import TicketStore

OK = lambda r: "" if r.get("answer") else "bad shape"  # noqa: E731


class Fake(LLMClient):
    def __init__(self, replies, tmp_path=None, **kw):
        super().__init__("k", "gpt-x", data_dir=tmp_path, backoff=0, **kw)
        self.replies, self.calls, self.inflight, self.peak = list(replies), 0, 0, 0
        self.lk = threading.Lock()

    def chat_json(self, system, user):
        with self.lk:
            self.calls += 1
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
            r = self.replies.pop(0) if self.replies else {"answer": "x"}
        time.sleep(0.02)
        with self.lk:
            self.inflight -= 1
        if isinstance(r, Exception):
            raise r
        return r, 100, 50


def test_prompts_are_versioned_and_hashed():
    assert set(ALL) == {"explain_v1", "rag_v1", "draft_v1"}
    assert Prompt("x", 1, "a").hash != Prompt("x", 1, "b").hash


def test_cache_and_text_free_run_log(tmp_path):
    c = Fake([{"answer": "secret answer text"}], tmp_path)
    first = c.run(ALL["rag_v1"], '{"question": "secret question text"}', OK, "rag", "q1", "trace-1")
    again = c.run(ALL["rag_v1"], '{"question": "secret question text"}', OK, "rag", "q1", "trace-2")
    assert first.reason == "" and again.reason == "cache" and c.calls == 1
    log = (tmp_path / "logs" / "llm_runs.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(x) for x in log.splitlines()]
    assert rows[0]["prompt"] == "rag_v1" and rows[0]["prompt_hash"] == ALL["rag_v1"].hash
    assert rows[0]["trace"] == "trace-1" and rows[0]["tokens_in"] == 100 and rows[1]["outcome"] == "cache"
    assert "secret" not in log


def test_tokens_counted_over_retries_and_bad_output_retried(tmp_path):
    c = Fake([{"answer": ""}, {"answer": "good"}], tmp_path)
    r = c.run(ALL["rag_v1"], "{}", OK, "rag")
    assert r.reply == {"answer": "good"} and r.attempts == 2 and r.tokens_in == 200


def test_transient_errors_retried_then_fallback():
    c = Fake([requests.Timeout(), requests.ConnectionError()], retries=1)
    r = c.run(ALL["rag_v1"], "{}", OK, "rag")
    assert r.reply is None and r.reason == "call failed: ConnectionError" and c.calls == 2


def test_http_429_is_transient(monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: SimpleNamespace(status_code=429))
    c = LLMClient("k", "m", backoff=0, retries=0)
    assert c.run(ALL["rag_v1"], "{}", OK, "rag").reason == "call failed: ConnectionError"


def test_circuit_breaker_skips_calls_while_model_is_down():
    c = Fake([requests.Timeout()] * 3, retries=2)
    assert c.run(ALL["rag_v1"], "{}", OK, "rag").reply is None
    n = c.calls
    r = c.run(ALL["rag_v1"], '{"x":1}', OK, "rag")
    assert r.reason == "model marked down (circuit open)" and c.calls == n


def test_daily_token_budget(tmp_path):
    c = Fake([{"answer": "a"}, {"answer": "b"}], tmp_path, daily_tokens=100)
    assert c.run(ALL["rag_v1"], '{"q":1}', OK, "rag").reply
    assert c.run(ALL["rag_v1"], '{"q":2}', OK, "rag").reason == "daily token budget used"
    # a restart still knows today's spend from the run log
    assert Fake([], tmp_path, daily_tokens=100).over_budget()


def test_parallel_calls_are_queued():
    c = Fake([], max_parallel=2)
    ts = [threading.Thread(target=c.run, args=(ALL["rag_v1"], json.dumps({"i": i}), OK, "rag")) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert c.calls == 8 and c.peak <= 2


DRAFT_EN = ("Thank you for your message.\n\nIM269001 (ABCU1234560) is currently held. The reason is: Import permit "
            "pending, since 15 Nov 2026. Charges: 3 day(s) over the free time, RM 450.00. Of these, 3 day(s), "
            "RM 450.00, are due to this hold; we are taking these up with the carrier or terminal and will update "
            "you; we cannot confirm any waiver at this stage.")


@pytest.mark.parametrize("reply,reason", [
    ("IM269001 (ABCU1234560) ditahan sejak 15 Nov 2026 kerana permit import. Caj: 3 hari, RM 450.00; 3 hari, "
     "RM 450.00 disebabkan penahanan ini. Kami tidak dapat mengesahkan sebarang pengecualian buat masa ini.", ""),
    ("IM269001 (ABCU1234560) is held since 15 Nov 2026. Charges 4 days, RM 450.00, 3 days RM 450.00.",
     "numbers changed"),
    ("Your shipment is held since 15 Nov 2026. 3 days, RM 450.00 and 3 days, RM 450.00. ABCU1234560",
     "dropped"),
    ("IM269001 (ABCU1234560) held since 15 Nov 2026; 3 days RM 450.00, 3 days RM 450.00. We will waive it.",
     "promise"),
    ("IM269001 (ABCU1234560) held since 15 Nov 2026 for [PERSON_1]; 3 days RM 450.00, 3 days RM 450.00.",
     "masked"),
])
def test_draft_wording_checks(reply, reason):
    got = check_polish({"reply": reply}, DRAFT_EN)
    assert (got == "") if not reason else (reason in got)


def test_polish_falls_back_to_template_and_tells_the_reviewer():
    o = Outcome("Pending review", ["dnd"], ["IM269001"], "x", DRAFT_EN, [], [], True, "ms")
    ctx = SimpleNamespace(llm=Fake([{"reply": "We will refund you RM 999."}] * 2), leaks=None)
    out = polish(o, ctx)
    assert out.draft == DRAFT_EN and "Model wording not used" in out.notes[-1]
    good = {"reply": DRAFT_EN.replace("Thank you for your message.", "Terima kasih atas mesej anda.")}
    o2 = Outcome("Pending review", ["dnd"], ["IM269001"], "x", DRAFT_EN, [], ["Customer wrote in Malay; x"], True, "ms")
    out2 = polish(o2, SimpleNamespace(llm=Fake([good]), leaks=None))
    assert out2.draft.startswith("Terima kasih") and any("Template draft for comparison" in n for n in out2.notes)
    assert not any(n.startswith("Customer wrote in Malay") for n in out2.notes)


def test_keyword_fallback_when_embeddings_are_down():
    chunks = [Chunk("a", "procedure", "POL-01", "2", "Waivers", "4.3", "Waivers", 2,
                    "Waivers - 4.3 Staff must never promise a waiver to a customer waiver waiver.", "POL-01.pdf"),
              Chunk("b", "procedure", "SOP-IMP-08", "3", "Delay", "3.3", "Actions", 2,
                    "Actions - 3.3 A vessel delay creates no D&D.", "SOP.pdf")]
    chunks += [Chunk(f"f{i}", "procedure", f"SOP-X-{i:02d}", "1", "Filler", "1.1", "Scope", 1,
                     f"Scope - 1.1 Filler procedure {i} about containers, documents and customs forms.", "f.pdf")
               for i in range(60)]
    idx = Index(chunks, np.eye(len(chunks), dtype=np.float32))

    def down(texts):
        raise requests.ConnectionError("embedding service down")
    a = answer("Can staff promise a customer a waiver? waiver", idx, down, lambda t: t, "http://app")
    assert a.found and a.citations[0]["doc"] == "POL-01" and a.degraded.startswith("keyword search only")
    b = answer("What time does the canteen close?", idx, down, lambda t: t, "http://app")
    assert not b.found


def test_message_burst_goes_to_a_person_and_nothing_is_lost(tmp_path):
    store = TicketStore(tmp_path / "app.db", Fernet.generate_key().decode())
    store.add_updates([{"update_id": i, "chat_id": "111", "text": f"msg {i}"} for i in range(CHAT_BURST + 2)],
                      lambda t: t)
    seen = []
    ctx = SimpleNamespace()
    import fha.tickets.service as svc

    orig = svc.process
    svc.process = lambda text, party, c: (seen.append(text), Outcome("Pending review", [], [], "ok", "hi"))[1]
    try:
        done = process_new(store, ctx)
    finally:
        svc.process = orig
    assert len(done) == CHAT_BURST + 2 and len(seen) == CHAT_BURST
    assert [t["status"] for t in done][-2:] == ["Manual reply needed"] * 2


def test_rate_limit_window():
    rl = RateLimit(2, 60)
    assert rl.allow("u") and rl.allow("u") and not rl.allow("u") and rl.allow("other")
    rl2 = RateLimit(2, 60)
    rl2.add("ip")
    assert not rl2.blocked("ip")
    rl2.add("ip")
    assert rl2.blocked("ip")


def test_stores_use_one_connection_per_thread(tmp_path):
    """Load-test regression: a shared connection let threads see each other's transactions and signed staff out."""
    import threading
    from cryptography.fernet import Fernet
    from fha.tickets.store import TicketStore
    from fha.web.auth import Users

    users = Users(tmp_path / "app.db")
    store = TicketStore(tmp_path / "app.db", Fernet.generate_key().decode())
    ids = [users.create(f"user{i}", f"User {i}", "ops", "Load-Test-Pass-1", "test")["id"] for i in range(5)]
    bad, cons = [], set()

    def work():
        cons.add(id(users.db))
        for _ in range(200):
            for uid in ids:
                if (users.get(uid) or {}).get("id") != uid:
                    bad.append(uid)
            store.offset()

    threads = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not bad and len(cons) == 8
