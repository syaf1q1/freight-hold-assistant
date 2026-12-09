"""Staff web screens. Every route states the roles allowed and the check runs on the server (`need`), whatever
the page shows. Ticket rules (who may see, approve, assign) live in tickets/service.py and are called here
with the signed-in user's role, read fresh from the database on every request.
"""
from __future__ import annotations

import functools
import json
import secrets
from datetime import date, datetime, timedelta

from collections import deque

from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, session,
                   url_for)

from ..tickets.service import (NotAllowed, OPEN, approve, assign, link_chat, reject, visible_to)
from ..ratelimit import RateLimit
from .auth import ROLES, AuthError
from .procedures import UploadError, add_version

bp = Blueprint("web", __name__)
PENDING = ("Pending review", "Manual reply needed")


def svc():
    return current_app.extensions["fha"]


# --- session, CSRF, role checks ------------------------------------------------------------------------------
@bp.before_app_request
def load_user():
    g.user = None
    uid = session.get("uid")
    if uid:
        u = svc().users.get(uid)
        if u and u["active"] and session.get("pw") == u["pw_hash"][-16:]:  # password change ends other sessions
            g.user = u
        else:
            session.clear()
    if request.method == "POST":
        sent = request.form.get("csrf") or request.headers.get("X-CSRF-Token", "")
        if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
            abort(400, "form expired, reload the page")
    if g.user and g.user["must_change"] and request.endpoint not in ("web.password", "web.logout", "static"):
        return redirect(url_for("web.password"))


@bp.app_context_processor
def template_globals():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    pending = 0
    if g.get("user") and g.user["role"] in ("ops", "supervisor"):
        pending = sum(1 for t in svc().store.list(PENDING) if visible_to(t, g.user["username"], g.user["role"]))
    return {"csrf_token": session["csrf"], "me": g.get("user"), "ROLES": ROLES, "pending_count": pending}


def need(*roles):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            if not g.user:
                return redirect(url_for("web.login", next=request.path))
            if g.user["role"] not in roles:
                svc().users.audit(g.user["username"], g.user["role"], "denied", request.path, "", _ip())
                abort(403)
            return fn(*a, **k)
        return wrapper
    return deco


def _ip() -> str:
    return request.remote_addr or ""


def _audit(action: str, target="", detail: dict | str = "") -> None:
    svc().users.audit(g.user["username"], g.user["role"], action, target, detail, _ip())


# --- sign-in -------------------------------------------------------------------------------------------------
@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if LOGIN_FAILS.blocked(_ip()):
            svc().users.audit(request.form.get("username", "")[:40], "-", "login.rate_limited", "", "", _ip())
            flash("Too many failed sign-ins from this address. Try again later.", "error")
            return render_template("login.html"), 429
        try:
            u = svc().users.login(request.form.get("username", "").strip(), request.form.get("password", ""), _ip())
        except AuthError as e:
            LOGIN_FAILS.add(_ip())
            flash(str(e), "error")
            return render_template("login.html"), 401
        session.clear()  # new session id contents on sign-in
        session.permanent = True
        session.update(uid=u["id"], pw=u["pw_hash"][-16:], csrf=secrets.token_urlsafe(32))
        nxt = request.args.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("web.home"))
    return render_template("login.html")


@bp.post("/logout")
def logout():
    if g.user:
        _audit("logout")
    session.clear()
    return redirect(url_for("web.login"))


@bp.route("/password", methods=["GET", "POST"])
def password():
    if not g.user:
        return redirect(url_for("web.login"))
    if request.method == "POST":
        new = request.form.get("new", "")
        if new != request.form.get("again", ""):
            flash("the two new passwords differ", "error")
        else:
            try:
                svc().users.change_password(g.user["id"], request.form.get("old", ""), new)
                u = svc().users.get(g.user["id"])
                session["pw"] = u["pw_hash"][-16:]
                flash("password changed", "ok")
                return redirect(url_for("web.home"))
            except AuthError as e:
                flash(str(e), "error")
    return render_template("password.html")


@bp.get("/")
def home():
    if not g.user:
        return redirect(url_for("web.login"))
    return redirect(url_for("web.admin_users" if g.user["role"] == "admin" else "web.tickets"))


# --- tickets (ops, supervisor) -----------------------------------------------------------------------------
def _overdue(t: dict) -> bool:
    mins = svc().settings.review_reminder_minutes
    return t["status"] in PENDING and datetime.fromisoformat(t["created"]) < datetime.now() - timedelta(minutes=mins)


@bp.get("/tickets")
@need("ops", "supervisor")
def tickets():
    view = request.args.get("view", "pending")
    me, role = g.user["username"], g.user["role"]
    visible = [t for t in svc().store.list() if visible_to(t, me, role)]
    for t in visible:
        t["overdue"] = _overdue(t)
    queues = {
        "pending": [t for t in visible if t["status"] in PENDING],
        "open": [t for t in visible if t["status"] in OPEN],
        "overdue": [t for t in visible if t["overdue"]],
    }
    return render_template("tickets.html", rows=queues.get(view, visible), view=view,
                           counts={name: len(rows) for name, rows in queues.items()})


def _ticket_or_404(tid: int) -> dict:
    t = svc().store.get(tid)
    if not t or not visible_to(t, g.user["username"], g.user["role"]):
        abort(404)
    return t


@bp.get("/tickets/<int:tid>")
@need("ops", "supervisor")
def ticket(tid: int):
    t = _ticket_or_404(tid)
    original = None
    if request.args.get("show") == "original":
        original = svc().store.text_of(tid)
        _audit("ticket.reveal_message", tid)
    svc().store.opened(tid, g.user["username"])
    staff = svc().users.with_role("ops", "supervisor") if g.user["role"] == "supervisor" else []
    return render_template("ticket.html", t=t, log=svc().store.log(tid), original=original, staff=staff,
                           overdue=_overdue(t), chat=svc().chat_label(t["chat_id"]))


def _act(tid: int, fn, action: str, **detail):
    try:
        t = fn()
    except NotAllowed as e:
        _audit("denied", f"ticket {tid}", str(e))
        abort(403)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("web.ticket", tid=tid))
    _audit(action, f"ticket {tid}", detail)
    flash(f"ticket {tid}: {t['status']}", "ok")
    return redirect(url_for("web.ticket", tid=tid))


@bp.post("/tickets/<int:tid>/approve")
@need("ops", "supervisor")
def ticket_approve(tid: int):
    _ticket_or_404(tid)
    text = request.form.get("text")
    return _act(tid, lambda: approve(svc().store, tid, g.user["username"], g.user["role"], text),
                "ticket.approve")


@bp.post("/tickets/<int:tid>/reject")
@need("ops", "supervisor")
def ticket_reject(tid: int):
    _ticket_or_404(tid)
    return _act(tid, lambda: reject(svc().store, tid, g.user["username"], g.user["role"],
                                    request.form.get("reason", "")), "ticket.reject")


@bp.post("/tickets/<int:tid>/assign")
@need("ops", "supervisor")
def ticket_assign(tid: int):
    _ticket_or_404(tid)
    to = request.form.get("to") or None
    if g.user["role"] == "ops":
        to = g.user["username"]  # ops can only take a ticket for themselves
    elif to and not any(u["username"] == to for u in svc().users.with_role("ops", "supervisor")):
        flash("no such staff member", "error")
        return redirect(url_for("web.ticket", tid=tid))
    return _act(tid, lambda: assign(svc().store, tid, g.user["username"], g.user["role"], to),
                "ticket.assign", to=to or "")


# --- shipment evidence (ops, supervisor) -------------------------------------------------------------------
@bp.get("/jobs/<job>")
@need("ops", "supervisor")
def job(job: str):
    rec = svc().answers().get(job.upper())
    if not rec:
        abort(404)
    reveal = request.args.get("names") == "show"
    text = json.dumps(rec, ensure_ascii=False, indent=1)
    if reveal:  # re-identification for staff only: the model never sees this
        rec = json.loads(svc().vault().reveal(text))
        _audit("job.reveal_names", job.upper())
    return render_template("job.html", rec=rec, reveal=reveal)


# --- audit (supervisor: ticket decisions; admin: everything) -------------------------------------------------
@bp.get("/audit")
@need("supervisor", "admin")
def audit():
    prefix = "ticket." if g.user["role"] == "supervisor" else request.args.get("action") or None
    rows = svc().users.audit_rows(500, prefix)
    if g.user["role"] == "supervisor":
        decisions = [t for t in svc().store.list(("Approved", "Sending", "Sent", "Rejected", "Closed"))
                     if t["decided_by"]]
    else:
        decisions = []
    return render_template("audit.html", rows=rows, decisions=decisions)


# --- admin -------------------------------------------------------------------------------------------------
@bp.route("/admin/users", methods=["GET", "POST"])
@need("admin")
def admin_users():
    us = svc().users
    if request.method == "POST":
        f, me = request.form, g.user["username"]
        try:
            op = f.get("op")
            if op == "create":
                us.create(f["username"].strip(), f.get("display", "").strip(), f["role"], f["password"], me,
                          email=f.get("email", "").strip())
            elif op == "role":
                us.set_role(int(f["uid"]), f["role"], me)
            elif op in ("activate", "deactivate"):
                if int(f["uid"]) == g.user["id"]:
                    raise AuthError("you cannot deactivate yourself")
                us.set_active(int(f["uid"]), op == "activate", me)
            elif op == "reset":
                us.reset_password(int(f["uid"]), f["password"], me)
            flash("saved", "ok")
        except (AuthError, KeyError, ValueError) as e:
            flash(str(e), "error")
        return redirect(url_for("web.admin_users"))
    return render_template("admin_users.html", users=us.all())


@bp.route("/admin/chats", methods=["GET", "POST"])
@need("admin")
def admin_chats():
    store = svc().store
    if request.method == "POST":
        f = request.form
        chat = f.get("chat_id", "").strip()
        if not chat.lstrip("-").isdigit():
            flash("chat id must be a number", "error")
        elif f.get("op") == "unlink":
            store.unlink_chat(chat, g.user["username"])
            _audit("chat.unlink", chat)
            flash(f"chat {chat} unlinked", "ok")
        else:
            try:
                link_chat(store, chat, f.get("party_id", ""), g.user["username"], g.user["role"], svc().parties())
                _audit("chat.link", chat, {"party": f.get("party_id", "")})
                flash(f"chat {chat} linked", "ok")
            except (NotAllowed, ValueError) as e:
                flash(str(e), "error")
        return redirect(url_for("web.admin_chats"))
    links = [dict(r) for r in store.db.execute("SELECT * FROM chat_links ORDER BY active DESC, chat_id")]
    parties = svc().parties()
    names = {pid: p.get("NAME", "") for pid, p in parties.items()}
    return render_template("admin_chats.html", links=links, names=names)


@bp.route("/admin/procedures", methods=["GET", "POST"])
@need("admin")
def admin_procedures():
    from ..rag.chunks import read_register

    proc_dir = svc().settings.company_dir / "procedures"
    if request.method == "POST":
        f = request.form
        up = request.files.get("file")
        try:
            if not up:
                raise UploadError("choose a PDF file")
            data = up.read(10 * 1024 * 1024 + 1)
            name = add_version(proc_dir, f.get("doc_code", ""), f.get("version", ""), f.get("title", ""),
                               date.fromisoformat(f.get("effective", "")), data)
            (svc().settings.data_dir / "index" / "STALE").parent.mkdir(parents=True, exist_ok=True)
            (svc().settings.data_dir / "index" / "STALE").write_text(name, encoding="utf-8")
            _audit("procedure.add_version", f.get("doc_code", ""), {"version": f.get("version"), "file": name})
            flash(f"{name} added as Current; the previous version is now Superseded. "
                  "Run `python -m fha rag-build` to update the search index.", "ok")
        except (UploadError, ValueError) as e:
            flash(str(e), "error")
        return redirect(url_for("web.admin_procedures"))
    stale = (svc().settings.data_dir / "index" / "STALE").exists()
    return render_template("admin_procedures.html", rows=read_register(proc_dir), stale=stale)


# --- live pending count and staff chatbot --------------------------------------------------------------------
@bp.get("/api/pending")
def api_pending():
    """Polled by static/app.js every 30 s so the badge stays current while staff work."""
    if not g.user:
        return jsonify(error="sign in"), 401
    n = 0
    if g.user["role"] in ("ops", "supervisor"):
        n = sum(1 for t in svc().store.list(PENDING) if visible_to(t, g.user["username"], g.user["role"]))
    return jsonify(pending=n)


_HISTORY: dict[int, deque] = {}
CHAT_LIMIT = RateLimit(20, 60)          # questions per user per minute
LOGIN_FAILS = RateLimit(20, 15 * 60)    # failed sign-ins per IP address per 15 minutes


@bp.route("/chat", methods=["GET", "POST"])
@need("ops", "supervisor", "admin")
def chat():
    from .chatbot import ask

    hist = _HISTORY.setdefault(g.user["id"], deque(maxlen=10))  # this process only; nothing written to disk
    if request.method == "POST":
        q = request.form.get("q", "")
        if not CHAT_LIMIT.allow(str(g.user["id"])):
            flash("Too many questions in a minute; please wait a moment.", "error")
            return render_template("chat.html", history=list(hist)), 429
        try:
            r = ask(q, g.user["username"], g.user["role"], svc())
        except Exception as e:  # embedding service down etc.: say so, do not crash
            from .chatbot import Reply

            r = Reply("refused", f"Search is not available right now ({type(e).__name__}). Try again shortly.")
        _audit("chat.ask", r.kind, (r.masked_question or svc().mask(q))[:200])
        hist.append({"q": q, "r": r})
        return redirect(url_for("web.chat"))
    return render_template("chat.html", history=list(hist))


@bp.app_errorhandler(403)
def forbidden(e):
    return render_template("error.html", code=403, msg="You do not have permission for this page."), 403


@bp.app_errorhandler(404)
def not_found(e):
    return render_template("error.html", code=404, msg="Not found."), 404
