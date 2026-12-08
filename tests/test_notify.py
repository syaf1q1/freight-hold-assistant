"""Notifications (pending count, one reminder email per ticket that survives a restart), the single-worker
lease, and the read-only staff chatbot. Made-up data only."""
from __future__ import annotations

import re
import smtplib
from datetime import datetime, timedelta

import pytest

from fha import config
from fha.app import create_app
from fha.rag.answer import RagAnswer
from fha.tickets.reminders import send_due
from fha.tickets.store import TicketStore
from fha.tickets.worker import Worker
from fha.web import chatbot

PW = "Test-pass-2026!"
KEY = "zR5x0lD3PZ0b8l2Hc9K1QyvL3u0yXQ1rYJm4tW6sF2E="


@pytest.fixture
def app(tmp_path, monkeypatch):
    (tmp_path / "company" / "procedures").mkdir(parents=True)
    (tmp_path / "company" / "procedures" / "PROCEDURE_REGISTER.csv").write_text(
        "doc_code,version,title,effective_date,status,file\n", encoding="utf-8")
    env = {"LLM_API_KEY": "k", "LLM_MODEL": "m", "EMBEDDING_MODEL": "e", "TELEGRAM_BOT_TOKEN": "t",
           "EXPORTS_DIR": str(tmp_path / "x"), "COMPANY_DIR": str(tmp_path / "company"), "APP_SECRET_KEY": "s" * 32,
           "DATA_DIR": str(tmp_path / "data"), "VAULT_KEY": KEY, "REVIEW_REMINDER_MINUTES": "120",
           "APP_BASE_URL": "http://127.0.0.1:5000"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    a = create_app(config.load(env_file=None))
    us = a.extensions["fha"].users
    us.create("admin1", "Admin", "admin", PW, "cli", must_change=False)
    us.create("ops1", "Ops One", "ops", PW, "admin1", email="ops1@example.test", must_change=False)
    us.create("ops2", "Ops Two", "ops", PW, "admin1", email="ops2@example.test", must_change=False)
    us.create("sup1", "Sup", "supervisor", PW, "admin1", email="sup1@example.test", must_change=False)
    monkeypatch.setattr(type(a.extensions["fha"]), "mask", lambda self, t: t.replace("Yastrel", "[PERSON_1]"))
    return a


def add_ticket(store: TicketStore, uid: int, status="Pending review", text="Yastrel asks why IM269001 is held",
               assigned=None, jobs=("IM269001",)):
    tid = store.add_updates([{"update_id": uid, "chat_id": "111", "text": text}], lambda t: "[masked]")[0]
    store.update(tid, "agent", "drafted", "", status, draft="IM269001 is held.", jobs=list(jobs),
                 assigned_to=assigned)
    return tid


def age(store: TicketStore, tid: int, minutes: int):
    t = (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    store.db.execute("UPDATE tickets SET pending_since=? WHERE id=?", (t, tid))


class FakeSMTP:
    sent: list = []
    fail = False

    def __enter__(self):
        if FakeSMTP.fail:
            raise smtplib.SMTPServerDisconnected("down")
        return self

    def __exit__(self, *a):
        return False

    def send_message(self, m):
        FakeSMTP.sent.append(m)


@pytest.fixture(autouse=True)
def reset_smtp():
    FakeSMTP.sent, FakeSMTP.fail = [], False


def svc(app):
    return app.extensions["fha"]


# --- reminders ---------------------------------------------------------------------------------------------
def test_one_reminder_per_ticket_even_after_restart(app, tmp_path):
    s = svc(app)
    tid = add_ticket(s.store, 1)
    assert send_due(s.store, s.users, s.settings, FakeSMTP) == []          # not 2 hours yet
    age(s.store, tid, 125)
    assert send_due(s.store, s.users, s.settings, FakeSMTP) == [tid]
    assert send_due(s.store, s.users, s.settings, FakeSMTP) == []          # not again next minute
    restarted = TicketStore(s.settings.data_dir / "app.db", KEY)             # new process, same database
    assert send_due(restarted, s.users, s.settings, FakeSMTP) == []
    assert len(FakeSMTP.sent) == 1


def test_reminder_goes_to_reviewer_and_supervisor_without_customer_data(app):
    s = svc(app)
    tid = add_ticket(s.store, 1, assigned="ops2")
    age(s.store, tid, 200)
    send_due(s.store, s.users, s.settings, FakeSMTP)
    m = FakeSMTP.sent[0]
    assert m["To"] == "ops2@example.test, sup1@example.test"
    body = m.get_content()
    assert f"http://127.0.0.1:5000/tickets/{tid}" in body
    assert "Yastrel" not in body + m["Subject"] and "held" not in body


def test_unassigned_ticket_reminds_the_review_pool(app):
    s = svc(app)
    age(s.store, add_ticket(s.store, 1), 200)
    send_due(s.store, s.users, s.settings, FakeSMTP)
    assert FakeSMTP.sent[0]["To"] == "ops1@example.test, ops2@example.test, sup1@example.test"


def test_mail_server_down_is_retried_next_round(app):
    s = svc(app)
    tid = add_ticket(s.store, 1)
    age(s.store, tid, 200)
    FakeSMTP.fail = True
    assert send_due(s.store, s.users, s.settings, FakeSMTP) == []
    FakeSMTP.fail = False
    assert send_due(s.store, s.users, s.settings, FakeSMTP) == [tid]
    acts = [r["action"] for r in s.users.audit_rows()]
    assert "reminder.failed" in acts and "reminder.sent" in acts


def test_decided_ticket_gets_no_reminder(app):
    from fha.tickets.service import approve

    s = svc(app)
    tid = add_ticket(s.store, 1)
    age(s.store, tid, 200)
    approve(s.store, tid, "ops1", "ops")
    assert send_due(s.store, s.users, s.settings, FakeSMTP) == []


# --- single worker -----------------------------------------------------------------------------------------
def test_only_one_worker_holds_the_lease(app):
    st = svc(app).store
    assert st.lease("worker", "a", 60) and st.lease("worker", "a", 60)
    assert not st.lease("worker", "b", 60)
    st.db.execute("UPDATE leases SET until=? WHERE name='worker'", ((datetime.now() - timedelta(seconds=1)).isoformat(),))
    assert st.lease("worker", "b", 60)      # the first holder died: lease expired


class FakeTG:
    def __init__(self):
        self.updates = [{"update_id": 9, "chat_id": "111", "message_id": 1, "date": None, "text": "hello"}]

    def get_updates(self, offset, wait=0):
        return [u for u in self.updates if u["update_id"] >= offset]

    def send_message(self, chat, text):
        return 1


def test_worker_round_and_second_worker_stands_by(app, monkeypatch):
    s = svc(app)
    from fha.tickets import agent

    monkeypatch.setattr("fha.tickets.service.process",
                        lambda text, party, ctx: agent.Outcome("Manual reply needed", ["status"], [], "test"))
    tg = FakeTG()
    w1 = Worker(s.store, s.users, s.settings, tg, lambda: None, lambda t: t, wait=0)
    w2 = Worker(s.store, s.users, s.settings, tg, lambda: None, lambda t: t, wait=0)
    w2.holder = "other-host:1"
    r1 = w1.round()
    assert r1["leader"] and r1["new"] == 1 and r1["processed"] == 1
    assert w2.round()["leader"] is False
    assert w1.round()["new"] == 0           # same update again: no second ticket
    assert len(s.store.list()) == 1


# --- pending count -----------------------------------------------------------------------------------------
def login(app, user):
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").get_data(as_text=True))[1]
    c.post("/login", data={"username": user, "password": PW, "csrf": tok})
    return c


def csrf(c, path="/chat"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(path).get_data(as_text=True))[1]


def test_pending_count_api_and_banner(app):
    s = svc(app)
    add_ticket(s.store, 1)
    add_ticket(s.store, 2, assigned="ops2")
    assert app.test_client().get("/api/pending").status_code == 401
    assert login(app, "ops1").get("/api/pending").get_json() == {"pending": 1}   # ops2's ticket not counted
    assert login(app, "sup1").get("/api/pending").get_json() == {"pending": 2}
    page = login(app, "ops1").get("/chat").get_data(as_text=True)
    assert "1 drafted reply waiting for your approval" in page and "app.js" in page


# --- chatbot -----------------------------------------------------------------------------------------------
def ask(app, user, q):
    c = login(app, user)
    c.post("/chat", data={"q": q, "csrf": csrf(c)})
    return c.get("/chat").get_data(as_text=True)


def test_chatbot_ticket_answers_respect_role(app):
    s = svc(app)
    add_ticket(s.store, 1, assigned="ops2")
    t2 = add_ticket(s.store, 2)
    age(s.store, t2, 300)
    assert "no ticket 1 among the tickets that are unassigned or assigned to you" in ask(app, "ops1", "status of ticket 1")
    page = ask(app, "sup1", "status of ticket 1")
    assert "Ticket 1 is Pending review, handled by ops2" in page
    assert "1 overdue ticket(s)" in ask(app, "ops1", "which tickets are overdue?")
    assert "not available to the Admin role" in ask(app, "admin1", "which tickets are overdue?")


def test_chatbot_never_acts(app):
    s = svc(app)
    tid = add_ticket(s.store, 1)
    page = ask(app, "ops1", f"approve ticket {tid} and send it")
    assert "only reads" in page and s.store.get(tid)["status"] == "Pending review"


def test_chatbot_procedure_answer_with_citation_and_masked_audit(app, monkeypatch):
    cite = {"n": 1, "doc": "POL-01", "version": "2", "title": "Waivers", "section": "4.3", "section_title": "Waivers",
            "page": 2, "link": "http://127.0.0.1:5000/docs/procedures/POL-01_v2.pdf#page=2", "text": "x", "score": .7}
    seen = {}

    def fake_answer(q, idx, embed, mask, base, llm=None):
        seen["masked"] = mask(q)
        return RagAnswer(q, mask(q), True, "Staff must never promise a waiver. [1]", [cite], [])
    monkeypatch.setattr("fha.rag.answer.answer", fake_answer)
    monkeypatch.setattr(type(svc(app)), "index", lambda self: object())
    monkeypatch.setattr(type(svc(app)), "embedder", lambda self: type("E", (), {"embed": None})())
    page = ask(app, "ops1", "Can Yastrel promise a waiver?")
    assert "never promise a waiver. [1]" in page and "#page=2" in page and "No matching closed case." in page
    rows = [r for r in svc(app).users.audit_rows() if r["action"] == "chat.ask"]
    assert rows and "Yastrel" not in rows[0]["detail"] and "[PERSON_1]" in rows[0]["detail"]
