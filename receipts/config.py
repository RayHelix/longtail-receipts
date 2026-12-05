"""Runtime configuration, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def load_dotenv(path: str = ".env") -> None:
    """Public alias: load .env before reading any setting (including the signing key)."""
    _load_dotenv(path)


def _load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader (no dependency). Existing env vars win."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Thresholds:
    top10_warn_pct: float = 50.0
    top10_high_pct: float = 80.0
    min_liquidity_usd: float = 50_000.0
    min_liquidity_to_fdv_pct: float = 0.5
    supply_mismatch_pct: float = 1.0
    price_divergence_pct: float = 3.0
    volume_to_liquidity_warn: float = 5.0
    new_pool_days: float = 7.0
    # watch-mode alert triggers
    alert_price_move_pct: float = 10.0
    alert_liquidity_drop_pct: float = 25.0


@dataclass(frozen=True)
class Settings:
    coingecko_api_key: str = ""
    coingecko_plan: str = "pro"          # "pro" (Analyst/Lite/...) or "demo"
    solana_rpc_url: str = "https://api.mainnet-beta.solana.com"
    llm_enabled: bool = False
    llm_model: str = "claude-opus-5-5"
    alert_webhook_url: str = ""
    state_dir: str = ".receipts_state"
    http_timeout: float = 30.0
    cache_ttl: float = 90.0              # seconds to reuse raw evidence for the same token (0 = off)
    thresholds: Thresholds = field(default_factory=Thresholds)


def load_settings() -> Settings:
    _load_dotenv()
    key = os.getenv("COINGECKO_API_KEY", "").strip()
    return Settings(
        coingecko_api_key=key,
        coingecko_plan=os.getenv("COINGECKO_API_PLAN", "pro").strip().lower() or "pro",
        solana_rpc_url=os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com").strip(),
        llm_enabled=os.getenv("RECEIPTS_LLM", "off").strip().lower() in {"1", "on", "true", "claude"},
        llm_model=os.getenv("RECEIPTS_LLM_MODEL", "claude-opus-5-5").strip(),
        alert_webhook_url=os.getenv("ALERT_WEBHOOK_URL", "").strip(),
        state_dir=os.getenv("RECEIPTS_STATE_DIR", ".receipts_state").strip(),
        cache_ttl=float(os.getenv("RECEIPTS_CACHE_TTL", "90") or 0),
    )
