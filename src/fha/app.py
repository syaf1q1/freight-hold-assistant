"""Flask web app: staff sign-in, tickets, approvals, admin. Roles are checked on the server (web/views.py)."""

from __future__ import annotations

import functools
import json
import os
import re
from datetime import timedelta

from flask import Flask, abort, g, jsonify, redirect, request, send_from_directory, url_for

from . import __version__
from .config import Settings

CASE_FILE = re.compile(r"CC-\d{4}-\d{3}\.pdf")


class Services:
    """Shared objects for the web app. Heavy ones (job list, vault, answers) load on first use."""

    def __init__(self, settings: Settings):
        from .tickets.store import TicketStore
        from .web.auth import Users

        self.settings = settings
        key = settings.vault_key
        self.store = TicketStore(settings.data_dir / "app.db", key)
        self.users = Users(settings.data_dir / "app.db")
        self._key = key

    @functools.cache
    def ds(self):
        from .ingest.link import build

        return build(self.settings.exports_dir)

    def parties(self) -> dict:
        return self.ds().parties

    @functools.cache
    def vault(self):
        from .privacy.vault import Vault

        return Vault(self.settings.data_dir / "vault" / "vault.db", self._key)

    @functools.cache
    def gateway(self):
        from .privacy.gateway import PrivacyGateway, build_dictionary
        from .privacy.masked_view import read_telegram_contacts

        ds = self.ds()
        return PrivacyGateway(self.vault(), build_dictionary(
            ds.parties, [r for s in ds.shipments.values() for r in s.tracker],
            read_telegram_contacts(self.settings.company_dir)))

    def mask(self, text: str) -> str:
        return self.gateway().mask_text(text, use_local_model=False).text

    @functools.cache
    def index(self):
        from .rag.index import Index

        d = self.settings.data_dir / "index"
        return Index.load(d) if (d / "chunks.json").exists() else None

    @functools.cache
    def embedder(self):
        from .rag.index import Embedder

        return Embedder(self.settings.llm_api_key, self.settings.embedding_model,
                        os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"),
                        cache_file=self.settings.data_dir / "index" / "embedding_cache.json")

    def agent_context(self):
        from .tickets.agent import Context

        ev = self.settings.data_dir / "clean" / "events_masked.json"
        return Context(ds=self.ds(), events=json.loads(ev.read_text(encoding="utf-8")),
                       today=self.settings.today, index=self.index(), base_url=self.settings.app_base_url,
                       llm=self.llm() if os.environ.get("AGENT_MODEL_WORDING", "0") == "1" else None,
                       leaks=self.gateway().leaks)

    @functools.cache
    def llm(self):
        from .llm import LLMClient

        return LLMClient(self.settings.llm_api_key, self.settings.llm_model,
                         os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"), data_dir=self.settings.data_dir)

    def worker(self):
        from .tickets.telegram import Telegram
        from .tickets.worker import Worker

        tg = Telegram(self.settings.telegram_api_base, self.settings.telegram_bot_token)
        return Worker(self.store, self.users, self.settings, tg, self.agent_context, self.mask)

    def answers(self) -> dict:
        p = self.settings.data_dir / "clean" / "answers_masked.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def chat_label(self, chat_id: str) -> str:
        pid = self.store.party_of(chat_id)
        return f"linked to {pid}" if pid else "not linked"


def create_app(settings: Settings) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=settings.app_secret_key,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=settings.app_base_url.startswith("https://"),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=11 * 1024 * 1024,
    )
    app.extensions["fha_settings"] = settings
    app.extensions["fha"] = Services(settings)

    from .web.views import bp

    app.register_blueprint(bp)

    @app.after_request
    def headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        if resp.mimetype == "text/html":
            resp.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                       "frame-ancestors 'none'; form-action 'self'")
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/health")
    def health():
        return jsonify(status="ok", version=__version__)

    # Citation links: {base}/docs/procedures/<file>#page=N opens the PDF at the cited page (the viewer reads #page).
    # Only current procedures from the register, and only redacted closed cases, are served; staff only.
    proc_dir = settings.company_dir / "procedures"
    case_dir = settings.data_dir / "redacted_cases"

    def signed_in():
        if not g.get("user"):
            abort(redirect(url_for("web.login", next=request.path)))

    @app.get("/docs/procedures/<name>")
    def procedure_pdf(name: str):
        signed_in()
        from .rag.chunks import read_register

        current = {r["file"] for r in read_register(proc_dir) if r["status"].strip().lower() == "current"}
        if name not in current:
            abort(404)
        return send_from_directory(proc_dir.resolve(), name, mimetype="application/pdf")

    @app.get("/docs/cases/<name>")
    def case_pdf(name: str):
        signed_in()
        if not CASE_FILE.fullmatch(name):
            abort(404)
        return send_from_directory(case_dir.resolve(), name, mimetype="application/pdf")

    return app
