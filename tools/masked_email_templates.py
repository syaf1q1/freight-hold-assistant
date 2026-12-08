"""One gateway-masked email body per subject template (signature cut). Prints no raw personal data."""
import collections, os, pathlib, re, sys
from dotenv import load_dotenv
load_dotenv(".env")
from fha.emails.reader import read_emails, mask_email
from fha.ingest.link import build
from fha.privacy.gateway import open_gateway
from fha.privacy.masked_view import read_telegram_contacts
E = pathlib.Path(os.environ["EXPORTS_DIR"])
ds = build(E)
gw = open_gateway(pathlib.Path("data"), os.environ["VAULT_KEY"], ds.parties,
                  [r for s in ds.shipments.values() for r in s.tracker],
                  read_telegram_contacts(pathlib.Path(os.environ["COMPANY_DIR"])))
emails = read_emails(E / "emails")
for e in emails:   # register all header names first
    mask_email(e, gw) if False else None
def template(subj):
    s = re.sub(r"\b(?:IM|EX)\d{6}\b", "<JOB>", subj)
    s = re.sub(r"\b(?:MRDN|ORCH|PLCN|TJMR)\d{8}\b", "<BL>", s)
    s = re.sub(r"\b[A-Za-z]{4}[\s-]?\d{6}[\s-]?\d\b", "<CNTR>", s)
    s = re.sub(r"\d+", "9", s)
    return re.sub(r"\[[A-Z]+_9\]", "[TOK]", s)
groups = collections.defaultdict(list)
for e in emails:
    groups[template(e.subject)].append(e)
which = int(sys.argv[1]) if len(sys.argv) > 1 else 0
for t, es in sorted(groups.items(), key=lambda x: -len(x[1])):
    e = es[min(which, len(es) - 1)]
    m = mask_email(e, gw)
    print(f"==== [{len(es)}] {gw.mask_text(t, use_local_model=False).text}  ({e.file}, from {m['from_domain']}, {m['sent']})")
    print(m["body"].strip())
