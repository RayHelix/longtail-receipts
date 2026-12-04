"""Evidence ledger: every value the agent may state is recorded here first."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

# Unit classes used by the grounding gate to avoid coincidental matches.
UNITS = {"usd", "pct", "count", "tokens", "ratio", "days", "score", "text", "bool"}


@dataclass
class Receipt:
    id: str
    source: str            # e.g. "CoinGecko API (onchain)", "Solana RPC", "Derived"
    endpoint: str          # e.g. "/onchain/networks/solana/tokens/{address}/info"
    field: str             # json path or metric name
    value: Any
    unit: str
    fetched_at: str
    url: str = ""          # public URL (never contains a key)
    inputs: list[str] = field(default_factory=list)   # for derived receipts
    formula: str = ""

    @property
    def numeric(self) -> float | None:
        if isinstance(self.value, bool):
            return None
        try:
            return float(self.value)
        except (TypeError, ValueError):
            return None


class Ledger:
    def __init__(self) -> None:
        self.receipts: list[Receipt] = []
        self._by_key: dict[tuple[str, str], Receipt] = {}

    def add(self, source: str, endpoint: str, field_: str, value: Any, unit: str,
            url: str = "", fetched_at: str | None = None) -> Receipt:
        if unit not in UNITS:
            raise ValueError(f"unknown unit {unit!r}")
        r = Receipt(
            id=f"R{len(self.receipts) + 1}", source=source, endpoint=endpoint, field=field_,
            value=value, unit=unit, url=url,
            fetched_at=fetched_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        self.receipts.append(r)
        self._by_key[(source, field_)] = r
        return r

    def derive(self, name: str, value: float, unit: str, inputs: list[Receipt], formula: str) -> Receipt:
        r = self.add("Derived", "computed locally", name, value, unit)
        r.inputs = [i.id for i in inputs]
        r.formula = formula
        return r

    def get(self, rid: str) -> Receipt | None:
        idx = int(rid.lstrip("Rr")) - 1
        return self.receipts[idx] if 0 <= idx < len(self.receipts) else None

    def find(self, source: str, field_: str) -> Receipt | None:
        return self._by_key.get((source, field_))

    def to_list(self) -> list[dict]:
        return [asdict(r) for r in self.receipts]
