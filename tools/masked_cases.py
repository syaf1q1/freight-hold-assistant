"""Masked profile of company_files/closed_cases (rules-only masking). Prints no raw personal data."""
import collections, os, pathlib, re, sys
import pymupdf
from dotenv import load_dotenv
load_dotenv(".env")
from fha.ingest.link import build
from fha.privacy.gateway import open_gateway
from fha.privacy.masked_view import read_telegram_contacts
E = pathlib.Path(os.environ["EXPORTS_DIR"]); C = pathlib.Path(os.environ["COMPANY_DIR"]) / "closed_cases"
ds = build(E)
gw = open_gateway(pathlib.Path("data"), os.environ["VAULT_KEY"], ds.parties,
                  [r for s in ds.shipments.values() for r in s.tracker], read_telegram_contacts(C.parent))
files = sorted(C.glob("*.pdf"))
stat = collections.Counter(); pages = collections.Counter(); heads = collections.Counter()
for f in files:
    d = pymupdf.open(f)
    pages[len(d)] += 1
    txt = "".join(p.get_text() for p in d)
    stat["text" if len(txt.strip()) > 50 else "scan"] += 1
    for line in txt.splitlines():
        m = re.match(r"^\s*([A-Z][A-Za-z /&()-]{2,40}):", line)
        if m: heads[m[1]] += 1
print("files", len(files), dict(stat), "pages", dict(pages))
print("labels:", heads.most_common(40))
for name in sys.argv[1:]:
    d = pymupdf.open(C / name)
    print("=" * 20, name)
    print(gw.mask_text("\n".join(p.get_text() for p in d), use_local_model=False).text)
