"""Time saved per question, with the "after" time measured on the prototype (step 11).

1. `python tools/time_saved.py --send` posts the held-out messages that should get a draft
   (eval/message_testset.json, owner chats) to the Telegram simulator, as customers would.
2. With `python -m fha serve` running, a person signs in as an operations user, opens each waiting ticket, reads
   the draft and its sources, and approves (or edits / hands over) as they would for real.
3. `python tools/time_saved.py` reads the ticket log (no message text) and writes eval/time_saved.md:
   message -> draft ready (system), draft -> opened (queue, not work), opened -> decided (review work),
   decided -> sent (system).
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
import sys
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.chdir(ROOT)

from fha import config  # noqa: E402

# Before: one "why is my container held / why was I charged" question answered by an operations executive today
# (brief section 3: job system, customs portal, permit status, shipping-line emails, scanned documents, Excel
# tracker, one by one). Minutes are our assumptions, stated per step.
BEFORE = [
    ("Read the chat, identify the customer, find the job in the legacy job system (by container or B/L)", 3),
    ("Check customs status (K1/K2) on the customs portal", 3),
    ("Check permit status with the agency / permit master", 2),
    ("Search shipping-line, customs and customer emails for the job", 6),
    ("Open scanned B/L, invoice, packing list and declaration; compare consignee, weight, quantity", 5),
    ("Read the Excel ops tracker remarks", 2),
    ("D&D: look up free time and tariff, count days per container, split days by cause and payer", 8),
    ("Find the procedure (or ask a senior) for what to tell the customer and who pays", 5),
    ("Write the reply", 4),
    ("Supervisor check, then send in Telegram", 2),
]
MIN_READ_SECONDS = 30   # a review shorter than this is a click-through, not a read of the draft and its sources
MANUAL_AFTER = 12   # assumption: a hand-over ticket still saves the searching (timeline, evidence, D&D on one page)


def send(n: int) -> None:
    from fha.ingest.link import build
    from fha.privacy.masked_view import read_telegram_contacts

    exports, company, _ = config.load_paths()
    ds = build(exports)
    chat_of = {r["party_id"]: r["chat_id"] for r in read_telegram_contacts(company)}
    msgs = [m for m in json.loads(Path("eval/message_testset.json").read_text(encoding="utf-8"))["messages"]
            if m["from"] == "owner" and m["expect"] == "draft"][:n]
    sim = os.environ.get("TELEGRAM_API_BASE", "http://127.0.0.1:8082")
    for m in msgs:
        s = ds.shipments[m["job"]]
        box = s.containers[0].container if s.containers else ""
        text = m["text"].format(job=s.job.job, bl=s.job.bl or "", box=box, box_spaced=f"{box[:4]} {box[4:10]} {box[10:]}")
        r = requests.post(sim + "/send", data={"chat_id": chat_of[s.customer_party_id], "text": text}, timeout=10)
        print(m["id"], r.status_code)


def t(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def minutes(xs):
    xs = [x for x in xs if x is not None]
    return (statistics.median(xs), min(xs), max(xs), len(xs)) if xs else None


def report() -> int:
    settings = config.load()
    con = sqlite3.connect(settings.data_dir / "app.db")
    con.row_factory = sqlite3.Row
    rows = []
    for tk in con.execute("SELECT id, received_at, status, edited FROM tickets"):
        log = {}
        for r in con.execute("SELECT at, who, action FROM ticket_log WHERE ticket_id=? ORDER BY id", (tk["id"],)):
            log.setdefault(r["action"].split(" ")[0], (r["at"], r["who"]))
        prepared = log.get("drafted") or log.get("manual")
        opened, decided = log.get("opened"), log.get("approved") or log.get("rejected")
        if not (prepared and opened and decided):
            continue
        rows.append(dict(id=tk["id"], manual="manual" in log, edited=bool(tk["edited"]),
                         system=(t(prepared[0]) - t(tk["received_at"])).total_seconds() / 60,
                         queue=(t(opened[0]) - t(prepared[0])).total_seconds() / 60,
                         review=(t(decided[0]) - t(opened[0])).total_seconds() / 60,
                         send=(t(log["sent"][0]) - t(decided[0])).total_seconds() / 60 if "sent" in log else None))
    all_drafts = [r for r in rows if not r["manual"]]
    drafts = [r for r in all_drafts if r["review"] * 60 >= MIN_READ_SECONDS]
    skims = [r for r in all_drafts if r["review"] * 60 < MIN_READ_SECONDS]
    L = ["# Time saved per question", "",
         "One customer question such as \"why is my container held?\" or \"why was I charged D&D?\". "
         "**Before** minutes are assumptions per step. **After** minutes are measured on the prototype from the "
         "ticket log (`python tools/time_saved.py`): the customer message time, when the draft was ready, when a "
         "reviewer first opened the ticket, when they approved, and when the reply was sent.", ""]
    if not drafts:
        L += ["No reviewed tickets yet (or all were click-throughs): run the timed review session described in `tools/time_saved.py`."]
        Path("eval/time_saved.md").write_text("\n".join(L) + "\n", encoding="utf-8")
        print("\n".join(L))
        return 1
    sys_m, send_m = (minutes([r[k] for r in all_drafts]) for k in ("system", "send"))
    rev_m = minutes([r["review"] for r in drafts])
    review = rev_m[0]
    system = sys_m[0] + (send_m[0] if send_m else 0)
    before_total = sum(m for _, m in BEFORE)
    after_rows = [
        ("Read the chat, identify the customer, find the job", "0 (linked chat + reference lookup, automatic)"),
        ("Customs, permit, emails, documents, tracker", "0 (events and document checks built in advance)"),
        ("D&D days, amount, split by cause and payer", "0 (code, TAR-01 / POL-01)"),
        ("Procedure and what to tell the customer", "0 (cited in the draft)"),
        ("Message to draft ready (system, measured)", f"{sys_m[0]:.2f} (median of {sys_m[3]}; max {sys_m[2]:.2f})"),
        ("Reviewer reads draft and sources, edits if needed, approves (measured)",
         f"{review:.2f} (median of {rev_m[3]}; {rev_m[1]:.2f}-{rev_m[2]:.2f})"),
        ("Approved to sent (system, measured)", f"{send_m[0]:.2f}" if send_m else "n/a"),
    ]
    after_total = system + review
    L += ["| Step | Before (min) | | After step | After (min) |", "|---|---|---|---|---|"]
    for i in range(max(len(BEFORE), len(after_rows))):
        b = BEFORE[i] if i < len(BEFORE) else ("", "")
        a = after_rows[i] if i < len(after_rows) else ("", "")
        L.append(f"| {b[0]} | {b[1]} | | {a[0]} | {a[1]} |")
    L += [f"| **Total** | **{before_total}** | | | **{after_total:.1f}** |", "",
          f"Time saved on a drafted question: **{before_total - after_total:.1f} minutes "
          f"({100 * (before_total - after_total) / before_total:.0f}%)**.", "",
          "Queue time (draft ready until someone opens it) is waiting, not work, and is left out of both columns; "
          "review reminders keep it under `REVIEW_REMINDER_MINUTES`.", ""]
    share = None
    res = Path("eval/answer_results.md")
    if res.exists():
        got = [l.split("|")[4].strip() for l in res.read_text(encoding="utf-8").splitlines()
               if l.startswith("| M") and l.split("|")[2].strip() == "owner"]
        got = [g for g in got if g in ("draft", "manual")]
        share = got.count("manual") / len(got) if got else None
    if share is not None:
        blended = (1 - share) * after_total + share * MANUAL_AFTER
        L += [f"Not every message gets a draft: in the held-out message set {share:.0%} of linked-customer messages "
              f"went to a person (no evidence, conflicts, injection). Assuming {MANUAL_AFTER} minutes for those "
              f"(the ticket page still shows the timeline, evidence and D&D), the blended time is "
              f"**{blended:.1f} minutes** per question, saving **{before_total - blended:.1f} minutes "
              f"({100 * (before_total - blended) / before_total:.0f}%)**.", ""]
    L += ["Assumptions: the before steps follow the brief's description of today's work; the executive already "
          "knows the systems; one job per question; minutes exclude waiting for customs or carriers. Reviewed "
          f"tickets counted for review time: {len(drafts)}. The reviewer was one person reading the draft and its "
          "sources before approving, so real staff who trust the tool more may be faster."]
    if skims:
        L += ["", f"Left out of the review time: {len(skims)} ticket(s) approved less than {MIN_READ_SECONDS} seconds "
              "after opening (" + ", ".join(f"#{r['id']} {r['review'] * 60:.0f} s" for r in skims) + "), which is "
              "a click-through rather than a read. Their system times (message to draft, approval to send) are "
              "still counted above."]
    Path("eval/time_saved.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", type=int, nargs="?", const=6)
    a = ap.parse_args()
    if a.send:
        send(a.send)
    else:
        raise SystemExit(report())
