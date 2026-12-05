"""Memo writers. Both cite receipts; both are verified afterwards by the grounding gate.

* deterministic: template-based, always available, no API key needed.
* claude: optional, uses the Anthropic SDK (RECEIPTS_LLM=on + ANTHROPIC_API_KEY).
"""
from __future__ import annotations

import math

from .checks import Finding, risk_level
from .collect import Evidence, missing_required
from .ledger import Receipt


# ---------------------------------------------------------------- formatting
def fmt_plain(v: float, sig: int = 3) -> str:
    if v == 0:
        return "0"
    mag = math.floor(math.log10(abs(v)))
    decimals = max(0, sig - 1 - mag)
    s = f"{v:,.{decimals}f}"
    return s


def fmt_usd(v: float) -> str:
    a = abs(v)
    for div, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            return f"${fmt_plain(v / div)}{suf}"
    return "$" + fmt_plain(v, 4)


def fmt_pct(v: float) -> str:
    return f"{fmt_plain(v, 3)}%"


def fmt_value(r: Receipt) -> str:
    v = r.numeric
    if r.unit == "usd" and v is not None:
        return fmt_usd(v)
    if r.unit == "pct" and v is not None:
        return fmt_pct(v)
    if r.unit == "count" and v is not None:
        return f"{int(round(v)):,}"
    if r.unit == "ratio" and v is not None:
        return f"{fmt_plain(v)}x"
    if r.unit in {"tokens", "days", "score"} and v is not None:
        return fmt_plain(v, 4 if r.unit == "tokens" else 3)
    return str(r.value)


def cite(*recs: Receipt | None) -> str:
    ids = [r.id for r in recs if r is not None]
    return f" [{', '.join(ids)}]" if ids else ""


# ------------------------------------------------------- deterministic memo
def deterministic_memo(ev: Evidence, findings: list[Finding]) -> str:
    r = ev.r
    lines: list[str] = []
    name = ev.val("name") or ev.mint[:6]
    sym = ev.val("symbol") or ""
    head = f"{name} ({sym})" if sym else str(name)

    if r.get("price"):
        lines.append(f"{head} trades at {fmt_value(r['price'])}{cite(r['price'])}.")
    if r.get("fdv"):
        lines.append(f"Its Solana fully diluted valuation (price times the supply minted on Solana) is "
                     f"{fmt_value(r['fdv'])}{cite(r['fdv'])}.")
    mcap, fdv = r.get("mcap"), r.get("fdv")
    if mcap and fdv and mcap.numeric and fdv.numeric and mcap.numeric > 1.5 * fdv.numeric:
        chains = r.get("chain_count")
        lead = (f"CoinGecko lists the asset on {fmt_value(chains)} chains{cite(chains)} and"
                if chains and chains.numeric and chains.numeric > 1 else "CoinGecko")
        lines.append(f"{lead} reports a market cap of {fmt_value(mcap)}{cite(mcap)}, which covers more than "
                     f"Solana, so it is larger than the Solana-only figure above.")
    if r.get("liquidity"):
        s = (f"CoinGecko tracks {fmt_value(r['liquidity'])} of liquidity in Solana DEX pools"
             f"{cite(r['liquidity'])}")
        if r.get("liq_to_fdv"):
            s += f", which is {fmt_value(r['liq_to_fdv'])} of the Solana FDV{cite(r['liq_to_fdv'])}"
        lines.append(s + ".")
    if r.get("volume24"):
        s = f"Solana DEX volume over 24h was {fmt_value(r['volume24'])}{cite(r['volume24'])}"
        if r.get("vol_to_liq"):
            s += f", or {fmt_value(r['vol_to_liq'])} that liquidity{cite(r['vol_to_liq'])}"
        lines.append(s + ".")
    moves = [(k, lbl) for k, lbl in (("chg24", "24h"), ("chg7d", "7d"), ("chg30d", "30d")) if r.get(k)]
    if moves:
        parts = [f"{fmt_value(r[k])} over {lbl}{cite(r[k])}" for k, lbl in moves]
        lines.append("CoinGecko's aggregated price change across all markets is " + ", ".join(parts) + ".")
    if r.get("holders") or r.get("top10_cg"):
        parts = []
        if r.get("holders"):
            parts.append(f"{fmt_value(r['holders'])} holders{cite(r['holders'])}")
        if r.get("top10_cg"):
            parts.append(f"the top 10 hold {fmt_value(r['top10_cg'])} of supply{cite(r['top10_cg'])}")
        lines.append("Holder data: " + "; ".join(parts) + ".")
    if r.get("chain_mint_auth") or r.get("chain_freeze_auth"):
        def state(k):
            v = str(ev.val(k) or "").lower()
            return "revoked" if v in {"none", ""} else "ACTIVE"
        lines.append(
            f"On the Solana chain, mint authority is {state('chain_mint_auth')} and freeze authority is "
            f"{state('chain_freeze_auth')}{cite(r.get('chain_mint_auth'), r.get('chain_freeze_auth'))}.")
        if "ACTIVE" in (state("chain_mint_auth"), state("chain_freeze_auth")):
            lines.append("Active authorities are administrative permissions: whoever controls them can create new "
                         "tokens or freeze accounts. That is normal for issuer-managed assets such as stablecoins "
                         "and a trust assumption for any other token; it is not by itself evidence of wrongdoing.")
            if r.get("categories"):
                lines.append(f"CoinGecko categories: \"{ev.val('categories')}\"{cite(r['categories'])}.")
    if r.get("cg_mint_auth") and r.get("chain_mint_auth"):
        agree = not any(x.code.endswith("SOURCE_MISMATCH") for x in findings)
        lines.append(("CoinGecko's authority flags agree with the chain"
                      if agree else "CoinGecko's authority flags DISAGREE with the chain; the chain wins")
                     + cite(r.get("cg_mint_auth"), r.get("cg_freeze_auth"), r.get("chain_mint_auth")) + ".")
    if r.get("supply_diff"):
        if r["supply_diff"].value < 0.01:
            lines.append(f"CoinGecko's total supply matches the on-chain supply{cite(r['supply_diff'])}.")
        else:
            lines.append(f"CoinGecko's supply differs from the on-chain supply by "
                         f"{fmt_value(r['supply_diff'])}{cite(r['supply_diff'])}.")
    if r.get("pool_liquidity"):
        s = (f"The deepest pool, \"{ev.val('pool_name')}\" on {ev.val('pool_dex')}, holds "
             f"{fmt_value(r['pool_liquidity'])}{cite(r['pool_liquidity'])}")
        if r.get("pool_age"):
            s += f" and is {fmt_value(r['pool_age'])} days old{cite(r['pool_age'])}"
        lines.append(s + ".")
    if r.get("price_div"):
        lines.append(f"Its price differs from the reference price by {fmt_value(r['price_div'])}"
                     f"{cite(r['price_div'])}.")
    if r.get("anomalous_pools") and r["anomalous_pools"].value:
        lines.append(f"{fmt_value(r['anomalous_pools'])} pool(s) reporting more liquidity than the token's total "
                     f"were excluded as anomalous, including \"{ev.val('anomalous_pool_name')}\""
                     f"{cite(r['anomalous_pools'], r.get('anomalous_pool_name'))}.")

    missing = missing_required(ev.errors)
    level = risk_level(findings, missing)
    flagged = [x for x in findings if x.severity in {"high", "medium"}]
    if flagged:
        lines.append(f"Risk level: {level}. Flags: " + "; ".join(x.title for x in flagged) + ".")
        highs = {x.code for x in findings if x.severity == "high"}
        if level == "HIGH" and highs and highs <= {"MINT_AUTHORITY_ACTIVE", "FREEZE_AUTHORITY_ACTIVE"}:
            lines.append("Here HIGH reflects administrative control over the token (who can mint or freeze), "
                         "not a finding that the token is fraudulent.")
    elif missing:
        lines.append(f"Risk level: {level}. Some data sources were unavailable ("
                     + "; ".join(missing) + "), so the absence of flags is not evidence of low risk.")
    else:
        lines.append(f"Risk level: {level}. No high or medium flags from the checks run.")
    lines.append("Facts only, from the receipts below. Not financial advice.")
    return "\n".join(lines)


# --------------------------------------------------------------- Claude memo
SYSTEM_PROMPT = (
    "You write short, factual due-diligence memos about Solana tokens for a risk-aware reader. "
    "You may only state numbers that appear in the evidence ledger you are given. Copy each number "
    "exactly as its 'display' string and put its receipt id in square brackets right after it, "
    "e.g. 'liquidity of $1.31M [R6]'. Never compute, round differently, estimate or invent numbers. "
    "If a fact is missing from the ledger, say it is unavailable. No investment advice, no price "
    "predictions. Plain text, 6-10 sentences, no headings or markdown."
)


def ledger_prompt(ev: Evidence, findings: list[Finding]) -> str:
    rows = []
    for rec in ev.ledger.receipts:
        rows.append(f"{rec.id} | {rec.source} | {rec.field} | display: {fmt_value(rec)} | unit: {rec.unit}")
    flags = "\n".join(f"- [{x.severity}] {x.title} (receipts: {', '.join(x.receipts) or 'none'})"
                      for x in findings)
    return (f"Token mint: {ev.mint}\n\nEVIDENCE LEDGER\n" + "\n".join(rows) +
            f"\n\nDETERMINISTIC CHECK RESULTS (risk level "
            f"{risk_level(findings, missing_required(ev.errors))})\n{flags}\n"
            + (f"UNAVAILABLE SOURCES: {'; '.join(missing_required(ev.errors))}. Say so; do not imply low risk.\n"
               if missing_required(ev.errors) else "") + "\n"
            "Write the memo now. Lead with what a cautious reader most needs to know.")


def claude_memo(ev: Evidence, findings: list[Finding], model: str) -> str:
    import anthropic  # optional dependency

    client = anthropic.Anthropic()
    response = client.beta.messages.create(
        model=model,
        max_tokens=4000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "medium"},
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": ledger_prompt(ev, findings)}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("model declined to write the memo")
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    if not text:
        raise RuntimeError(f"empty memo (stop_reason={response.stop_reason})")
    return text
