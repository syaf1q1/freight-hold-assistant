"""Print the MASKED text layer of PDFs (developer tool; raw text is never printed)."""
import os, sys, pathlib, warnings
warnings.filterwarnings("ignore")
import pymupdf
from dotenv import load_dotenv
load_dotenv(".env"); sys.stdout.reconfigure(encoding="utf-8")
from fha.ingest.link import build
from fha.privacy.gateway import open_gateway
from fha.privacy.local_ner import LocalNER
from fha.privacy.masked_view import read_telegram_contacts

ds = build(pathlib.Path(os.environ["EXPORTS_DIR"]))
gw = open_gateway(pathlib.Path("data"), os.environ["VAULT_KEY"], ds.parties,
                  [r for s in ds.shipments.values() for r in s.tracker],
                  read_telegram_contacts(pathlib.Path(os.environ["COMPANY_DIR"])),
                  LocalNER(os.environ.get("LOCAL_LLM_BASE", "http://127.0.0.1:11434"), os.environ.get("LOCAL_LLM_MODEL", "qwen3.5:4b")))
from fha.docs.reader import read_pdf
for f in sys.argv[1:]:
    for page in read_pdf(pathlib.Path(f), pathlib.Path("data/ocr_cache")):
        m = gw.mask_text(page.text)
        print(f"===== {pathlib.Path(f).name} p{page.page} {page.method} rot={page.rotation} conf={page.confidence} masked={m.counts} local={m.local_model_used}")
        print(m.text)
