"""Offline verification of an evidence bundle (no network).

A bundle is a report produced with include_raw=True: the memo, the ledger, the
grounding result, and every raw API response with its SHA-256. Verification checks:

1. each raw response still hashes to its recorded SHA-256 (nothing was edited);
2. each direct receipt points at a raw response with the same hash, and its value
   is re-derived from that response through its JSON pointer + transform;
3. each derived receipt is re-computed from its inputs (and raw data where it needs it)
   and must match its recorded value;
4. re-running the grounding gate on the stored memo gives the same published text
   and the same verified/total counts.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime

from . import grounding
from .checks import risk_level, run_checks
from .collect import Evidence, missing_required
from .config import Thresholds
from .ledger import TRANSFORMS, Ledger, canonical_sha256, resolve

SCOPE_NOTE = ("Scope: this proves the bundle is internally consistent (hashes, values, calculations, findings "
              "and memo all agree). It cannot prove the raw responses came from CoinGecko or Solana: re-fetch "
              "the recorded URLs to compare against the live sources.")


@dataclass
class VerifyResult:
    ok: bool
    raw_checked: int = 0
    receipts_rederived: int = 0
    receipts_derived: int = 0
    derived_recomputed: int = 0
    findings_match: bool = False
    problems: list[str] = field(default_factory=list)
    gate: dict = field(default_factory=dict)

    def summary(self) -> str:
        head = "VERIFIED" if self.ok else "FAILED"
        lines = [f"{head}: {self.raw_checked} raw responses hash-checked, "
                 f"{self.receipts_rederived} receipts re-derived from raw data, "
                 f"{self.derived_recomputed}/{self.receipts_derived} derived receipts re-computed, "
                 f"risk findings {'re-computed and match' if self.findings_match else 'DO NOT match'}, "
                 f"gate re-run {self.gate.get('numbers_verified')}/{self.gate.get('numbers_total')} "
                 f"({'matches' if self.gate.get('matches') else 'DIFFERS'})"]
        lines += [f"  - {p}" for p in self.problems]
        lines.append(SCOPE_NOTE)
        return "\n".join(lines)


def _reserve(pool) -> float:
    try:
        return float(pool["attributes"].get("reserve_in_usd") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _recompute(r, inp: list, raw: dict):
    """Re-run a derived receipt's calculation from its inputs and/or raw data."""
    v = [float(x.value) for x in inp if x.numeric is not None]
    body = (raw.get(r.raw_key) or {}).get("body") if r.raw_key else None
    if r.calc == "pct_ratio":
        return 100.0 * v[0] / v[1]
    if r.calc == "ratio":
        return v[0] / v[1]
    if r.calc == "pct_abs_diff":
        return 100.0 * abs(v[0] - v[1]) / v[1]
    if r.calc == "scale_decimals":
        return v[0] / 10 ** int(v[1])
    if r.calc == "age_days":
        created = datetime.fromisoformat(str(inp[0].value).replace("Z", "+00:00"))
        return (datetime.fromisoformat(r.fetched_at) - created).total_seconds() / 86400
    if r.calc == "pool_count":
        return len(body.get("data") or [])
    if r.calc == "anomalous_pools":
        return sum(1 for p in (body.get("data") or []) if _reserve(p) > 1.05 * v[0])
    if r.calc == "top10_rpc":
        accts = (body.get("result") or {}).get("value") or []
        return 100.0 * sum(float(a.get("uiAmount") or 0) for a in accts[:10]) / v[0]
    raise KeyError(f"unknown calc {r.calc!r}")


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
    by_id = {r.id: r for r in ledger.receipts}
    for r in ledger.receipts:
        if r.source == "Derived":
            res.receipts_derived += 1
            missing = [i for i in r.inputs if i not in by_id]
            if missing:
                res.problems.append(f"{r.id} derived from missing receipts {missing}")
                continue
            if not r.calc:
                res.problems.append(f"{r.id} is derived but names no calculation to re-run")
                continue
            if r.raw_key and r.raw_key not in raw:
                res.problems.append(f"{r.id} needs raw response {r.raw_key!r}, which is missing")
                continue
            try:
                again = _recompute(r, [by_id[i] for i in r.inputs], raw)
            except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError) as e:
                res.problems.append(f"{r.id} calculation {r.calc!r} could not be re-run: {e}")
                continue
            if not math.isclose(float(again), float(r.value), rel_tol=1e-9, abs_tol=1e-12):
                res.problems.append(f"{r.id} ({r.field}) = {r.value!r} but re-computes to {again!r}")
            else:
                res.derived_recomputed += 1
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

    # Re-run the deterministic risk checks and the overall risk level from the verified receipts.
    if any(r.key for r in ledger.receipts):
        ev = Evidence(mint=bundle.get("mint", ""), ledger=ledger,
                      r={r.key: r for r in ledger.receipts if r.key},
                      errors=list(bundle.get("errors") or []))
        th = Thresholds(**bundle["thresholds"]) if bundle.get("thresholds") else Thresholds()
        findings = run_checks(ev, th)
        again = sorted((f.code, f.severity) for f in findings)
        stored = sorted((f["code"], f["severity"]) for f in bundle.get("findings") or [])
        level = risk_level(findings, missing_required(ev.errors))
        res.findings_match = again == stored and level == bundle.get("risk_level")
        if again != stored:
            res.problems.append(f"risk findings do not re-compute: stored {stored} vs re-computed {again}")
        if level != bundle.get("risk_level"):
            res.problems.append(f"risk level {bundle.get('risk_level')!r} re-computes to {level!r}")
    else:
        res.problems.append("receipts carry no handles, so risk findings cannot be re-computed (old bundle?)")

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
