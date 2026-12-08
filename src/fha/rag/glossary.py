"""Malay to English freight terms, added to a query so Malay questions find the English procedures.

The original words stay in the query; the English terms are appended. Only whole words are matched.
"""
from __future__ import annotations

import re

MALAY = {
    "bayar": "pay", "bayaran": "payment", "dibayar": "paid", "caj": "charges", "kos": "cost",
    "tanggung": "pays absorbs", "percuma": "free", "hari": "days", "kadar": "rate",
    "kastam": "customs", "periksa": "examination inspect", "pemeriksaan": "examination",
    "kontena": "container box", "kotak": "box", "hadir": "attend", "janji": "promise",
    "pengecualian": "waiver", "pelepasan": "release", "lepas": "release", "lepaskan": "release",
    "pelanggan": "customer", "penerima": "consignee", "pengirim": "shipper", "pengeksport": "exporter",
    "kapal": "vessel", "lambat": "late delay", "lewat": "late", "tertunda": "delayed", "sampai": "arrive",
    "lori": "truck haulier", "pemandu": "driver", "pengangkut": "haulier", "gudang": "warehouse",
    "permit": "permit", "lesen": "licence", "kelulusan": "approval", "agensi": "agency",
    "duti": "duty", "cukai": "tax", "invois": "invoice", "dokumen": "documents", "berat": "weight",
    "nama": "name", "salah": "wrong mismatch", "beza": "difference", "lain": "different",
    "tambang": "freight", "syarikat": "company", "perkapalan": "shipping line",
    "jawab": "reply answer", "balas": "reply", "pertikaian": "dispute", "tuntut": "claim",
    "tuntutan": "claim", "simpanan": "storage", "penyimpanan": "storage", "pelabuhan": "port",
    "kesesakan": "congestion", "sesak": "congested", "eksport": "export", "import": "import",
    "tempahan": "booking", "kosong": "empty", "naik": "escalate", "penyelia": "supervisor",
    "berapa": "how many", "siapa": "who", "bila": "when", "boleh": "can",
}
_WORD = re.compile(r"[A-Za-z]+")


def expand(query: str) -> str:
    extra = [MALAY[w.lower()] for w in _WORD.findall(query) if w.lower() in MALAY
             and MALAY[w.lower()] != w.lower()]
    return query + (" (" + " ".join(dict.fromkeys(extra)) + ")" if extra else "")
