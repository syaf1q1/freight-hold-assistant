"""Command-line front end for tickets (the staff web screens come with sign-in in step 8).

Until sign-in exists, --user/--role on the command line stand in for the signed-in user; the role checks in
service.py are the same ones the web app will call.
"""
from __future__ import annotations

import json
import os
from datetime import date

from .. import config
from .agent import Context
from .service import approve, link_chat, reject
from .store import TicketStore
from .telegram import Telegram


def _env():
    from ..__main__ import _gateway

    gw, ds, exports, company, data_dir = _gateway(no_local=True)
    store = TicketStore(data_dir / "app.db", os.environ.get("VAULT_KEY", ""))
    return gw, ds, company, data_dir, store


def _context(ds, data_dir) -> Context:
    from ..rag.index import Index

    ev = data_dir / "clean" / "events_masked.json"
    if not ev.exists():
        raise SystemExit("run `python -m fha events` first")
    idx_dir = data_dir / "index"
    return Context(ds=ds, events=json.loads(ev.read_text(encoding="utf-8")),
                   today=date.fromisoformat(os.environ.get("TODAY", "2026-11-20")),
                   index=Index.load(idx_dir) if (idx_dir / "chunks.json").exists() else None,
                   base_url=os.environ.get("APP_BASE_URL", "http://127.0.0.1:5000"))


def _telegram() -> Telegram:
    return Telegram(os.environ.get("TELEGRAM_API_BASE", "http://127.0.0.1:8082"),
                    os.environ.get("TELEGRAM_BOT_TOKEN", ""))


def cmd_link_chats(args) -> int:
    """Admin: link one chat (--chat, --party) or import the simulator's telegram_contacts.csv."""
    from ..privacy.masked_view import read_telegram_contacts

    gw, ds, company, data_dir, store = _env()
    if args.chat:
        link_chat(store, args.chat, args.party, args.user, args.role, ds.parties)
        print(f"linked chat {args.chat} to party {args.party}")
        return 0
    rows = read_telegram_contacts(company)
    for r in rows:
        link_chat(store, r["chat_id"], r["party_id"], args.user, args.role, ds.parties)
    print(f"linked {len(rows)} chats from telegram_contacts.csv (by {args.user})")
    return 0


def cmd_poll(args) -> int:
    """The background worker on its own: Telegram -> tickets -> drafts, send approved, review reminders."""
    import logging

    from ..app import Services

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    w = Services(config.load()).worker()
    if args.once:
        w.wait = 0
        r = w.round()
        w.store.release_lease("worker", w.holder)
        print(f"leader {r['leader']}: {r['new']} new, {r['processed']} processed, {r['sent']} sent, "
              f"{r['reminded']} reminders" + (f"; errors {r['errors']}" if r["errors"] else ""))
        return 0
    try:
        w.run()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_tickets(args) -> int:
    gw, ds, company, data_dir, store = _env()
    if args.id:
        t = store.get(args.id)
        if not t:
            print("not found")
            return 1
        print(f"Ticket {t['id']}  [{t['status']}]  chat {gw.mask_text(t['chat_id'], False).text}  "
              f"received {t['received_at']}")
        print(f"Message (masked): {t['text_masked']}")
        if args.reveal:  # staff only; never used on a path to a model or a log
            print(f"Message (original): {store.text_of(t['id'])}")
        print(f"Intent: {t['intent']}   Jobs: {', '.join(t['jobs']) or '-'}   Language: {t['language']}")
        print(f"Reason: {t['reason']}")
        if t["staff_notes"]:
            print("Notes for staff:\n  " + t["staff_notes"].replace("\n", "\n  "))
        print("\nDraft:\n" + (t["draft"] or "(none: manual reply needed)"))
        if t["sources"]:
            print("\nSources:")
            for s in t["sources"]:
                print(f"  - {s['type']}: {s['ref']}" + (f"  {s['link']}" if s.get("link") else ""))
        if t["final_text"]:
            print(f"\nApproved by {t['decided_by']} at {t['decided_at']}" + (" (edited)" if t["edited"] else ""))
            if t["diff"]:
                print(t["diff"])
        print("\nLog:")
        for e in store.log(t["id"]):
            print(f"  {e['at']}  {e['who']:<10} {e['action']}  {e['detail'] or ''}")
        return 0
    for t in store.list(tuple(args.status.split(",")) if args.status else None):
        print(f"{t['id']:>4}  {t['status']:<20} {','.join(t['jobs']) or '-':<20} {t['reason']}")
    return 0


def cmd_decide(args) -> int:
    gw, ds, company, data_dir, store = _env()
    if args.cmd == "approve":
        text = open(args.file, encoding="utf-8").read() if args.file else args.text
        t = approve(store, args.id, args.user, args.role, text)
    else:
        t = reject(store, args.id, args.user, args.role, args.reason)
    print(f"ticket {t['id']}: {t['status']} by {t['decided_by']}" + (" (edited)" if t.get("edited") else ""))
    return 0


def add_parsers(sub) -> None:
    p = sub.add_parser("link-chats", help="admin: link Telegram chats to customers")
    p.add_argument("--chat")
    p.add_argument("--party")
    p.add_argument("--user", required=True)
    p.add_argument("--role", required=True)
    p = sub.add_parser("poll", help="Telegram -> tickets -> drafts; send approved replies")
    p.add_argument("--once", action="store_true")
    p = sub.add_parser("tickets", help="list tickets, or show one")
    p.add_argument("id", nargs="?", type=int)
    p.add_argument("--status", help="comma-separated statuses")
    p.add_argument("--reveal", action="store_true", help="also show the customer's original words (staff only)")
    for name in ("approve", "reject"):
        p = sub.add_parser(name, help=f"{name} a ticket's reply")
        p.add_argument("id", type=int)
        p.add_argument("--user", required=True)
        p.add_argument("--role", required=True)
        if name == "approve":
            p.add_argument("--text", help="edited reply text (default: the draft as it is)")
            p.add_argument("--file", help="read the edited reply from a file")
        else:
            p.add_argument("--reason", required=True)


def run(args) -> int | None:
    return {"link-chats": cmd_link_chats, "poll": cmd_poll, "tickets": cmd_tickets, "approve": cmd_decide,
            "reject": cmd_decide}.get(args.cmd, lambda a: None)(args)


__all__ = ["add_parsers", "run", "config"]
