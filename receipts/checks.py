"""Deterministic risk checks. Every finding cites the receipts it was computed from."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .collect import Evidence
from .config import Thresholds

SEVERITY_ORDER = {"high": 3, "medium": 2, "low": 1, "info": 0, "ok": -1}


@dataclass
class Finding:
    code: str
    severity: str          # high | medium | low | info | ok
    title: str
    receipts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _ids(ev: Evidence, *keys: str) -> list[str]:
    return [ev.r[k].id for k in keys if k in ev.r]


def _is_active(v) -> bool | None:
    """Normalise authority values: chain gives an address or 'none'; CoinGecko gives 'yes'/'no'."""
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in {"none", "no", "false", "null", ""}:
        return False
    if s in {"unknown"}:
        return None
    return True


def run_checks(ev: Evidence, t: Thresholds) -> list[Finding]:
    f: list[Finding] = []

    # 1. Mint authority: the chain is the source of truth; CoinGecko is cross-checked.
    chain_mint = _is_active(ev.val("chain_mint_auth"))
    if chain_mint is True:
        f.append(Finding("MINT_AUTHORITY_ACTIVE", "high",
                         "Mint authority is active on-chain: an administrator can create new supply "
                         "(an administrative permission, not by itself evidence of wrongdoing)",
                         _ids(ev, "chain_mint_auth")))
    elif chain_mint is False:
        f.append(Finding("MINT_AUTHORITY_REVOKED", "ok", "Mint authority is revoked on-chain",
                         _ids(ev, "chain_mint_auth")))

    chain_freeze = _is_active(ev.val("chain_freeze_auth"))
    if chain_freeze is True:
        f.append(Finding("FREEZE_AUTHORITY_ACTIVE", "high",
                         "Freeze authority is active on-chain: an administrator can freeze holder accounts "
                         "(an administrative permission, not by itself evidence of wrongdoing)",
                         _ids(ev, "chain_freeze_auth")))
    elif chain_freeze is False:
        f.append(Finding("FREEZE_AUTHORITY_REVOKED", "ok", "Freeze authority is revoked on-chain",
                         _ids(ev, "chain_freeze_auth")))

    for key_cg, key_chain, label in (("cg_mint_auth", "chain_mint_auth", "mint"),
                                     ("cg_freeze_auth", "chain_freeze_auth", "freeze")):
        cg_v, ch_v = _is_active(ev.val(key_cg)), _is_active(ev.val(key_chain))
        if cg_v is not None and ch_v is not None and cg_v != ch_v:
            f.append(Finding(f"{label.upper()}_AUTHORITY_SOURCE_MISMATCH", "medium",
                             f"CoinGecko and the Solana chain disagree on the {label} authority; trust the chain",
                             _ids(ev, key_cg, key_chain)))

    # 2. Holder concentration (CoinGecko holders data; RPC as optional cross-check)
    top10 = ev.val("top10_cg")
    if top10 is not None:
        if top10 >= t.top10_high_pct:
            f.append(Finding("HOLDERS_CONCENTRATED", "high", "Top-10 holders control most of the supply",
                             _ids(ev, "top10_cg")))
        elif top10 >= t.top10_warn_pct:
            f.append(Finding("HOLDERS_CONCENTRATED", "medium", "Top-10 holders control over half of the supply",
                             _ids(ev, "top10_cg")))

    # 3. Liquidity depth
    liq = ev.val("liquidity")
    if liq is not None and liq < t.min_liquidity_usd:
        f.append(Finding("LIQUIDITY_THIN", "high", "Total DEX liquidity is thin for exits",
                         _ids(ev, "liquidity")))
    ltf = ev.val("liq_to_fdv")
    if ltf is not None and ltf < t.min_liquidity_to_fdv_pct:
        listed = ev.val("cg_id") is not None
        f.append(Finding("LIQUIDITY_SHALLOW_VS_VALUATION", "low" if listed else "medium",
                         "On-chain DEX liquidity is very small relative to fully diluted valuation"
                         + (" (centralised-exchange liquidity is not included)" if listed else ""),
                         _ids(ev, "liq_to_fdv")))
    anom = ev.val("anomalous_pools")
    if anom:
        f.append(Finding("POOL_LIQUIDITY_ANOMALY", "low",
                         "Some pools claim more liquidity than the token has in total; they were excluded "
                         "as likely spoofed or mispriced",
                         _ids(ev, "anomalous_pools", "anomalous_pool_name")))

    # 4. Cross-source consistency
    sd = ev.val("supply_diff")
    if sd is not None and sd > t.supply_mismatch_pct:
        f.append(Finding("SUPPLY_MISMATCH", "medium",
                         "CoinGecko's total supply differs from the on-chain supply",
                         _ids(ev, "supply_diff")))
    pdv = ev.val("price_div")
    if pdv is not None and pdv > t.price_divergence_pct:
        f.append(Finding("PRICE_DIVERGENCE", "medium",
                         "The deepest pool's price diverges from the reference price",
                         _ids(ev, "price_div")))

    # 5. Activity / age
    vtl = ev.val("vol_to_liq")
    if vtl is not None and vtl > t.volume_to_liquidity_warn:
        f.append(Finding("VOLUME_HIGH_VS_LIQUIDITY", "low",
                         "24h volume is many times the available liquidity (possible churn or wash trading)",
                         _ids(ev, "vol_to_liq")))
    age = ev.val("pool_age")
    if age is not None and age < t.new_pool_days:
        f.append(Finding("NEW_TOP_POOL", "medium", "The deepest pool was created very recently",
                         _ids(ev, "pool_age")))

    if str(ev.val("honeypot") or "").lower() == "yes":
        f.append(Finding("HONEYPOT_FLAG", "high", "CoinGecko flags this token as a honeypot",
                         _ids(ev, "honeypot")))
    if ev.val("token_program") == "Token-2022":
        f.append(Finding("TOKEN_2022", "info",
                         "Token-2022 program: extensions (e.g. transfer fees) may apply; review them",
                         _ids(ev, "token_program")))
    if ev.val("cg_id") is None:
        f.append(Finding("NOT_LISTED_AGGREGATED", "info",
                         "No aggregated CoinGecko market listing; only DEX data is available", []))

    f.sort(key=lambda x: -SEVERITY_ORDER[x.severity])
    return f


def risk_level(findings: list[Finding], missing: list[str] | None = None) -> str:
    """HIGH wins regardless; otherwise missing required evidence means we can't call it low."""
    sev = [x.severity for x in findings]
    if "high" in sev:
        return "HIGH"
    if missing:
        return "INCOMPLETE"
    if sev.count("medium") >= 2:
        return "ELEVATED"
    if "medium" in sev:
        return "MODERATE"
    return "LOW"
