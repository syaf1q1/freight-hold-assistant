"""Reference tables: carrier free time and D&D tariff, HS codes and permits, terminals."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from .parse import read_text


@dataclass
class TariffTier:
    up_to_days: int | None  # days in this tier after free time; None = "thereafter"
    rate_20: Decimal
    rate_40: Decimal


@dataclass
class CarrierTariff:
    carrier_code: str
    carrier: str
    import_free_days: int  # combined demurrage + detention
    export_free_days: int  # empty detention
    valid_from: date
    tiers: list[TariffTier] = field(default_factory=list)
    src: str = ""


@dataclass
class StorageRule:
    free_days: int
    rate_20: Decimal
    rate_40: Decimal
    src: str


@dataclass
class Reference:
    tariffs: dict[str, CarrierTariff]
    storage: StorageRule | None
    hs_codes: dict[str, dict]
    terminals: dict[str, str]


def read_tariffs(path: Path) -> tuple[dict[str, CarrierTariff], StorageRule | None]:
    text = read_text(path)
    tariffs: dict[str, CarrierTariff] = {}
    storage = None
    lines = text.splitlines()
    reader = csv.DictReader(io.StringIO(text))
    for n, row in enumerate(reader, start=2):
        code = (row.get("carrier_code") or "").strip()
        if not code or not row.get("carrier"):
            continue  # blank line or the free-text storage note under the table
        t = tariffs.setdefault(code, CarrierTariff(
            carrier_code=code, carrier=row["carrier"].strip(),
            import_free_days=int(row["import_combined_free_days"]),
            export_free_days=int(row["export_empty_detention_free_days"]),
            valid_from=date.fromisoformat(row["valid_from"].strip()), src=f"{path.name}:line {n}",
        ))
        tier = row["tier_days"].strip().lower()
        t.tiers.append(TariffTier(
            up_to_days=None if tier == "thereafter" else int(tier),
            rate_20=Decimal(row["rate_20ft_RM_per_day"]), rate_40=Decimal(row["rate_40ft_RM_per_day"]),
        ))
    for n, line in enumerate(lines, start=1):
        m = re.search(r"storage.*?after (\d+) free days.*?20ft RM(\d+(?:\.\d+)?)/day.*?40ft RM(\d+(?:\.\d+)?)/day", line, re.I)
        if m:
            storage = StorageRule(int(m[1]), Decimal(m[2]), Decimal(m[3]), f"{path.name}:line {n}")
    return tariffs, storage


def read_reference(exports_dir: Path) -> Reference:
    tariffs, storage = read_tariffs(exports_dir / "REF_carrier_free_time_and_tariff.csv")
    hs = {}
    for row in csv.DictReader(io.StringIO(read_text(exports_dir / "REF_hs_codes_and_permits.csv"))):
        hs[row["hs_code"].strip()] = {
            "description": row["description"].strip(),
            "direction": row["direction"].strip(),
            "permit": (row.get("permit_or_approval_needed") or "").strip() or None,
        }
    terminals = {r["code"].strip(): r["terminal"].strip()
                 for r in csv.DictReader(io.StringIO(read_text(exports_dir / "REF_terminals.csv")))}
    return Reference(tariffs, storage, hs, terminals)
