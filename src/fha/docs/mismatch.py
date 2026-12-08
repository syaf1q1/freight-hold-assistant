"""Document mismatch check per job: consignee/shipper name, gross weight, packages, quantity, containers.

Plain code on local data. Cosmetic differences are ignored (case, punctuation, "Sdn. Bhd." vs
"Sdn Bhd", "23,175.1" vs "23175.10"). When a value comes from a weak OCR reading, a difference is
reported as "check the original" rather than as a mismatch, because the scan may be misread.
Findings carry document ids, never names: the names themselves stay in the vault.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher

from .documents import LOW_CONFIDENCE, Document

SUFFIXES = r"\b(SDN|BHD|BERHAD|CO|LTD|LIMITED|PTE|PVT|LLC|INC|CORP|CORPORATION|GMBH|PLC|AB|KK|PT|JSC|THE|ENTERPRISE)\b"


@dataclass
class Finding:
    job: str
    field: str  # consignee / shipper / gross_weight / packages / quantity / containers
    severity: str  # mismatch / check_original
    detail: str  # masked: no names
    documents: list[str]


def norm_name(name: str) -> str:
    s = re.sub(r"[^A-Z0-9 ]", " ", name.upper())
    s = re.sub(SUFFIXES, " ", s)
    return re.sub(r"\s+", "", s)


def same_name(a: str, b: str) -> float:
    return SequenceMatcher(None, norm_name(a), norm_name(b)).ratio()


def _weak(d: Document) -> bool:
    return d.method == "ocr" and d.confidence < LOW_CONFIDENCE


def resolve_party(name: str, dictionary) -> tuple[str | None, str]:
    """Which known party (party master) a written name refers to, and what text is left over.
    "Alpha Trading Sdn. Bhd." -> ("Alpha Trading Sdn Bhd", ""); "Alpha Trading Industries" -> (.., "INDUSTRIES")."""
    if dictionary is None:
        return None, norm_name(name)
    spans = [sp for sp in dictionary.find(name) if sp.kind == "PARTY"]
    if not spans:
        return None, norm_name(name)
    sp = max(spans, key=lambda x: x.end - x.start)
    return sp.value, norm_name(name[:sp.start] + " " + name[sp.end:])


def _compare_names(job: str, field: str, items: list[tuple[Document, str]], dictionary=None) -> list[Finding]:
    out = []
    if len(items) < 2:
        return out
    ref_doc, ref = max(items, key=lambda x: (x[0].method == "text", x[0].confidence))
    ref_party, ref_left = resolve_party(ref, dictionary)
    for d, name in items:
        if d is ref_doc:
            continue
        party, left = resolve_party(name, dictionary)
        ocr = d.method == "ocr" or ref_doc.method == "ocr"
        if ref_party and party:
            if party == ref_party and left == ref_left:
                continue  # same party, written differently ("Sdn. Bhd." vs "SDN BHD")
            sev = "mismatch" if not (_weak(d) or _weak(ref_doc)) else "check_original"
            what = "a different party" if party != ref_party else "the same name with extra words"
            out.append(Finding(job, field, sev, f"{field} on {d.doc_type} is {what} than on {ref_doc.doc_type}",
                               [ref_doc.doc_id, d.doc_id]))
            continue
        r = same_name(ref, name)
        if r >= 0.9 or (ocr and r >= 0.75):
            continue  # same name; small differences are cosmetic or OCR noise
        # one side is not a known party: real difference on clean text, unclear on a scan
        sev = "check_original" if ocr else "mismatch"
        out.append(Finding(job, field, sev, f"{field} on {d.doc_type} differs from {ref_doc.doc_type} "
                                            f"(similarity {r:.2f})", [ref_doc.doc_id, d.doc_id]))
    return out


def _compare_numbers(job: str, field: str, items: list[tuple[Document, Decimal]], rel: Decimal, absolute: Decimal) -> list[Finding]:
    out = []
    if len(items) < 2:
        return out
    ref_doc, ref = max(items, key=lambda x: (x[0].method == "text", x[0].confidence))
    for d, v in items:
        if d is ref_doc:
            continue
        diff = abs(v - ref)
        if diff <= max(absolute, abs(ref) * rel):
            continue
        sev = "check_original" if (_weak(d) or _weak(ref_doc)) else "mismatch"
        out.append(Finding(job, field, sev, f"{field}: {d.doc_type} says {v}, {ref_doc.doc_type} says {ref}",
                           [ref_doc.doc_id, d.doc_id]))
    return out


def check_job(job: str, direction: str, docs: list[Document], legacy_containers: set[str],
              dictionary=None) -> list[Finding]:
    docs = [d for d in docs if d.job == job and d.doc_type != "ID_CARD" and not d.unreadable]
    names_cons, names_ship, gross, packages, qty = [], [], [], [], []
    for d in docs:
        p = d.fields.parties
        if d.doc_type in ("BL", "PACKING_LIST") and p.get("consignee"):
            names_cons.append((d, p["consignee"]))
        if d.doc_type == "INVOICE" and p.get("buyer"):
            names_cons.append((d, p["buyer"]))
        if d.doc_type == "K1" and p.get("importer"):
            names_cons.append((d, p["importer"]))
        if d.doc_type == "BL" and p.get("shipper"):
            names_ship.append((d, p["shipper"]))
        if d.doc_type == "INVOICE" and p.get("seller"):
            names_ship.append((d, p["seller"]))
        if d.doc_type == "K2" and p.get("exporter"):
            names_ship.append((d, p["exporter"]))
        if d.doc_type in ("BL", "PACKING_LIST") and d.fields.gross_kg is not None:
            gross.append((d, d.fields.gross_kg))
        if d.doc_type in ("BL", "PACKING_LIST") and d.fields.packages is not None:
            packages.append((d, Decimal(d.fields.packages)))
        if d.doc_type in ("INVOICE", "K1", "K2") and d.fields.quantity is not None:
            qty.append((d, Decimal(d.fields.quantity)))
    out = []
    out += _compare_names(job, "consignee", names_cons, dictionary)
    out += _compare_names(job, "shipper", names_ship, dictionary)
    # assumption: under 2% is normal re-weighing/pallet difference (real cases in the data are 10%+)
    out += _compare_numbers(job, "gross_weight", gross, Decimal("0.02"), Decimal("1"))
    out += _compare_numbers(job, "packages", packages, Decimal("0"), Decimal("0"))
    out += _compare_numbers(job, "quantity", qty, Decimal("0"), Decimal("0"))
    from ..ingest.parse import container_valid
    from .documents import _lev
    for d in docs:
        if d.doc_type not in ("BL", "PACKING_LIST", "K1", "K2", "DO"):
            continue
        real, unclear = [], []
        for c in set(d.fields.containers) - legacy_containers:
            near = any(_lev(c, k) <= 2 for k in legacy_containers)
            if not container_valid(c) and near:
                continue  # OCR misread of a listed box ("HRDO..." for "HRDU..."): fails the check digit
            (unclear if (not container_valid(c) or _weak(d)) else real).append(c)
        if real:
            out.append(Finding(job, "containers", "mismatch", f"{d.doc_type} lists {sorted(real)} not in the container list", [d.doc_id]))
        if unclear:
            out.append(Finding(job, "containers", "check_original", f"{d.doc_type} shows {sorted(unclear)}, unclear in scan", [d.doc_id]))
    return out
