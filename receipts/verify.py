"""Offline verification of an evidence bundle (no network).

A bundle is a report produced with include_raw=True: the memo, the ledger, the
grounding result, and every raw API response with its SHA-256. Verification checks:

1. each raw response still hashes to its recorded SHA-256 (nothing was edited);
2. each direct receipt points at a raw response with the same hash, and its value
   is re-derived from that response through its JSON pointer + transform;
3. each derived receipt's inputs exist;
4. re-running the grounding gate on the stored memo gives the same published text
   and the same verified/total counts.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

from . import grounding
from .ledger import TRANSFORMS, Ledger, canonical_sha256, resolve


@dataclass
class VerifyResult:
    ok: bool
    raw_checked: int = 0
    receipts_rederived: int = 0
    receipts_derived: int = 0
    problems: list[str] = field(default_factory=list)
    gate: dict = field(default_factory=dict)

    def summary(self) -> str:
        head = "VERIFIED" if self.ok else "FAILED"
        lines = [f"{head}: {self.raw_checked} raw responses hash-checked, "
                 f"{self.receipts_rederived} receipts re-derived from raw data, "
                 f"{self.receipts_derived} derived receipts checked, "
                 f"gate re-run {self.gate.get('numbers_verified')}/{self.gate.get('numbers_total')} "
                 f"({'matches' if self.gate.get('matches') else 'DIFFERS'})"]
        lines += [f"  - {p}" for p in self.problems]
        return "\n".join(lines)


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=0.0)
    return a == b


def verify_bundle(bundle: dict) -> VerifyResult:
    res = VerifyResult(ok=True)
    raw = bundle.get("raw") or {}
    if not raw:
        res.problems.append("bundle has no raw responses (export with --bundle / include_raw)")
    for key, item in raw.items():
        res.raw_checked += 1
        if canonical_sha256(item["body"]) != item["sha256"]:
            res.problems.append(f"raw response {key!r} does not match its recorded SHA-256")

    ledger = Ledger.from_list(bundle["receipts"])
    ids = {r.id for r in ledger.receipts}
    for r in ledger.receipts:
        if r.source == "Derived":
            res.receipts_derived += 1
            missing = [i for i in r.inputs if i not in ids]
            if missing:
                res.problems.append(f"{r.id} derived from missing receipts {missing}")
            continue
        item = raw.get(r.raw_key)
        if item is None:
            res.problems.append(f"{r.id} has no raw response {r.raw_key!r}")
            continue
        if r.response_sha256 != item["sha256"]:
            res.problems.append(f"{r.id} hash differs from raw response {r.raw_key!r}")
        try:
            again = TRANSFORMS[r.transform](resolve(item["body"], r.pointer))
        except (KeyError, IndexError, TypeError, ValueError) as e:
            res.problems.append(f"{r.id} pointer {r.pointer} failed: {e}")
            continue
        if not _same(again, r.value):
            res.problems.append(f"{r.id} value {r.value!r} != re-derived {again!r}")
        else:
            res.receipts_rederived += 1

    gate = grounding.check(bundle["memo_raw"], ledger)
    stored = bundle["grounding"]
    res.gate = {
        "numbers_verified": gate.numbers_verified, "numbers_total": gate.numbers_total,
        "matches": (gate.published == stored["published"]
                    and gate.numbers_verified == stored["numbers_verified"]
                    and gate.numbers_total == stored["numbers_total"]),
    }
    if not res.gate["matches"]:
        res.problems.append("re-running the grounding gate does not reproduce the stored result")
    res.ok = not res.problems
    return res


def verify_file(path: str) -> VerifyResult:
    with open(path, encoding="utf-8") as fh:
        return verify_bundle(json.load(fh))
