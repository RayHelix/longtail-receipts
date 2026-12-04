"""Gather evidence for one Solana token into a Ledger. No interpretation here."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from .http import FetchError
from .ledger import Ledger, Receipt
from .sources import CoinGecko, SolanaRPC

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VjQzjMiAhNYXo2hJSWGq8dhsQ5f5"


@dataclass
class Evidence:
    mint: str
    ledger: Ledger = field(default_factory=Ledger)
    r: dict[str, Receipt] = field(default_factory=dict)   # named handles into the ledger
    errors: list[str] = field(default_factory=list)
    coingecko_mode: str = ""

    def put(self, key: str, receipt: Receipt | None) -> Receipt | None:
        if receipt is not None:
            self.r[key] = receipt
        return receipt

    def val(self, key: str):
        rec = self.r.get(key)
        return None if rec is None else rec.value


def _f(x):
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def collect(mint: str, cg: CoinGecko, rpc: SolanaRPC) -> Evidence:
    ev = Evidence(mint=mint, coingecko_mode=cg.mode)
    L = ev.ledger
    oc = cg.onchain_label
    ep_tok = "/onchain/networks/solana/tokens/{address}"

    def add(key, source, endpoint, fld, value, unit, url):
        if value is None:
            return None
        return ev.put(key, L.add(source, endpoint, fld, value, unit, url))

    # --- CoinGecko onchain token ------------------------------------------
    decimals = None
    try:
        data, url = cg.token(mint)
        a = data["data"]["attributes"]
        decimals = a.get("decimals")
        add("name", oc, ep_tok, "name", a.get("name"), "text", url)
        add("symbol", oc, ep_tok, "symbol", a.get("symbol"), "text", url)
        add("price", oc, ep_tok, "price_usd", _f(a.get("price_usd")), "usd", url)
        add("fdv", oc, ep_tok, "fdv_usd", _f(a.get("fdv_usd")), "usd", url)
        add("mcap", oc, ep_tok, "market_cap_usd", _f(a.get("market_cap_usd")), "usd", url)
        add("liquidity", oc, ep_tok, "total_reserve_in_usd", _f(a.get("total_reserve_in_usd")), "usd", url)
        add("volume24", oc, ep_tok, "volume_usd.h24", _f((a.get("volume_usd") or {}).get("h24")), "usd", url)
        add("cg_supply", oc, ep_tok, "normalized_total_supply", _f(a.get("normalized_total_supply")), "tokens", url)
        add("cg_coin_id", oc, ep_tok, "coingecko_coin_id", a.get("coingecko_coin_id"), "text", url)
    except (FetchError, KeyError, TypeError) as e:
        ev.errors.append(f"CoinGecko onchain token: {e}")

    # --- CoinGecko onchain token info (holders, authorities, score) ---------
    ep_info = ep_tok + "/info"
    try:
        data, url = cg.token_info(mint)
        a = data["data"]["attributes"]
        holders = a.get("holders") or {}
        dist = holders.get("distribution_percentage") or {}
        add("holders", oc, ep_info, "holders.count", holders.get("count"), "count", url)
        add("top10_cg", oc, ep_info, "holders.distribution_percentage.top_10", _f(dist.get("top_10")), "pct", url)
        add("cg_mint_auth", oc, ep_info, "mint_authority", a.get("mint_authority"), "text", url)
        add("cg_freeze_auth", oc, ep_info, "freeze_authority", a.get("freeze_authority"), "text", url)
        add("gt_score", oc, ep_info, "gt_score", _f(a.get("gt_score")), "score", url)
        add("honeypot", oc, ep_info, "is_honeypot", a.get("is_honeypot"), "text", url)
    except (FetchError, KeyError, TypeError) as e:
        ev.errors.append(f"CoinGecko onchain token info: {e}")

    # --- CoinGecko onchain pools (top pool by liquidity) ---------------------
    ep_pools = ep_tok + "/pools"
    try:
        data, url = cg.token_pools(mint)
        pools = data.get("data") or []
        add("pool_count", oc, ep_pools, "len(data) (page 1, max 20)", len(pools), "count", url)
        # Sanity: a single pool cannot hold more liquidity than the token's total across pools.
        # Pools that claim to are excluded as anomalous (often spoofed/mispriced pairs).
        total_liq = ev.val("liquidity")
        if total_liq:
            sane = [p for p in pools if (_f(p["attributes"].get("reserve_in_usd")) or 0.0) <= 1.05 * total_liq]
            anomalous = len(pools) - len(sane)
            add("anomalous_pools", oc, ep_pools, "count(pool.reserve_in_usd > 1.05 * token.total_reserve_in_usd)",
                anomalous, "count", url)
            if anomalous:
                worst = max(pools, key=lambda p: _f(p["attributes"].get("reserve_in_usd")) or 0.0)
                add("anomalous_pool_name", oc, ep_pools, "largest anomalous pool name",
                    worst["attributes"].get("name"), "text", url)
            pools = sane
        if pools:
            top = max(pools, key=lambda p: _f(p["attributes"].get("reserve_in_usd")) or 0.0)
            pa = top["attributes"]
            is_base = top["relationships"]["base_token"]["data"]["id"].endswith(mint)
            price_field = "base_token_price_usd" if is_base else "quote_token_price_usd"
            add("pool_name", oc, ep_pools, "top_pool.name", pa.get("name"), "text", url)
            add("pool_dex", oc, ep_pools, "top_pool.relationships.dex.id",
                top["relationships"]["dex"]["data"]["id"], "text", url)
            add("pool_liquidity", oc, ep_pools, "top_pool.reserve_in_usd", _f(pa.get("reserve_in_usd")), "usd", url)
            add("pool_price", oc, ep_pools, f"top_pool.{price_field}", _f(pa.get(price_field)), "usd", url)
            add("pool_volume24", oc, ep_pools, "top_pool.volume_usd.h24",
                _f((pa.get("volume_usd") or {}).get("h24")), "usd", url)
            add("pool_change24", oc, ep_pools, "top_pool.price_change_percentage.h24",
                _f((pa.get("price_change_percentage") or {}).get("h24")), "pct", url)
            add("pool_created", oc, ep_pools, "top_pool.pool_created_at", pa.get("pool_created_at"), "text", url)
    except (FetchError, KeyError, TypeError) as e:
        ev.errors.append(f"CoinGecko onchain pools: {e}")

    # --- CoinGecko coin (aggregated market data, if listed) -----------------
    src_c, ep_c = "CoinGecko API", "/coins/solana/contract/{address}"
    try:
        data, url = cg.coin_by_contract(mint)
        md = data.get("market_data") or {}
        add("cg_id", src_c, ep_c, "id", data.get("id"), "text", url)
        add("agg_price", src_c, ep_c, "market_data.current_price.usd", _f((md.get("current_price") or {}).get("usd")), "usd", url)
        add("agg_mcap", src_c, ep_c, "market_data.market_cap.usd", _f((md.get("market_cap") or {}).get("usd")), "usd", url)
        add("agg_volume", src_c, ep_c, "market_data.total_volume.usd", _f((md.get("total_volume") or {}).get("usd")), "usd", url)
        add("chg24", src_c, ep_c, "market_data.price_change_percentage_24h", _f(md.get("price_change_percentage_24h")), "pct", url)
        add("chg7d", src_c, ep_c, "market_data.price_change_percentage_7d", _f(md.get("price_change_percentage_7d")), "pct", url)
        add("chg30d", src_c, ep_c, "market_data.price_change_percentage_30d", _f(md.get("price_change_percentage_30d")), "pct", url)
        cats = [c for c in (data.get("categories") or []) if c]
        if cats:
            add("categories", src_c, ep_c, "categories", ", ".join(cats[:4]), "text", url)
    except (FetchError, KeyError, TypeError) as e:
        ev.errors.append(f"CoinGecko coin (aggregated): {e}")

    # --- Solana RPC: the mint account itself ---------------------------------
    src_s = "Solana RPC"
    try:
        res = rpc.mint_account(mint)
        val = res.get("value")
        if not val:
            ev.errors.append("Solana RPC: mint account not found")
        else:
            info = val["data"]["parsed"]["info"]
            dec = info.get("decimals")
            add("chain_mint_auth", src_s, "getAccountInfo (jsonParsed)", "mintAuthority",
                info.get("mintAuthority") or "none", "text", rpc.public_url)
            add("chain_freeze_auth", src_s, "getAccountInfo (jsonParsed)", "freezeAuthority",
                info.get("freezeAuthority") or "none", "text", rpc.public_url)
            if dec is not None and info.get("supply") is not None:
                add("chain_supply", src_s, "getAccountInfo (jsonParsed)", "supply / 10^decimals",
                    int(info["supply"]) / 10 ** int(dec), "tokens", rpc.public_url)
            owner = val.get("owner")
            program = {TOKEN_PROGRAM: "SPL Token", TOKEN_2022_PROGRAM: "Token-2022"}.get(owner, owner)
            add("token_program", src_s, "getAccountInfo (jsonParsed)", "owner", program, "text", rpc.public_url)
            decimals = decimals if decimals is not None else dec
    except (FetchError, KeyError, TypeError, ValueError) as e:
        ev.errors.append(f"Solana RPC getAccountInfo: {e}")

    # --- Solana RPC: largest token accounts (often rate-limited publicly) ----
    try:
        res = rpc.largest_accounts(mint)
        accts = res.get("value") or []
        top10 = sum(float(a.get("uiAmount") or 0) for a in accts[:10])
        supply = ev.r.get("chain_supply")
        if accts and supply and supply.value:
            raw = ev.put("rpc_top10_tokens", L.add(src_s, "getTokenLargestAccounts", "sum(top 10 uiAmount)",
                                                  top10, "tokens", rpc.public_url))
            L_pct = 100.0 * top10 / float(supply.value)
            ev.put("top10_rpc", L.derive("top-10 token accounts share of supply", L_pct, "pct", [raw, supply],
                                         "100 * top10_tokens / chain_supply"))
    except (FetchError, KeyError, TypeError, ValueError) as e:
        ev.errors.append(f"Solana RPC getTokenLargestAccounts (optional): {e}")

    _derive(ev)
    return ev


def _derive(ev: Evidence) -> None:
    L, r = ev.ledger, ev.r
    if r.get("liquidity") and r.get("fdv") and r["fdv"].value:
        ev.put("liq_to_fdv", L.derive("liquidity / FDV", 100.0 * r["liquidity"].value / r["fdv"].value,
                                      "pct", [r["liquidity"], r["fdv"]], "100 * total_reserve_in_usd / fdv_usd"))
    if r.get("volume24") and r.get("liquidity") and r["liquidity"].value:
        ev.put("vol_to_liq", L.derive("24h volume / liquidity", r["volume24"].value / r["liquidity"].value,
                                      "ratio", [r["volume24"], r["liquidity"]], "volume_usd.h24 / total_reserve_in_usd"))
    if r.get("cg_supply") and r.get("chain_supply") and r["chain_supply"].value:
        diff = 100.0 * abs(r["cg_supply"].value - r["chain_supply"].value) / r["chain_supply"].value
        ev.put("supply_diff", L.derive("supply difference CoinGecko vs chain", diff, "pct",
                                       [r["cg_supply"], r["chain_supply"]],
                                       "100 * |coingecko_supply - chain_supply| / chain_supply"))
    ref = r.get("agg_price") or r.get("price")
    if ref and r.get("pool_price") and ref.value:
        div = 100.0 * abs(r["pool_price"].value - ref.value) / ref.value
        ev.put("price_div", L.derive("top-pool price vs reference price", div, "pct", [r["pool_price"], ref],
                                     "100 * |pool_price - reference_price| / reference_price"))
    if r.get("pool_created"):
        try:
            created = datetime.fromisoformat(str(r["pool_created"].value).replace("Z", "+00:00"))
            age = (datetime.now(timezone.utc) - created).total_seconds() / 86400
            ev.put("pool_age", L.derive("top pool age", age, "days", [r["pool_created"]],
                                        "now - pool_created_at"))
        except ValueError:
            pass
