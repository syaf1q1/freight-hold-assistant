"""Proof that redacted page images hold no readable personal data, without anyone looking at them.

For each scanned page: make the redacted image the staff viewer would show, OCR that image again,
and run the leak check on whatever can still be read. Prints counts only.
Usage: python tools/redaction_check.py [max_pages]
"""

import os
import pathlib
import sys
import warnings

warnings.filterwarnings("ignore")
import cv2
import numpy as np
from dotenv import load_dotenv

load_dotenv(".env")
from fha.docs.reader import ocr_image, read_pdf
from fha.docs.redact import redacted_page_png
from fha.ingest.link import build
from fha.privacy.gateway import open_gateway
from fha.privacy.masked_view import read_telegram_contacts

limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10**6
E = pathlib.Path(os.environ["EXPORTS_DIR"])
cache = pathlib.Path("data/ocr_cache")
ds = build(E)
gw = open_gateway(pathlib.Path("data"), os.environ["VAULT_KEY"], ds.parties,
                  [r for s in ds.shipments.values() for r in s.tracker],
                  read_telegram_contacts(pathlib.Path(os.environ["COMPANY_DIR"])))
pages = checked = with_pd_before = leaks_after = id_cards = 0
for f in sorted((E / "documents").glob("scan_*.pdf")):
    for p in read_pdf(f, cache):
        if pages >= limit:
            break
        pages += 1
        before = gw.mask_text(p.text, use_local_model=False)
        if p.id_card:
            id_cards += 1
        elif not before.counts:
            continue  # nothing personal on this page to redact
        with_pd_before += 0 if p.id_card else 1
        png = redacted_page_png(f, p.page, gw, cache)
        img = cv2.cvtColor(cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
        text = "\n".join(b.text for b in ocr_image(img))
        found = gw.leaks(text)
        checked += 1
        if found:
            leaks_after += 1
            print(f"LEAK on {f.name} p{p.page}: kinds {sorted({s.kind for s in found})}")
print(f"pages scanned {pages}; ID card pages {id_cards}; pages with personal data {with_pd_before}; "
      f"redacted images re-read {checked}; images still showing personal data {leaks_after}")
