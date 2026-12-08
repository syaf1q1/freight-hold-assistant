"""The masked view of a shipment: the only shipment data the cloud model, the search index and logs
ever receive. Data minimisation: only fields needed to explain a hold or a charge are included.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from ..ingest.link import Dataset, Shipment
from ..ingest.parse import read_text
from .gateway import PrivacyGateway


def masked_shipment(s: Shipment, gw: PrivacyGateway, parties: dict, use_local_model: bool = True) -> dict:
    j = s.job
    party = parties.get(s.customer_party_id or "", {})
    customer = gw.vault.token_for("PARTY", party["NAME"]) if party.get("NAME") else gw.mask_text(j.customer_name, False).text
    return {
        "job": j.job, "direction": j.direction, "status": j.status, "customer": customer,
        "customer_party_id": s.customer_party_id,  # internal id, not personal data on its own
        "bl": j.bl, "carrier": j.carrier_code, "vessel": j.vessel,
        "eta_etd": str(j.eta_etd) if j.eta_etd else None, "src": j.src,
        "containers": [{
            "container": c.container, "size": c.size, "type": c.type,
            "discharged": str(c.discharged) if c.discharged else None,
            "gate_out": str(c.gate_out) if c.gate_out else None,
            "gate_in": str(c.gate_in) if c.gate_in else None,
            "empty_return": str(c.empty_return) if c.empty_return else None, "src": c.src,
        } for c in s.containers],
        "charges": [{
            "code": c.code, "description": c.description, "currency": c.currency, "amount": str(c.amount),
            "days": c.days, "invoice": c.invoice, "posted": str(c.posted) if c.posted else None, "src": c.src,
        } for c in s.charges],
        "customs": None if not s.customs else {
            "form_type": s.customs.form_type, "form_no": s.customs.form_no, "status": s.customs.status,
            "submitted": str(s.customs.submitted) if s.customs.submitted else None,
            "approved": str(s.customs.approved) if s.customs.approved else None,
            "hs_code": s.customs.hs_code, "duty_myr": str(s.customs.duty_myr) if s.customs.duty_myr is not None else None,
            "src": s.customs.src,
        },
        "permit_needed": s.hs_permit_needed,
        "permits": [{"type": p.permit_type, "status": p.status,
                     "applied": str(p.applied) if p.applied else None,
                     "approved": str(p.approved) if p.approved else None, "src": p.src} for p in s.permits],
        "tracker": [{
            "status": r.status,
            "remarks": gw.mask_text(r.remarks, use_local_model).text if r.remarks else "",
            "pic": gw.vault.token_for("PERSON", r.pic) if r.pic else None,
            "eta_etd": str(r.eta_etd) if r.eta_etd else None,
            "cutoff": str(r.cutoff) if r.cutoff else None, "src": r.src,
            # customer contact column is dropped: not needed to explain a hold
        } for r in s.tracker],
    }


def read_telegram_contacts(company_dir: Path) -> list[dict]:
    path = company_dir / "telegram_contacts.csv"
    return list(csv.DictReader(io.StringIO(read_text(path)))) if path.exists() else []


def masked_dataset(ds: Dataset, gw: PrivacyGateway, use_local_model: bool = True) -> dict[str, dict]:
    return {j: masked_shipment(s, gw, ds.parties, use_local_model) for j, s in ds.shipments.items()}
