"""Data sources: CoinGecko API (market + onchain) and Solana JSON-RPC.

CoinGecko access modes:
  * Pro key (e.g. the hackathon Analyst key): pro-api.coingecko.com, header x-cg-pro-api-key
  * Demo key: api.coingecko.com, header x-cg-demo-api-key
  * No key: public api.coingecko.com for /coins endpoints, and CoinGecko's public
    GeckoTerminal API (api.geckoterminal.com/api/v2) for onchain endpoints, which
    returns the same JSON:API shape as CoinGecko's /onchain endpoints.
"""
from __future__ import annotations

from typing import Any, Callable

from . import http
from .config import Settings

GetFn = Callable[..., Any]
PostFn = Callable[..., Any]


class CoinGecko:
    PRO = "https://pro-api.coingecko.com/api/v3"
    PUBLIC = "https://api.coingecko.com/api/v3"
    GECKOTERMINAL = "https://api.geckoterminal.com/api/v2"

    def __init__(self, settings: Settings, get: GetFn = http.get_json) -> None:
        self.s = settings
        self._get = get
        key = settings.coingecko_api_key
        if key and settings.coingecko_plan == "demo":
            self.base, self.headers, self.mode = self.PUBLIC, {"x-cg-demo-api-key": key}, "demo key"
        elif key:
            self.base, self.headers, self.mode = self.PRO, {"x-cg-pro-api-key": key}, "pro key"
        else:
            self.base, self.headers, self.mode = self.PUBLIC, {}, "public (no key)"

    @property
    def onchain_label(self) -> str:
        return "CoinGecko API (onchain)" if self.headers else "CoinGecko GeckoTerminal API (onchain)"

    def onchain_url(self, path: str) -> str:
        """path like '/networks/solana/tokens/{addr}' -> full URL for the active mode."""
        if self.headers:
            return f"{self.base}/onchain{path}"
        return f"{self.GECKOTERMINAL}{path}"

    def onchain(self, path: str, query: str = "") -> tuple[dict, str]:
        url = self.onchain_url(path) + (f"?{query}" if query else "")
        return self._get(url, headers=self.headers, timeout=self.s.http_timeout), url

    def coins(self, path: str, query: str = "") -> tuple[dict, str]:
        url = f"{self.base}{path}" + (f"?{query}" if query else "")
        return self._get(url, headers=self.headers, timeout=self.s.http_timeout), url

    # convenience wrappers --------------------------------------------------
    def token(self, mint: str):
        return self.onchain(f"/networks/solana/tokens/{mint}")

    def token_info(self, mint: str):
        return self.onchain(f"/networks/solana/tokens/{mint}/info")

    def token_pools(self, mint: str):
        return self.onchain(f"/networks/solana/tokens/{mint}/pools", "page=1")

    def coin_by_contract(self, mint: str):
        return self.coins(f"/coins/solana/contract/{mint}",
                          "localization=false&tickers=false&community_data=false&developer_data=false")


class SolanaRPC:
    def __init__(self, settings: Settings, post: PostFn = http.post_json) -> None:
        self.url = settings.solana_rpc_url
        self._post = post
        self.timeout = settings.http_timeout

    @property
    def public_url(self) -> str:
        # Never expose RPC URLs that may embed API keys (e.g. ?api-key=...)
        return self.url.split("?")[0]

    def raw(self, method: str, params: list, retries: int = 4) -> dict:
        """Full JSON-RPC response (kept as evidence); raises on RPC errors."""
        data = self._post(self.url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                          timeout=self.timeout, retries=retries)
        if "error" in data:
            raise http.FetchError(f"RPC {method}: {data['error'].get('message')}")
        return data

    def call(self, method: str, params: list, retries: int = 4) -> Any:
        return self.raw(method, params, retries)["result"]

    def mint_account(self, mint: str) -> dict:
        return self.raw("getAccountInfo", [mint, {"encoding": "jsonParsed"}])

    def largest_accounts(self, mint: str) -> dict:
        # Optional cross-check; public RPCs often rate-limit it, so fail fast instead of retrying.
        return self.raw("getTokenLargestAccounts", [mint], retries=0)
