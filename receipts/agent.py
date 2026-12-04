"""Orchestrates one report: collect -> check -> write -> verify (grounding gate)."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from . import grounding
from .checks import risk_level, run_checks
from .collect import collect
from .config import Settings, load_settings
from .memo import claude_memo, deterministic_memo
from .sources import CoinGecko, SolanaRPC

MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")   # base58, Solana address length


def valid_mint(mint: str) -> bool:
    return bool(MINT_RE.match(mint or ""))


def gate_test_sentences(ev) -> list[str]:
    """Two deliberately false claims used to demonstrate the gate (clearly labelled in the UI)."""
    liq = ev.r.get("liquidity")
    out = ["[GATE TEST] Holder count is roughly 2,000,000 according to insiders."]   # uncited
    if liq is not None and liq.numeric:
        out.append(f"[GATE TEST] DEX liquidity is ${liq.numeric * 10 / 1e6:,.1f}M [{liq.id}].")  # wrong value
    return out


def run_report(mint: str, settings: Settings | None = None, cg: CoinGecko | None = None,
               rpc: SolanaRPC | None = None, writer: str | None = None,
               gate_test: bool = False, include_raw: bool = False) -> dict:
    s = settings or load_settings()
    if not valid_mint(mint):
        raise ValueError("Not a valid Solana mint address (base58, 32-44 chars).")
    cg = cg or CoinGecko(s)
    rpc = rpc or SolanaRPC(s)

    ev = collect(mint, cg, rpc)
    findings = run_checks(ev, s.thresholds)

    writer = writer or ("claude" if s.llm_enabled else "deterministic")
    notes: list[str] = []
    if writer == "claude":
        try:
            memo_raw = claude_memo(ev, findings, s.llm_model)
        except Exception as e:  # noqa: BLE001 - any LLM failure falls back to the template
            notes.append(f"Claude memo unavailable ({type(e).__name__}: {e}); used deterministic writer.")
            writer, memo_raw = "deterministic", deterministic_memo(ev, findings)
    else:
        memo_raw = deterministic_memo(ev, findings)

    if gate_test:
        memo_raw = memo_raw + "\n" + "\n".join(gate_test_sentences(ev))
        notes.append("Gate test: two deliberately false sentences were injected to demonstrate blocking.")
    report = grounding.check(memo_raw, ev.ledger)
    out = {
        "report_id": uuid.uuid4().hex[:12],
        "mint": mint,
        "name": ev.val("name"),
        "symbol": ev.val("symbol"),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "coingecko_mode": ev.coingecko_mode,
        "risk_level": risk_level(findings),
        "findings": [f.to_dict() for f in findings],
        "memo_writer": writer,
        "memo_raw": memo_raw,
        "grounding": report.to_dict(),
        "receipts": ev.ledger.to_list(),
        "metrics": {k: ev.val(k) for k in ("price", "liquidity", "fdv", "top10_cg", "holders")},
        "errors": ev.errors,
        # Required sources that failed (optional calls and "not listed" 404s don't count).
        "partial_evidence": [e.split(":")[0] for e in ev.errors
                             if "(optional)" not in e and " 404 " not in f" {e} "],
        "notes": notes,
        "raw_sha256": {k: v["sha256"] for k, v in ev.raw.items()},
    }
    if include_raw:
        out["raw"] = ev.raw
    return out
