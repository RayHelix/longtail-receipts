"""Evidence ledger: every value the agent may state is recorded here first.

Direct receipts carry provenance: the SHA-256 of the exact API response they came
from and a JSON pointer into it, so anyone holding the evidence bundle can re-derive
the value offline (see receipts/verify.py). Derived receipts carry formula + inputs.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any

UNITS = {"usd", "pct", "count", "tokens", "ratio", "days", "score", "text", "bool"}

SPL_PROGRAMS = {
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA": "SPL Token",
    "TokenzQdBNbLqP5VjQzjMiAhNYXo2hJSWGq8dhsQ5f5": "Token-2022",
}


def canonical_sha256(body: Any) -> str:
    blob = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def resolve(body: Any, pointer: str) -> Any:
    """Minimal RFC 6901 JSON pointer."""
    cur = body
    for part in pointer.lstrip("/").split("/") if pointer else []:
        part = part.replace("~1", "/").replace("~0", "~")
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    return cur


def _authority(v):
    return v if v else "none"


def _categories(v):
    return ", ".join([c for c in (v or []) if c][:4]) or None


TRANSFORMS = {
    "float": lambda v: None if v is None else float(v),
    "int": lambda v: None if v is None else int(v),
    "str": lambda v: v,
    "authority": _authority,
    "program": lambda v: SPL_PROGRAMS.get(v, v),
    "categories": _categories,
    "count_keys": lambda v: len([k for k, x in (v or {}).items() if k]) if isinstance(v, dict) else None,
}


@dataclass
class Receipt:
    id: str
    source: str            # e.g. "CoinGecko API (onchain)", "Solana RPC", "Derived"
    endpoint: str          # e.g. "/onchain/networks/solana/tokens/{address}/info"
    field: str             # human-readable field / metric name
    value: Any
    unit: str
    fetched_at: str
    url: str = ""          # public URL (never contains a key)
    inputs: list[str] = field(default_factory=list)   # derived receipts
    formula: str = ""
    raw_key: str = ""      # which raw response in the evidence bundle
    pointer: str = ""      # JSON pointer into that response
    transform: str = ""    # TRANSFORMS key applied to the pointed value
    response_sha256: str = ""
    calc: str = ""         # derived receipts: name of the calculation verify.py re-runs
    key: str = ""          # the agent's handle for this fact (used to re-run the risk checks)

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

    def _next_id(self) -> str:
        return f"R{len(self.receipts) + 1}"

    def add(self, source: str, endpoint: str, field_: str, value: Any, unit: str,
            url: str = "", fetched_at: str | None = None, **prov) -> Receipt:
        if unit not in UNITS:
            raise ValueError(f"unknown unit {unit!r}")
        r = Receipt(id=self._next_id(), source=source, endpoint=endpoint, field=field_, value=value,
                    unit=unit, url=url,
                    fetched_at=fetched_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    **prov)
        self.receipts.append(r)
        return r

    def derive(self, name: str, value: float, unit: str, inputs: list[Receipt], formula: str,
               raw_key: str = "", calc: str = "", fetched_at: str | None = None) -> Receipt:
        r = self.add("Derived", "computed locally", name, value, unit, raw_key=raw_key, calc=calc,
                     fetched_at=fetched_at)
        r.inputs = [i.id for i in inputs]
        r.formula = formula
        return r

    def get(self, rid: str) -> Receipt | None:
        try:
            idx = int(rid.lstrip("Rr")) - 1
        except ValueError:
            return None
        return self.receipts[idx] if 0 <= idx < len(self.receipts) else None

    def to_list(self) -> list[dict]:
        return [asdict(r) for r in self.receipts]

    @classmethod
    def from_list(cls, items: list[dict]) -> "Ledger":
        names = {f.name for f in fields(Receipt)}
        led = cls()
        led.receipts = [Receipt(**{k: v for k, v in d.items() if k in names}) for d in items]
        return led
