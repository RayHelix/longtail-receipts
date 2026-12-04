# Receipts

**Solana token due diligence where every number has a receipt.**

Paste a Solana token mint address. The agent gathers evidence from the CoinGecko API and the Solana chain, runs deterministic risk checks, and writes a short memo. Then a **grounding gate** checks every number in that memo against the evidence ledger. If a number doesn't match a receipt, the sentence is blocked before you see it.

> Built for the **Long Tail** hackathon (CoinGecko API × Superteam), AI Agents track. All code was written from 4 Dec 2026 onwards.

![USDC: high-risk memo with receipts](docs/screenshots/1-usdc-memo-high-risk.jpg)

## Why

AI agents that talk about tokens are only useful if their numbers are real. Linking numbers to sources helps, but nothing stops a model from writing "$31.6M" next to a receipt that says "$3.16M". Receipts makes grounding **enforced, not decorative**:

1. **Evidence first.** Every value the agent may state is recorded in a ledger: source, endpoint, field, value, unit and fetch time.
2. **Checks are deterministic.** Risk findings come from Python rules over the ledger, not from a model's judgement.
3. **Writing is untrusted.** The memo can come from a template or from Claude, and either way it passes the gate:
   - every number must sit in a sentence that cites a receipt (`[R6]`),
   - with a matching value (±1.1% for display rounding),
   - and a compatible unit ($ vs % vs count), with the sign preserved.
4. **Cross-source verification.** CoinGecko's view is checked against the Solana chain directly: mint and freeze authority, and total supply.
5. **It stops at the alert.** Watch mode monitors tokens on its own and reports changes. It never trades, signs or moves funds.

![Gate test: two injected false claims are blocked](docs/screenshots/3-gate-test-blocks-false-claims.jpg)

## Quick start (about 2 minutes, no API keys needed)

```bash
git clone <this repo> && cd longtail-receipts
python -m pip install -r requirements.txt
cp .env.example .env            # optional: add your CoinGecko key
python -m receipts serve --port 8000
# open http://127.0.0.1:8000 and click BONK, JUP or USDC
```

Without a key, Receipts uses CoinGecko's public endpoints, which are rate-limited. With the hackathon Analyst key in `.env`, it calls `pro-api.coingecko.com` directly.

### CLI

```bash
python -m receipts report DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263        # memo + receipts
python -m receipts report <MINT> --json                                       # full machine-readable report
python -m receipts watch <MINT> <MINT> --interval 300                         # autonomous watch, alerts only
python -m receipts watch <MINT> --once                                        # one cycle (cron-friendly)
```

### See the gate work

Open `/report?mint=<MINT>&gate_test=true` (or click **Run gate test** under any report). It injects two clearly labelled false sentences into a real report:
- one has a number with no citation,
- one cites a real receipt with a value 10× too large.

Both are blocked, and the reason is shown.

### Optional: Claude-written memos

```bash
python -m pip install -r requirements-llm.txt
# set RECEIPTS_LLM=on in .env, plus ANTHROPIC_API_KEY (or use `ant auth login`)
```

The Claude writer (`claude-opus-5-5`, via the official `anthropic` SDK) receives the ledger with pre-formatted display values and is told to cite every number. Its output still goes through the same gate, so a hallucinated figure is blocked exactly as in the gate test. If the call fails, the report falls back to the deterministic writer and says so.

## How the CoinGecko API is used

CoinGecko data is the core of every report. All of these appear as receipts:

| Endpoint | Used for |
|---|---|
| `/onchain/networks/solana/tokens/{address}` | price, FDV, market cap, total DEX liquidity (`total_reserve_in_usd`), 24h volume, total supply |
| `/onchain/networks/solana/tokens/{address}/info` | holder count, **top-10 holder share**, CoinGecko's mint/freeze-authority flags, GT score, honeypot flag |
| `/onchain/networks/solana/tokens/{address}/pools` | deepest pool (name, DEX, liquidity, price, 24h change, creation date) and **spoofed-pool detection** |
| `/coins/solana/contract/{address}` | aggregated price, market cap, volume, 24h/7d/30d change, categories (when listed) |

- **Key handling.** With `COINGECKO_API_KEY` set, onchain calls go to `pro-api.coingecko.com/api/v3/onchain/...` (or the demo base with a demo key). Without a key, they go to CoinGecko's public GeckoTerminal API, which returns the same JSON shape. Keys are sent only as headers and never appear in receipts.
- **Attribution.** Every page shows "Market and onchain data provided by CoinGecko" with a link. Receipts link to the endpoint that produced them.

**A real example the checks caught (USDC, 4 Dec 2026).** CoinGecko's pool list for USDC was dominated by pools of impostor tokens named "MONERO", "STELLAR", "TAO" and so on. Each claimed billions in reserves, more than USDC's entire DEX liquidity ($303M). Receipts excludes pools that claim more liquidity than the token's total, reports how many it dropped, and picks the real deepest pool (SOL / USDC).

## How Solana is used

Receipts reads the chain directly through Solana JSON-RPC (`SOLANA_RPC_URL`, any provider):

| RPC call | Used for |
|---|---|
| `getAccountInfo` (jsonParsed) on the mint | **mint authority**, **freeze authority**, on-chain supply and decimals, and token program (SPL Token vs Token-2022) |
| `getTokenLargestAccounts` (optional) | top-10 token-account share of supply, as a cross-check. The public RPC often rate-limits this call; the report notes it and continues |

The chain is the source of truth. If CoinGecko and the chain disagree on an authority, Receipts raises `*_AUTHORITY_SOURCE_MISMATCH` and trusts the chain. Supply is cross-checked the same way (`SUPPLY_MISMATCH`). No wallet is connected and nothing is signed.

## Checks

| Code | Severity | Rule (thresholds in `receipts/config.py`) |
|---|---|---|
| `MINT_AUTHORITY_ACTIVE` / `FREEZE_AUTHORITY_ACTIVE` | high | Authority is not null on-chain |
| `*_AUTHORITY_SOURCE_MISMATCH` | medium | CoinGecko flag ≠ on-chain state |
| `HOLDERS_CONCENTRATED` | medium / high | Top-10 share ≥ 50% / ≥ 80% |
| `LIQUIDITY_THIN` | high | Total DEX liquidity < $50k |
| `LIQUIDITY_SHALLOW_VS_VALUATION` | low / medium | Liquidity < 0.5% of FDV (low if listed on CoinGecko, since CEX liquidity isn't on-chain) |
| `SUPPLY_MISMATCH` | medium | CoinGecko vs chain supply differs > 1% |
| `PRICE_DIVERGENCE` | medium | Deepest-pool price vs reference > 3% |
| `NEW_TOP_POOL` | medium | Deepest pool < 7 days old |
| `VOLUME_HIGH_VS_LIQUIDITY` | low | 24h volume > 5× liquidity |
| `POOL_LIQUIDITY_ANOMALY` | low | Pools claiming more liquidity than the token's total (excluded) |
| `HONEYPOT_FLAG`, `TOKEN_2022`, `NOT_LISTED_AGGREGATED` | high / info / info | As named |

## Architecture

```
mint ─▶ collect.py ──▶ Ledger (receipts R1..Rn: source, endpoint, field, value, unit, time)
        │  CoinGecko API (onchain + coins)      ▲
        │  Solana RPC (getAccountInfo, …)       │ derived receipts keep formula + inputs
        ▼                                        │
      checks.py (deterministic findings → cite receipts)
        ▼
      memo.py (template, or Claude via the anthropic SDK) ── untrusted text
        ▼
      grounding.py (gate: cited? value matches? unit? sign?) ──▶ published memo + blocked list
        ▼
      app.py (FastAPI HTML + JSON) · __main__.py (CLI) · watch.py (diff state → alerts/webhook)
```

## Tests

```bash
python -m pytest -q        # 18 tests, offline (recorded fixtures), about 2 s
```

The tests cover:
- the gate: verified, uncited, wrong value, wrong unit and wrong sign, plus windows, ranks, dates and quoted names that are not claims;
- a fully grounded fixture report;
- a synthetic high-risk token where the chain contradicts CoinGecko;
- a spoofed-pool regression;
- a simulated Claude memo with invented numbers, which is blocked;
- the fallback when Claude fails;
- API-key leakage, for both the CoinGecko key and an RPC URL key;
- watch-mode alerts and failure isolation;
- HTML anchors and attribution.

## Limitations (honest)

- Without a key, public CoinGecko and RPC endpoints are rate-limited. A report makes about 4 CoinGecko calls and 2 RPC calls.
- `getTokenLargestAccounts` counts token *accounts*, which can include pool and exchange vaults. The primary concentration figure comes from CoinGecko's holder distribution.
- The gate verifies numbers, not every word. Qualitative claims come only from deterministic findings or are constrained by the prompt.
- Pool data is page 1 (up to 20 pools) of CoinGecko's pool list.
- Not financial advice. Receipts reports facts and flags; it never recommends trades.

## Screenshots

| | |
|---|---|
| ![BONK low risk](docs/screenshots/2-bonk-memo-low-risk.jpg) | ![Checks and receipts](docs/screenshots/4-checks-and-receipts.jpg) |

## Credits

- Market and onchain data provided by [CoinGecko](https://www.coingecko.com/en/api).
- Chain data from Solana JSON-RPC.
- Built with AI assistance (Claude Code), which the hackathon rules permit.

License: MIT.
