"""Show where the leak guard fires on masked documents, with the hit and its context shape-masked."""
import os, re, sys, pathlib, warnings
warnings.filterwarnings("ignore")
from dotenv import load_dotenv
load_dotenv(".env"); sys.stdout.reconfigure(encoding="utf-8")
from fha.ingest.link import build
from fha.docs.documents import read_documents
from fha.privacy.gateway import open_gateway
from fha.privacy.masked_view import read_telegram_contacts

TOKEN = re.compile(r"\[[A-Z]+_\d+\]")
def shape(t):
    out, pos = [], 0
    for m in TOKEN.finditer(t):
        out.append(re.sub(r"[a-z]", "a", re.sub(r"[A-Z]", "A", re.sub(r"\d", "9", t[pos:m.start()])))); out.append(m[0]); pos = m.end()
    out.append(re.sub(r"[a-z]", "a", re.sub(r"[A-Z]", "A", re.sub(r"\d", "9", t[pos:]))))
    return "".join(out)
E = pathlib.Path(os.environ["EXPORTS_DIR"])
ds = build(E); docs, _ = read_documents(E / "documents", ds, pathlib.Path("data/ocr_cache"))
gw = open_gateway(pathlib.Path("data"), os.environ["VAULT_KEY"], ds.parties, [r for s in ds.shipments.values() for r in s.tracker],
                  read_telegram_contacts(pathlib.Path(os.environ["COMPANY_DIR"])))
for d in docs:
    if d.doc_type == "ID_CARD": continue
    m = gw.mask_text(d.text, use_local_model=False).text
    for s in gw.leaks(m):
        print(d.doc_type, d.method, s.kind, s.source, "| before:", shape(m[max(0, s.start-50):s.start]).replace("\n", " / "),
              "| HIT:", shape(m[s.start:s.end]), "| after:", shape(m[s.end:s.end+25]).replace("\n", " / "))
