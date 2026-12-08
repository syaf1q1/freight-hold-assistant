"""Sign-in, roles checked on the server, CSRF, lockout, audit log, admin screens and procedure upload.
All accounts and data are made up for the test."""
from __future__ import annotations

import re
import sqlite3

import pymupdf
import pytest

from fha import config
from fha.app import create_app
from fha.tickets.store import TicketStore
from fha.web.auth import AuthError, Users, check_password

PW = "Test-pass-2026!"


def pdf_bytes(text="1. Scope\n1.1 Test item.") -> bytes:
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), text)
    b = d.tobytes()
    d.close()
    return b


@pytest.fixture
def app(tmp_path, monkeypatch):
    company = tmp_path / "company"
    (company / "procedures").mkdir(parents=True)
    (company / "procedures" / "POL-01_v2.pdf").write_bytes(pdf_bytes())
    (company / "procedures" / "PROCEDURE_REGISTER.csv").write_text(
        "doc_code,version,title,effective_date,status,file\nPOL-01,2,Waivers,01/03/2026,Current,POL-01_v2.pdf\n",
        encoding="utf-8")
    env = {"LLM_API_KEY": "k", "LLM_MODEL": "m", "EMBEDDING_MODEL": "e", "TELEGRAM_BOT_TOKEN": "t",
           "EXPORTS_DIR": str(tmp_path / "exports"), "COMPANY_DIR": str(company), "APP_SECRET_KEY": "s" * 32,
           "DATA_DIR": str(tmp_path / "data"), "VAULT_KEY": "zR5x0lD3PZ0b8l2Hc9K1QyvL3u0yXQ1rYJm4tW6sF2E=",
           "REVIEW_REMINDER_MINUTES": "120"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    a = create_app(config.load(env_file=None))
    a.config["TESTING"] = True
    users: Users = a.extensions["fha"].users
    users.create("admin1", "Admin One", "admin", PW, "cli", must_change=False)
    users.create("ops1", "Ops One", "ops", PW, "admin1", must_change=False)
    users.create("ops2", "Ops Two", "ops", PW, "admin1", must_change=False)
    users.create("sup1", "Sup One", "supervisor", PW, "admin1", must_change=False)
    store: TicketStore = a.extensions["fha"].store
    store.add_updates([{"update_id": 1, "chat_id": "111", "text": "Why is IM269001 held?"}], lambda t: t)
    store.update(1, "agent", "drafted", "", "Pending review", draft="IM269001 is held.", party_id="P1",
                 has_details=1, jobs=["IM269001"])
    return a


def client_for(app, user=None, pw=PW):
    c = app.test_client()
    if user:
        r = c.post("/login", data={"username": user, "password": pw, "csrf": csrf(c, "/login")})
        assert r.status_code == 302, r.data
    return c


def csrf(c, path="/tickets") -> str:
    html = c.get(path).get_data(as_text=True)
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    return m[1] if m else ""


def test_password_rules():
    for bad in ("short1!", "alllowercaseletters", "ops1-Password-2026"):
        with pytest.raises(AuthError):
            check_password(bad, "ops1")
    check_password(PW, "ops1")


def test_pages_need_sign_in(app):
    c = app.test_client()
    for path in ("/tickets", "/tickets/1", "/admin/users", "/audit", "/docs/procedures/POL-01_v2.pdf"):
        r = c.get(path)
        assert r.status_code == 302 and "/login" in r.headers["Location"], path


@pytest.mark.parametrize("user,path,code", [
    ("ops1", "/admin/users", 403), ("ops1", "/admin/chats", 403), ("ops1", "/audit", 403),
    ("sup1", "/admin/users", 403), ("admin1", "/tickets", 403), ("admin1", "/tickets/1", 403),
    ("ops1", "/tickets", 200), ("sup1", "/audit", 200), ("admin1", "/admin/procedures", 200)])
def test_roles_are_checked_on_the_server(app, user, path, code):
    assert client_for(app, user).get(path).status_code == code


def test_admin_cannot_approve_even_by_posting_directly(app):
    c = client_for(app, "admin1")
    r = c.post("/tickets/1/approve", data={"text": "hi", "csrf": csrf(c, "/admin/users")})
    assert r.status_code == 403
    assert app.extensions["fha"].store.get(1)["status"] == "Pending review"


def test_post_without_csrf_is_refused(app):
    c = client_for(app, "ops1")
    assert c.post("/tickets/1/approve", data={"text": "hi"}).status_code == 400


def test_approve_with_edit_is_recorded_and_audited(app):
    c = client_for(app, "ops1")
    r = c.post("/tickets/1/approve", data={"text": "IM269001 is held by Customs.", "csrf": csrf(c)})
    assert r.status_code == 302
    t = app.extensions["fha"].store.get(1)
    assert t["status"] == "Approved" and t["decided_by"] == "ops1" and t["edited"]
    rows = app.extensions["fha"].users.audit_rows()
    assert any(r["action"] == "ticket.approve" and r["who"] == "ops1" for r in rows)
    page = client_for(app, "sup1").get("/audit").get_data(as_text=True)
    assert "Who approved what" in page and "ops1" in page


def test_ops_cannot_act_on_a_ticket_assigned_to_someone_else(app):
    sup = client_for(app, "sup1")
    sup.post("/tickets/1/assign", data={"to": "ops2", "csrf": csrf(sup)})
    assert app.extensions["fha"].store.get(1)["assigned_to"] == "ops2"
    c = client_for(app, "ops1")
    assert c.get("/tickets/1").status_code == 404
    assert c.post("/tickets/1/approve", data={"csrf": csrf(c)}).status_code == 404
    assert client_for(app, "ops2").get("/tickets/1").status_code == 200


def test_pending_count_shown_after_sign_in(app):
    page = client_for(app, "ops1").get("/tickets").get_data(as_text=True)
    assert 'class="badge count"' in page and ">1<" in page


def test_lockout_after_five_failures(app):
    c = app.test_client()
    for _ in range(5):
        c.post("/login", data={"username": "ops1", "password": "wrong-Password-1", "csrf": csrf(c, "/login")})
    r = c.post("/login", data={"username": "ops1", "password": PW, "csrf": csrf(c, "/login")})
    assert r.status_code == 401
    acts = [r["action"] for r in app.extensions["fha"].users.audit_rows()]
    assert "login.locked" in acts and acts.count("login.fail") >= 5


def test_same_message_for_unknown_user(app):
    c = app.test_client()
    a = c.post("/login", data={"username": "nobody", "password": PW, "csrf": csrf(c, "/login")})
    b = c.post("/login", data={"username": "ops1", "password": "Wrong-pass-2026", "csrf": csrf(c, "/login")})
    msg = "wrong username or password, or the account is locked"
    assert msg in a.get_data(as_text=True) and msg in b.get_data(as_text=True)


def test_new_user_must_change_one_time_password(app):
    admin = client_for(app, "admin1")
    admin.post("/admin/users", data={"op": "create", "username": "ops3", "role": "ops", "password": "One-time-2026!",
                                     "csrf": csrf(admin, "/admin/users")})
    c = client_for(app, "ops3", "One-time-2026!")
    r = c.get("/tickets")
    assert r.status_code == 302 and r.headers["Location"].endswith("/password")
    c.post("/password", data={"old": "One-time-2026!", "new": "My-own-pass-2026", "again": "My-own-pass-2026",
                              "csrf": csrf(c, "/password")})
    assert c.get("/tickets").status_code == 200


def test_deactivated_user_is_signed_out_at_once(app):
    c = client_for(app, "ops1")
    us = app.extensions["fha"].users
    us.set_active(us.by_name("ops1")["id"], False, "admin1")
    assert c.get("/tickets").status_code == 302


def test_last_admin_cannot_be_removed(app):
    us = app.extensions["fha"].users
    with pytest.raises(AuthError, match="last active admin"):
        us.set_role(us.by_name("admin1")["id"], "ops", "admin1")


def test_audit_log_is_append_only(app):
    db = app.extensions["fha"].users.db
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        db.execute("DELETE FROM audit")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        db.execute("UPDATE audit SET who='x'")


def test_reveal_original_message_is_audited(app):
    c = client_for(app, "ops1")
    page = c.get("/tickets/1?show=original").get_data(as_text=True)
    assert "Why is IM269001 held?" in page
    assert any(r["action"] == "ticket.reveal_message" for r in app.extensions["fha"].users.audit_rows())


def test_customer_text_is_escaped(app):
    store = app.extensions["fha"].store
    store.add_updates([{"update_id": 2, "chat_id": "111", "text": "<script>alert(1)</script>"}],
                      lambda t: t)
    store.update(2, "agent", "manual", "", "Manual reply needed")
    page = client_for(app, "ops1").get("/tickets/2").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page


def test_admin_links_chat_and_uploads_procedure(app, monkeypatch):
    monkeypatch.setattr(type(app.extensions["fha"]), "parties", lambda self: {"P1": {"NAME": "Test Co"}})
    c = client_for(app, "admin1")
    c.post("/admin/chats", data={"op": "link", "chat_id": "222", "party_id": "P1", "csrf": csrf(c, "/admin/chats")})
    assert app.extensions["fha"].store.party_of("222") == "P1"
    c.post("/admin/chats", data={"op": "link", "chat_id": "333", "party_id": "NOPE", "csrf": csrf(c, "/admin/chats")})
    assert app.extensions["fha"].store.party_of("333") is None

    tok = csrf(c, "/admin/procedures")
    bad = c.post("/admin/procedures", data={"doc_code": "POL-01", "version": "3", "title": "Waivers",
                                            "effective": "2026-12-01", "csrf": tok,
                                            "file": (__import__("io").BytesIO(b"MZ not a pdf"), "x.pdf")},
                 content_type="multipart/form-data", follow_redirects=True)
    assert "not a PDF" in bad.get_data(as_text=True)
    ok = c.post("/admin/procedures", data={"doc_code": "POL-01", "version": "3", "title": "Waivers",
                                           "effective": "2026-12-01", "csrf": tok,
                                           "file": (__import__("io").BytesIO(pdf_bytes()), "../../evil.pdf")},
                content_type="multipart/form-data", follow_redirects=True)
    text = ok.get_data(as_text=True)
    assert "POL-01_v3_Waivers.pdf added as Current" in text and "rag-build" in text
    from fha.rag.chunks import read_register

    reg = {r["version"]: r["status"] for r in read_register(app.extensions["fha"].settings.company_dir / "procedures")}
    assert reg == {"2": "Superseded", "3": "Current"}
    ops = client_for(app, "ops1")
    assert ops.get("/docs/procedures/POL-01_v2.pdf").status_code == 404   # superseded no longer served
    assert ops.get("/docs/procedures/POL-01_v3_Waivers.pdf").status_code == 200
