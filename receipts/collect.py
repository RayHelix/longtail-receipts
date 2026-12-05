"""Gather evidence for one Solana token into a Ledger. No interpretation here.

1. Fetch all sources concurrently; keep every raw response with its SHA-256.
2. Parse: each receipt is read from a raw response through a JSON pointer, so the
   value can be re-derived offline from the evidence bundle (receipts/verify.py).
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import Lock
from datetime import datetime, timezone
from typing import Any, Callable

from .http import FetchError
from .ledger import TRANSFORMS, Ledger, Receipt, canonical_sha256, resolve
from .sources import CoinGecko, SolanaRPC


@dataclass
class Evidence:
    mint: str
    ledger: Ledger = field(default_factory=Ledger)
    r: dict[str, Receipt] = field(default_factory=dict)   # named handles into the ledger
    raw: dict[str, dict] = field(default_factory=dict)    # raw_key -> {url, sha256, fetched_at, body}
    errors: list[str] = field(default_factory=list)
    coingecko_mode: str = ""

    def put(self, key: str, receipt: Receipt | None) -> Receipt | None:
        if receipt is not None:
            receipt.key = key
            self.r[key] = receipt
        return receipt

    def val(self, key: str):
        rec = self.r.get(key)
        return None if rec is None else rec.value


def missing_required(errors: list[str]) -> list[str]:
    """Required sources that failed (optional calls and 'not listed' 404s don't count)."""
    return [e.split(":")[0] for e in errors if "(optional)" not in e and " 404 " not in f" {e} "]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Short-lived cache of raw evidence (per mint + source). Repeated reports within the TTL
# reuse the same hashed responses and keep their original fetch time, which keeps public
# rate limits happy and makes repeated runs consistent.
_RAW_CACHE: dict[tuple[str, str, str], tuple[float, dict]] = {}
_RAW_LOCK = Lock()


def _cached(mode: str, mint: str, key: str, ttl: float) -> dict | None:
    if ttl <= 0:
        return None
    with _RAW_LOCK:
        hit = _RAW_CACHE.get((mode, mint, key))
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    return None


def _store(mode: str, mint: str, key: str, item: dict, ttl: float) -> None:
    if ttl > 0:
        with _RAW_LOCK:
            _RAW_CACHE[(mode, mint, key)] = (time.monotonic(), item)


def _fetch_all(mint: str, cg: CoinGecko, rpc: SolanaRPC, ev: Evidence) -> None:
    jobs: dict[str, tuple[str, Callable[[], tuple[Any, str]]]] = {
        "cg_token": ("CoinGecko onchain token", lambda: cg.token(mint)),
        "cg_info": ("CoinGecko onchain token info", lambda: cg.token_info(mint)),
        "cg_pools": ("CoinGecko onchain pools", lambda: cg.token_pools(mint)),
        "cg_coin": ("CoinGecko coin (aggregated)", lambda: cg.coin_by_contract(mint)),
        "rpc_mint": ("Solana RPC getAccountInfo", lambda: (rpc.mint_account(mint), rpc.public_url)),
        "rpc_largest": ("Solana RPC getTokenLargestAccounts (optional)",
                        lambda: (rpc.largest_accounts(mint), rpc.public_url)),
    }
    ttl = cg.s.cache_ttl
    todo = {}
    for key, job in jobs.items():
        hit = _cached(cg.mode, mint, key, ttl)
        if hit is not None:
            ev.raw[key] = hit
        else:
            todo[key] = job
    if not todo:
        return
    with ThreadPoolExecutor(max_workers=len(todo)) as pool:
        futures = {k: pool.submit(fn) for k, (_, fn) in todo.items()}
        for key, fut in futures.items():
            label = todo[key][0]
            try:
                body, url = fut.result()
                item = {"url": url, "fetched_at": _now(), "sha256": canonical_sha256(body), "body": body}
                ev.raw[key] = item
                _store(cg.mode, mint, key, item, ttl)
            except (FetchError, KeyError, TypeError, ValueError) as e:
                ev.errors.append(f"{label}: {e}")


def collect(mint: str, cg: CoinGecko, rpc: SolanaRPC) -> Evidence:
    ev = Evidence(mint=mint, coingecko_mode=cg.mode)
    L = ev.ledger
    _fetch_all(mint, cg, rpc, ev)
    oc = cg.onchain_label
    ep_tok = "/onchain/networks/solana/tokens/{address}"

    def take(key: str, raw_key: str, source: str, endpoint: str, pointer: str, unit: str,
             transform: str = "float", label: str | None = None) -> Receipt | None:
        raw = ev.raw.get(raw_key)
        if raw is None:
            return None
        try:
            value = TRANSFORMS[transform](resolve(raw["body"], pointer))
        except (KeyError, IndexError, TypeError, ValueError):
            return None
        if value is None:
            return None
        return ev.put(key, L.add(source, endpoint, label or pointer, value, unit, raw["url"],
                                 fetched_at=raw["fetched_at"], raw_key=raw_key, pointer=pointer,
                                 transform=transform, response_sha256=raw["sha256"]))

    # --- CoinGecko onchain token ------------------------------------------
    a = "/data/attributes/"
    take("name", "cg_token", oc, ep_tok, a + "name", "text", "str")
    take("symbol", "cg_token", oc, ep_tok, a + "symbol", "text", "str")
    take("price", "cg_token", oc, ep_tok, a + "price_usd", "usd")
    take("fdv", "cg_token", oc, ep_tok, a + "fdv_usd", "usd")
    take("mcap", "cg_token", oc, ep_tok, a + "market_cap_usd", "usd")
    take("liquidity", "cg_token", oc, ep_tok, a + "total_reserve_in_usd", "usd")
    take("volume24", "cg_token", oc, ep_tok, a + "volume_usd/h24", "usd")
    take("cg_supply", "cg_token", oc, ep_tok, a + "normalized_total_supply", "tokens")
    take("cg_coin_id", "cg_token", oc, ep_tok, a + "coingecko_coin_id", "text", "str")

    # --- CoinGecko onchain token info -------------------------------------
    ep_info = ep_tok + "/info"
    take("holders", "cg_info", oc, ep_info, a + "holders/count", "count", "int")
    take("top10_cg", "cg_info", oc, ep_info, a + "holders/distribution_percentage/top_10", "pct")
    take("cg_mint_auth", "cg_info", oc, ep_info, a + "mint_authority", "text", "str")
    take("cg_freeze_auth", "cg_info", oc, ep_info, a + "freeze_authority", "text", "str")
    take("gt_score", "cg_info", oc, ep_info, a + "gt_score", "score")
    take("honeypot", "cg_info", oc, ep_info, a + "is_honeypot", "text", "str")

    # --- CoinGecko onchain pools: sanity-filter, then the deepest real pool --
    ep_pools = ep_tok + "/pools"
    pools_raw = ev.raw.get("cg_pools")
    if pools_raw:
        pools = list(enumerate(pools_raw["body"].get("data") or []))
        ev.put("pool_count", L.derive("pools returned (page 1, max 20)", len(pools), "count", [],
                                      "len(data)", raw_key="cg_pools", calc="pool_count"))

        def reserve(p):
            try:
                return float(p[1]["attributes"].get("reserve_in_usd") or 0.0)
            except (TypeError, ValueError):
                return 0.0

        total = ev.r.get("liquidity")
        if total is not None:
            sane = [p for p in pools if reserve(p) <= 1.05 * total.value]
            anomalous = len(pools) - len(sane)
            ev.put("anomalous_pools", L.derive(
                "pools claiming more liquidity than the token's total", anomalous, "count", [total],
                "count(pool.reserve_in_usd > 1.05 * total_reserve_in_usd)", raw_key="cg_pools",
                calc="anomalous_pools"))
            if anomalous:
                worst_i = max(pools, key=reserve)[0]
                take("anomalous_pool_name", "cg_pools", oc, ep_pools, f"/data/{worst_i}/attributes/name",
                     "text", "str", "largest anomalous pool name")
            pools = sane
        if pools:
            i, top = max(pools, key=reserve)
            is_base = top["relationships"]["base_token"]["data"]["id"].endswith(mint)
            pf = "base_token_price_usd" if is_base else "quote_token_price_usd"
            p = f"/data/{i}/"
            take("pool_name", "cg_pools", oc, ep_pools, p + "attributes/name", "text", "str", "top_pool.name")
            take("pool_dex", "cg_pools", oc, ep_pools, p + "relationships/dex/data/id", "text", "str", "top_pool.dex")
            take("pool_liquidity", "cg_pools", oc, ep_pools, p + "attributes/reserve_in_usd", "usd",
                 label="top_pool.reserve_in_usd")
            take("pool_price", "cg_pools", oc, ep_pools, p + f"attributes/{pf}", "usd", label=f"top_pool.{pf}")
            take("pool_volume24", "cg_pools", oc, ep_pools, p + "attributes/volume_usd/h24", "usd",
                 label="top_pool.volume_usd.h24")
            take("pool_change24", "cg_pools", oc, ep_pools, p + "attributes/price_change_percentage/h24", "pct",
                 label="top_pool.price_change_percentage.h24")
            take("pool_created", "cg_pools", oc, ep_pools, p + "attributes/pool_created_at", "text", "str",
                 "top_pool.pool_created_at")

    # --- CoinGecko coin (aggregated market data, if listed) -----------------
    src_c, ep_c, m = "CoinGecko API", "/coins/solana/contract/{address}", "/market_data/"
    take("cg_id", "cg_coin", src_c, ep_c, "/id", "text", "str")
    take("agg_price", "cg_coin", src_c, ep_c, m + "current_price/usd", "usd")
    take("agg_mcap", "cg_coin", src_c, ep_c, m + "market_cap/usd", "usd")
    take("agg_volume", "cg_coin", src_c, ep_c, m + "total_volume/usd", "usd")
    take("chg24", "cg_coin", src_c, ep_c, m + "price_change_percentage_24h", "pct")
    take("chg7d", "cg_coin", src_c, ep_c, m + "price_change_percentage_7d", "pct")
    take("chg30d", "cg_coin", src_c, ep_c, m + "price_change_percentage_30d", "pct")
    take("categories", "cg_coin", src_c, ep_c, "/categories", "text", "categories")
    take("chain_count", "cg_coin", src_c, ep_c, "/platforms", "count", "count_keys",
         "number of chains CoinGecko lists for the asset")

    # --- Solana RPC: the mint account ----------------------------------------
    src_s, ep_s, info = "Solana RPC", "getAccountInfo (jsonParsed)", "/result/value/data/parsed/info/"
    if "rpc_mint" in ev.raw and not (ev.raw["rpc_mint"]["body"].get("result") or {}).get("value"):
        ev.errors.append("Solana RPC: mint account not found")
    take("chain_mint_auth", "rpc_mint", src_s, ep_s, info + "mintAuthority", "text", "authority")
    take("chain_freeze_auth", "rpc_mint", src_s, ep_s, info + "freezeAuthority", "text", "authority")
    raw_sup = take("chain_supply_raw", "rpc_mint", src_s, ep_s, info + "supply", "count", "int",
                   "supply (base units)")
    dec = take("chain_decimals", "rpc_mint", src_s, ep_s, info + "decimals", "count", "int", "decimals")
    if raw_sup and dec:
        ev.put("chain_supply", L.derive("on-chain supply (tokens)", raw_sup.value / 10 ** dec.value, "tokens",
                                        [raw_sup, dec], "supply / 10^decimals", calc="scale_decimals"))
    take("token_program", "rpc_mint", src_s, ep_s, "/result/value/owner", "text", "program", "owner program")

    # --- Solana RPC: largest token accounts (optional) -----------------------
    lg = ev.raw.get("rpc_largest")
    if lg and ev.r.get("chain_supply"):
        accts = (lg["body"].get("result") or {}).get("value") or []
        if accts:
            top10 = sum(float(x.get("uiAmount") or 0) for x in accts[:10])
            ev.put("top10_rpc", L.derive("top-10 token accounts share of supply",
                                         100.0 * top10 / float(ev.r["chain_supply"].value), "pct",
                                         [ev.r["chain_supply"]], "100 * sum(top 10 uiAmount) / chain_supply",
                                         raw_key="rpc_largest", calc="top10_rpc"))

    _derive(ev)
    return ev


def _derive(ev: Evidence) -> None:
    L, r = ev.ledger, ev.r
    if r.get("liquidity") and r.get("fdv") and r["fdv"].value:
        ev.put("liq_to_fdv", L.derive("liquidity / FDV", 100.0 * r["liquidity"].value / r["fdv"].value,
                                      "pct", [r["liquidity"], r["fdv"]], "100 * total_reserve_in_usd / fdv_usd",
                                      calc="pct_ratio"))
    if r.get("volume24") and r.get("liquidity") and r["liquidity"].value:
        ev.put("vol_to_liq", L.derive("24h volume / liquidity", r["volume24"].value / r["liquidity"].value,
                                      "ratio", [r["volume24"], r["liquidity"]], "volume_usd.h24 / total_reserve_in_usd",
                                      calc="ratio"))
    if r.get("cg_supply") and r.get("chain_supply") and r["chain_supply"].value:
        diff = 100.0 * abs(r["cg_supply"].value - r["chain_supply"].value) / r["chain_supply"].value
        ev.put("supply_diff", L.derive("supply difference CoinGecko vs chain", diff, "pct",
                                       [r["cg_supply"], r["chain_supply"]],
                                       "100 * |coingecko_supply - chain_supply| / chain_supply", calc="pct_abs_diff"))
    ref = r.get("agg_price") or r.get("price")
    if ref and r.get("pool_price") and ref.value:
        div = 100.0 * abs(r["pool_price"].value - ref.value) / ref.value
        ev.put("price_div", L.derive("top-pool price vs reference price", div, "pct", [r["pool_price"], ref],
                                     "100 * |pool_price - reference_price| / reference_price", calc="pct_abs_diff"))
    if r.get("pool_created"):
        try:
            created = datetime.fromisoformat(str(r["pool_created"].value).replace("Z", "+00:00"))
            as_of = _now()   # one timestamp, stored on the receipt, so the age can be re-computed exactly
            age = (datetime.fromisoformat(as_of) - created).total_seconds() / 86400
            ev.put("pool_age", L.derive("top pool age", age, "days", [r["pool_created"]],
                                        "receipt time - pool_created_at", calc="age_days", fetched_at=as_of))
        except ValueError:
            pass
