"""Command line: python -m fha {newkey,ingest,serve}"""

from __future__ import annotations

import argparse
import json
import os

from . import config


def cmd_ingest(no_local: bool) -> int:
    from .ingest.link import build, save
    from .privacy.gateway import open_gateway
    from .privacy.local_ner import LocalNER
    from .privacy.masked_view import masked_dataset, read_telegram_contacts

    exports, company, data_dir = config.load_paths()
    ds = build(exports)
    save(ds, data_dir / "clean")
    linked = sum(1 for s in ds.shipments.values() if s.customer_party_id)
    print(f"{len(ds.shipments)} shipments, {len(ds.by_container)} containers, "
          f"{linked} linked to a party, {len(ds.issues)} issues -> {data_dir / 'clean'}")

    local = None if no_local else LocalNER(os.environ.get("LOCAL_LLM_BASE", "http://127.0.0.1:11434"),
                                           os.environ.get("LOCAL_LLM_MODEL", "qwen3.5:4b"))
    tracker_rows = [r for s in ds.shipments.values() for r in s.tracker]
    gw = open_gateway(data_dir, os.environ.get("VAULT_KEY", ""), ds.parties, tracker_rows,
                      read_telegram_contacts(company), local)
    masked = masked_dataset(ds, gw, use_local_model=not no_local)
    text = json.dumps(masked, ensure_ascii=False, indent=1)
    leaks = gw.leaks_in(masked)
    if leaks:  # never write a "masked" file that is not
        print(f"LEAK CHECK FAILED: {len(leaks)} item(s), kinds {sorted({s.kind for s in leaks})}; masked file not written")
        return 1
    (data_dir / "clean" / "shipments_masked.json").write_text(text, encoding="utf-8")
    print(f"masked view written; vault holds {gw.vault.count()} tokens; "
          f"dictionary {len(gw.dictionary)} known values; local model pass: {'off' if no_local else 'on'}; leak check: 0")
    return 0


def cmd_docs(no_local: bool) -> int:
    import collections
    import dataclasses

    from .docs.documents import read_documents
    from .docs.mismatch import check_job
    from .ingest.link import build
    from .privacy.gateway import open_gateway
    from .privacy.local_ner import LocalNER
    from .privacy.masked_view import read_telegram_contacts

    exports, company, data_dir = config.load_paths()
    ds = build(exports)
    docs, problems = read_documents(exports / "documents", ds, data_dir / "ocr_cache")
    local = None if no_local else LocalNER(os.environ.get("LOCAL_LLM_BASE", "http://127.0.0.1:11434"),
                                           os.environ.get("LOCAL_LLM_MODEL", "qwen3.5:4b"))
    gw = open_gateway(data_dir, os.environ.get("VAULT_KEY", ""), ds.parties,
                      [r for s in ds.shipments.values() for r in s.tracker], read_telegram_contacts(company), local)
    findings = []
    for j, s in ds.shipments.items():
        findings += check_job(j, s.job.direction, docs, {c.container for c in s.containers}, gw.dictionary)
    masked = []
    for d in docs:
        if d.doc_type == "ID_CARD":
            text = "[ID CARD COPY REMOVED]"
        else:
            text = gw.mask_text(d.text, use_local_model=not no_local, ocr=d.method == "ocr").text
        masked.append({"doc_id": d.doc_id, "file": d.file, "pages": d.pages, "doc_type": d.doc_type,
                       "method": d.method, "confidence": d.confidence, "job": d.job, "unreadable": d.unreadable,
                       "link_evidence": d.link_evidence, "link_conflict": d.link_conflict, "text": text})
    result = {"documents": masked, "mismatches": [dataclasses.asdict(f) for f in findings]}
    out = json.dumps(result, ensure_ascii=False, indent=1)
    leaks = gw.leaks_in(result)
    if leaks:
        print(f"LEAK CHECK FAILED: {len(leaks)} item(s), kinds {sorted({s.kind for s in leaks})}; file not written")
        return 1
    (data_dir / "clean").mkdir(parents=True, exist_ok=True)
    (data_dir / "clean" / "documents_masked.json").write_text(out, encoding="utf-8")
    types = collections.Counter(d.doc_type for d in docs)
    print(f"{len(docs)} documents from {len({d.file for d in docs})} files; types {dict(types)}")
    print(f"linked {sum(1 for d in docs if d.job)}, unlinked {sum(1 for d in docs if not d.job and d.doc_type != 'ID_CARD')}, "
          f"conflicts {sum(1 for d in docs if d.link_conflict)}, unreadable {sum(1 for d in docs if d.unreadable)}, "
          f"ID card pages removed {sum(1 for d in docs if d.doc_type == 'ID_CARD')}")
    print(f"mismatches {dict(collections.Counter((f.field, f.severity) for f in findings))}; skipped files {len(problems)}")
    print("leak check: 0")
    return 0


def cmd_events(no_local: bool, job: str | None) -> int:
    import collections
    import dataclasses

    from .emails.reader import read_emails, register_names
    from .events import document_events, email_events, field_events, timeline, tracker_events
    from .ingest.link import build
    from .privacy.gateway import open_gateway
    from .privacy.local_ner import LocalNER
    from .privacy.masked_view import read_telegram_contacts

    exports, company, data_dir = config.load_paths()
    out_file = data_dir / "clean" / "events_masked.json"
    if job:
        return _print_timeline(out_file, job.upper())
    ds = build(exports)
    local = None if no_local else LocalNER(os.environ.get("LOCAL_LLM_BASE", "http://127.0.0.1:11434"),
                                           os.environ.get("LOCAL_LLM_MODEL", "qwen3.5:4b"))
    gw = open_gateway(data_dir, os.environ.get("VAULT_KEY", ""), ds.parties,
                      [r for s in ds.shipments.values() for r in s.tracker], read_telegram_contacts(company), local)
    emails = read_emails(exports / "emails")
    register_names(emails, gw)

    def mask(text: str) -> str:
        return gw.mask_text(text, use_local_model=not no_local).text

    ev, skipped = email_events(emails, ds, mask)
    ev += tracker_events(ds, mask) + field_events(ds)
    docs_file = data_dir / "clean" / "documents_masked.json"
    if docs_file.exists():
        ev += document_events(json.loads(docs_file.read_text(encoding="utf-8"))["mismatches"])
    else:
        print("note: run `python -m fha docs` first to include document mismatches")
    per_job: dict[str, list] = collections.defaultdict(list)
    general = []
    for e in timeline(ev):
        d = dataclasses.asdict(e)
        d["when"] = e.when.isoformat(timespec="minutes") if e.when else None
        (per_job[e.job] if e.job else general).append(d)
    result = {"jobs": dict(sorted(per_job.items())), "general": general, "skipped_emails": skipped}
    leaks = gw.leaks_in(result)
    if leaks:
        print(f"LEAK CHECK FAILED: {len(leaks)} item(s), kinds {sorted({s.kind for s in leaks})}; file not written")
        return 1
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    by_src = collections.Counter(e.source_type for e in ev)
    mails = {e.source for e in ev if e.source_type == "email"}
    print(f"{len(emails)} emails: {len(mails)} gave events, {len(skipped)} skipped "
          f"({dict(collections.Counter(s['reason'] for s in skipped))})")
    print(f"events {len(ev)} by source {dict(by_src)}; jobs with events {len(per_job)} of {len(ds.shipments)}; "
          f"general {len(general)}")
    print("email links:", dict(collections.Counter(e.link for e in ev if e.source_type == "email")))
    print("cause events by kind:", dict(collections.Counter(e.kind for e in ev if e.category == "cause")))
    print("leak check: 0")
    return 0


def _print_timeline(out_file, job: str) -> int:
    if not out_file.exists():
        print("run `python -m fha events` first")
        return 1
    data = json.loads(out_file.read_text(encoding="utf-8"))
    evs = data["jobs"].get(job)
    if not evs:
        print(f"no events for {job}")
        return 1
    for e in evs:
        facts = ", ".join(f"{k}={v}" for k, v in e["facts"].items())
        print(f"{e['when'] or 'undated':16}  {e['category']:9} {e['kind']:18} {e['party']:9} "
              f"[{e['source_type']}: {e['source']}] {facts}")
        if e["text"] and e["source_type"] != "field":
            print(f"{'':18}{e['text'][:160]}")
    return 0


def cmd_explain(job: str | None, today_s: str | None, use_model: bool = False) -> int:
    from datetime import date

    from .causes import explain_job
    from .explain import render_text, to_record
    from .ingest.link import build
    from .privacy.gateway import open_gateway
    from .privacy.masked_view import read_telegram_contacts

    exports, company, data_dir = config.load_paths()
    ev_file = data_dir / "clean" / "events_masked.json"
    if not ev_file.exists():
        print("run `python -m fha events` first")
        return 1
    today = date.fromisoformat(today_s or os.environ.get("TODAY", "2026-11-20"))
    ds = build(exports)
    data = json.loads(ev_file.read_text(encoding="utf-8"))
    gw = open_gateway(data_dir, os.environ.get("VAULT_KEY", ""), ds.parties,
                      [r for s in ds.shipments.values() for r in s.tracker], read_telegram_contacts(company))
    client = None
    if use_model:
        from .llm import LLMClient

        client = LLMClient(os.environ.get("LLM_API_KEY", ""), os.environ.get("LLM_MODEL", ""),
                           os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"), data_dir=data_dir)
    from .llm import write_explanation

    if job:
        j = job.upper()
        if j not in ds.shipments:
            print(f"{j} is not in the job list")
            return 1
        rec = to_record(explain_job(j, ds, data["jobs"].get(j, []), data["general"], today))
        res = write_explanation(rec, client, gw.leaks)
        if client:
            print(f"[model: {res.reason}]")
        print(res.text if res.used_model else render_text(explain_job(j, ds, data["jobs"].get(j, []),
                                                                      data["general"], today)))
        if res.used_model:
            print()
            print("--- checked figures ---")
            print(rec["explanation"])
        return 0
    records = {j: to_record(explain_job(j, ds, data["jobs"].get(j, []), data["general"], today))
               for j in sorted(ds.shipments)}
    if client:
        import collections as _c
        outcome = _c.Counter()
        for r in records.values():
            res = write_explanation(r, client, gw.leaks)
            r["explanation_model"] = res.text if res.used_model else None
            r["explanation_model_reason"] = res.reason
            outcome[res.reason.split(":")[0]] += 1
        print(f"model wording: {dict(outcome)}")
    leaks = gw.leaks_in(records)
    if leaks:
        print(f"LEAK CHECK FAILED: {len(leaks)} item(s), kinds {sorted({s.kind for s in leaks})}; file not written")
        return 1
    (data_dir / "clean" / "answers_masked.json").write_text(json.dumps(records, ensure_ascii=False, indent=1),
                                                            encoding="utf-8")
    import collections
    verdicts = collections.Counter((r["verdict"], r["confidence"]) for r in records.values())
    causes = collections.Counter(r["main_cause"]["cause"] for r in records.values() if r["main_cause"])
    recon = collections.Counter(x["match"] for r in records.values() for x in r["dnd"]["reconciliation"])
    print(f"{len(records)} jobs: {dict(verdicts)}")
    print(f"main causes: {dict(causes)}")
    print(f"D&D lines matching the legacy charges: {recon[True]} of {sum(recon.values())}; "
          f"jobs with conflicts: {sum(1 for r in records.values() if r['conflicts'])}")
    print("leak check: 0")
    return 0


def _gateway(no_local: bool):
    from .ingest.link import build
    from .privacy.gateway import open_gateway
    from .privacy.local_ner import LocalNER
    from .privacy.masked_view import read_telegram_contacts

    exports, company, data_dir = config.load_paths()
    ds = build(exports)
    local = None if no_local else LocalNER(os.environ.get("LOCAL_LLM_BASE", "http://127.0.0.1:11434"),
                                           os.environ.get("LOCAL_LLM_MODEL", "qwen3.5:4b"))
    gw = open_gateway(data_dir, os.environ.get("VAULT_KEY", ""), ds.parties,
                      [r for s in ds.shipments.values() for r in s.tracker], read_telegram_contacts(company), local)
    return gw, ds, exports, company, data_dir


def _embedder(data_dir):
    from .rag.index import Embedder

    return Embedder(os.environ.get("LLM_API_KEY", ""), os.environ.get("EMBEDDING_MODEL", "text-embedding-3-small"),
                    os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"),
                    cache_file=data_dir / "index" / "embedding_cache.json")


def cmd_rag_build(no_local: bool) -> int:
    import collections

    from .rag.chunks import read_cases, read_procedures
    from .rag.index import Index
    from .rag.redact_pdf import redact_case

    gw, ds, exports, company, data_dir = _gateway(no_local)
    proc, superseded = read_procedures(company / "procedures")
    cases = read_cases(company / "closed_cases", lambda t: gw.mask_text(t, use_local_model=not no_local).text)
    chunks = proc + cases
    leaks = gw.leaks_in([c.to_dict() for c in chunks])
    if leaks:
        print(f"LEAK CHECK FAILED: {len(leaks)} item(s), kinds {sorted({s.kind for s in leaks})}; index not built")
        return 1
    redacted, failed = 0, []
    for pdf in sorted((company / "closed_cases").glob("CC-*.pdf")):
        try:
            redacted += redact_case(pdf, data_dir / "redacted_cases" / pdf.name, gw, use_local_model=not no_local)
        except ValueError as e:
            failed.append(str(e))
    emb = _embedder(data_dir)
    vectors = emb.embed([c.text for c in chunks])
    Index(chunks, vectors).save(data_dir / "index")
    (data_dir / "index" / "STALE").unlink(missing_ok=True)  # set when an admin uploads a procedure version
    flags = collections.Counter()
    for c in cases:
        if c.section == "1":
            flags["bad_practice"] += c.meta["bad_practice"]
            flags["incomplete"] += bool(c.meta["incomplete"])
    print(f"procedures: {len(proc)} chunks from current versions; superseded skipped: "
          f"{', '.join(r['file'] for r in superseded)}")
    print(f"closed cases: {len(cases)} chunks from {len({c.doc for c in cases})} cases; flagged {dict(flags)}")
    print(f"redacted case PDFs: {len({c.doc for c in cases}) - len(failed)} written ({redacted} areas removed); "
          f"failed {len(failed)}")
    for f in failed:
        print("  ", f)
    print(f"embeddings: {len(chunks)} vectors, model {emb.model}, {emb.tokens_used} new tokens")
    print("leak check: 0")
    return 1 if failed else 0


def cmd_ask(question: str, use_model: bool) -> int:
    from .rag.answer import answer, render
    from .rag.index import Index

    gw, ds, exports, company, data_dir = _gateway(no_local=True)
    idx_dir = data_dir / "index"
    if not (idx_dir / "chunks.json").exists():
        print("run `python -m fha rag-build` first")
        return 1
    idx = Index.load(idx_dir)
    emb = _embedder(data_dir)
    llm = None
    if use_model:
        from .llm import LLMClient

        llm = LLMClient(os.environ.get("LLM_API_KEY", ""), os.environ.get("LLM_MODEL", ""),
                        os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"), data_dir=data_dir)
    ans = answer(question, idx, emb.embed, lambda t: gw.mask_text(t, use_local_model=False).text,
                 os.environ.get("APP_BASE_URL", "http://127.0.0.1:5000"), llm)
    if use_model:
        print(f"[model: {ans.model_reason}]")
    print(render(ans))
    return 0


def cmd_create_admin(args) -> int:
    """No default accounts: the first admin is made here with a password typed by the person running it."""
    import getpass
    import sys

    from .web.auth import AuthError, Users

    _, _, data_dir = config.load_paths()
    users = Users(data_dir / "app.db")
    if users.with_role("admin"):
        print("an admin already exists; add users from the Users screen")
        return 1
    if args.password_stdin:
        pw = sys.stdin.readline().rstrip("\r\n")
    else:
        pw = getpass.getpass("Password (12+ characters): ")
        if pw != getpass.getpass("Again: "):
            print("passwords differ")
            return 1
    try:
        users.create(args.username, args.display or args.username, "admin", pw, "cli", must_change=False)
    except AuthError as e:
        print(e)
        return 1
    print(f"admin {args.username} created")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fha", description="Freight hold assistant")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("newkey", help="print a new VAULT_KEY for .env")
    p = sub.add_parser("ingest", help="read, link and mask the exports into DATA_DIR/clean")
    p.add_argument("--no-local", action="store_true", help="skip the local model pass (rules only)")
    p = sub.add_parser("docs", help="read, link and check the documents (OCR for scans)")
    p.add_argument("--no-local", action="store_true", help="skip the local model pass (rules only)")
    p = sub.add_parser("events", help="emails, remarks, fields and document checks -> timeline per job")
    p.add_argument("--no-local", action="store_true", help="skip the local model pass (rules only)")
    p.add_argument("--job", help="print the stored timeline for one job")
    p = sub.add_parser("explain", help="most likely cause, evidence and D&D split (all jobs, or --job)")
    p.add_argument("--job", help="print the answer for one job")
    p.add_argument("--today", help="scenario date (default TODAY in .env)")
    p.add_argument("--model", action="store_true", help="let the cloud model word the explanation (masked input, checked)")
    p = sub.add_parser("rag-build", help="mask, chunk and index procedures (current only) and closed cases")
    p.add_argument("--no-local", action="store_true", help="skip the local model pass (rules only)")
    p = sub.add_parser("ask", help="answer a procedure question with citations and similar closed cases")
    p.add_argument("question")
    p.add_argument("--model", action="store_true", help="let the cloud model word the answer (cited, checked)")
    p = sub.add_parser("serve", help="start the staff web app (and the background worker)")
    p.add_argument("--no-worker", action="store_true", help="web screens only; run `poll` separately")
    p = sub.add_parser("create-admin", help="create the first admin (only when no admin exists)")
    p.add_argument("username")
    p.add_argument("--display", default="")
    p.add_argument("--password-stdin", action="store_true", help="read the password from standard input")
    from .tickets import cli as tickets_cli

    tickets_cli.add_parsers(sub)
    args = parser.parse_args(argv)
    if args.cmd in ("link-chats", "poll", "tickets", "approve", "reject"):
        config.load_paths()
        return tickets_cli.run(args)

    if args.cmd == "newkey":
        from .privacy.vault import new_key

        print(new_key())
        return 0
    if args.cmd == "ingest":
        return cmd_ingest(args.no_local)
    if args.cmd == "docs":
        return cmd_docs(args.no_local)
    if args.cmd == "events":
        return cmd_events(args.no_local, args.job)
    if args.cmd == "ask":
        return cmd_ask(args.question, args.model)
    if args.cmd == "rag-build":
        return cmd_rag_build(args.no_local)
    if args.cmd == "explain":
        return cmd_explain(args.job, args.today, args.model)

    if args.cmd == "create-admin":
        return cmd_create_admin(args)
    settings = config.load()
    if args.cmd == "serve":
        from waitress import serve

        from .app import create_app

        app = create_app(settings)
        if not args.no_worker:
            import logging

            logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
            app.extensions["fha"].worker().start()
        print(f"Staff app on {settings.app_base_url}" + ("" if args.no_worker else
              " (worker on: Telegram polling, sending approved replies, review reminders)"))
        serve(app, host="127.0.0.1", port=settings.app_port, threads=8)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
