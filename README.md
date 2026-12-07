# Receipts

[![tests](https://github.com/RayHelix/longtail-receipts/actions/workflows/tests.yml/badge.svg)](https://github.com/RayHelix/longtail-receipts/actions/workflows/tests.yml)

**Solana token due diligence where every number has a receipt.**

Paste a Solana token mint address. The agent gathers evidence from the CoinGecko API and the Solana chain, runs deterministic risk checks, and writes a short memo. Then a **grounding gate** checks every number in that memo against the evidence ledger. If a number doesn't match a receipt, the sentence is blocked before you see it.

> Built for the **Long Tail** hackathon (CoinGecko API × Superteam), AI Agents track. All code was written from 4 Dec 2026 onwards.

**Live demo:** https://longtail-receipts.vercel.app. Try BONK, JUP or USDC, then "Try to fool the gate".
The hosted demo shares outbound IPs with other apps. Without an API key, CoinGecko's public onchain endpoint can rate-limit it. In that case the report says **Partial evidence**, the risk level reads **INCOMPLETE** (never "LOW"), and a reload a minute later usually completes. Running locally, or with a CoinGecko key, avoids this.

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
5. **Provenance you can check offline.** Every raw API response is fingerprinted with SHA-256, and every direct receipt records the JSON pointer it was read from. Download the evidence bundle from any report, then run `python -m receipts verify bundle.json`, with no network. It:
   - re-hashes every raw response,
   - **re-derives each receipt from the raw data**,
   - **re-computes every derived receipt** (ratios, differences, pool age, anomaly counts) from its inputs,
   - **re-runs the risk checks and the risk level** from the verified receipts, so a hidden, invented or relabelled finding is caught,
   - and re-runs the gate to reproduce the published memo.
6. **It stops at the alert.** Watch mode monitors tokens on its own and reports changes. It never trades, signs or moves funds.

![Try to fool the gate: an edited FDV and an unsourced claim are blocked](docs/screenshots/4-gate-playground.jpg)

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
python -m receipts report <MINT> --bundle out.json && python -m receipts verify out.json
python -m receipts watch <MINT> <MINT> --interval 300                         # autonomous watch, alerts only
python -m receipts watch <MINT> --once                                        # one cycle (cron-friendly)
```

### See the gate work

- **Try to fool the gate.** Every report page has an editable copy of the memo. Change a number, drop a citation or add a claim, then press **Check with the gate**. Each sentence comes back verified or blocked, with the reason ("no receipt cited" or "does not match the cited receipt(s)"). Checks run against that report's receipts (`POST /api/gate/{report_id}`). The browser is never trusted with receipts:
  - The server uses its own copy when it has one.
  - Otherwise, for example when a serverless request lands on another instance, it accepts the receipts embedded in the page only if they carry this server's **HMAC signature**. Edited or unsigned receipts get `409`.
  - The hosted demo has a persistent `RECEIPTS_SIGNING_KEY`, so every serverless instance can verify the signature. `/healthz` reports `"signing_key": "configured"` without exposing the key. Locally, put it in `.env` (it is loaded before the key is read). Without one, each process signs with its own random key.
- **Gate test.** Open `/report?mint=<MINT>&gate_test=true`, or click **Run gate test** under any report. It injects two clearly labelled false sentences into a real report: one has a number with no citation, and one cites a real receipt with a value 10× too large. Both are blocked.

![Gate test: two injected false claims are blocked](docs/screenshots/2-gate-test-blocks-false-claims.jpg)

### Verify a report offline

```bash
python -m receipts report <MINT> --bundle bonk.json     # or click "Evidence bundle" on a report page
python -m receipts verify bonk.json                     # no network needed
# VERIFIED: 5 raw responses hash-checked, 35 receipts re-derived from raw data,
#           8/8 derived receipts re-computed, risk findings re-computed and match,
#           gate re-run 14/14 (matches)
```

Edit any raw response, any receipt value (direct or derived), any finding, the risk level or any memo line in the bundle, and `verify` fails, naming the problem. The test suite checks each kind of tampering.

**What `verify` does and doesn't prove.** It proves the bundle is **internally consistent**: hashes, values, calculations, findings and memo all agree. It **cannot prove the raw responses came from CoinGecko or Solana**, because those APIs don't sign their responses. To check that, re-fetch the URLs recorded on each receipt and compare.

### Reliability

- All sources are fetched in parallel. The optional `getTokenLargestAccounts` call, which public RPCs usually rate-limit, fails fast instead of retrying. A report takes about 2–3 s on public endpoints.
- The same token's raw evidence is reused for 90 s (`RECEIPTS_CACHE_TTL`, 0 turns it off). Repeat clicks then stay consistent and within public rate limits, and the original fetch time is kept.
- If a required source fails (for example a rate-limited pools call), the report shows a **Partial evidence** badge, and Notes lists what is missing. What *is* shown is still fully gated, and the risk level becomes **INCOMPLETE** unless a high-severity flag was found anyway. Missing evidence is never reported as low risk.
- Rate-limited calls back off exponentially (1.5 s, 3 s, 6 s, …, honouring a longer `Retry-After`), and never retry instantly.

### Optional: Claude-written memos

```bash
python -m pip install -r requirements-llm.txt
# set RECEIPTS_LLM=on in .env, plus ANTHROPIC_API_KEY (or use `ant auth login`)
```

The Claude writer (`claude-opus-5-5`, via the official `anthropic` SDK) receives the ledger with pre-formatted display values and is told to cite every number. Its output still goes through the same gate, so a hallucinated figure is blocked exactly as in the gate test. If the call fails, the report falls back to the deterministic writer and says so.

**What has been tested:**
- The Claude path is covered by unit tests with a simulated model response, including hallucinated numbers that the gate blocks.
- The request shape was checked against the official SDK.
- A live Claude-written memo has **not** been verified for this submission.
- The hosted demo and the demo video use the **deterministic writer** only.

## How the CoinGecko API is used

CoinGecko data is the core of every report. All of these appear as receipts:

| Endpoint | Used for |
|---|---|
| `/onchain/networks/solana/tokens/{address}` | price, FDV, market cap, total DEX liquidity (`total_reserve_in_usd`), 24h volume, total supply |
| `/onchain/networks/solana/tokens/{address}/info` | holder count, **top-10 holder share**, CoinGecko's mint/freeze-authority flags, GT score, honeypot flag |
| `/onchain/networks/solana/tokens/{address}/pools` | deepest pool (name, DEX, liquidity, price, 24h change, creation date) and **detection of pools reporting implausible reserves** |
| `/coins/solana/contract/{address}` | aggregated price, market cap, volume, 24h/7d/30d change, categories (when listed) |

- **Key handling.** With `COINGECKO_API_KEY` set, onchain calls go to `pro-api.coingecko.com/api/v3/onchain/...` (or the demo base with a demo key). Without a key, they go to CoinGecko's public GeckoTerminal API, which returns the same JSON shape. Keys are sent only as headers and never appear in receipts.
- **Attribution.** Every page shows "Market and onchain data provided by CoinGecko" with a link. Receipts link to the endpoint that produced them.

**A real example the checks caught (USDC, 4 Dec 2026).** On page 1 of CoinGecko's pool list for USDC, most pools (paired with tokens named "MONERO", "STELLAR", "TAO" and so on) reported reserves of billions of dollars. That's far more than USDC's total reported DEX liquidity ($303M). Receipts treats a pool that reports more liquidity than the token's total as anomalous, excludes it, reports how many it dropped, and picks the deepest remaining pool (SOL / USDC). It doesn't decide whether those pools are fraudulent; it only refuses to treat their numbers as the token's liquidity.

**Scope of the figures.** The FDV, liquidity and volume come from CoinGecko's *Solana* onchain data, so they cover Solana only. The market cap and the 24h/7d/30d price changes come from CoinGecko's aggregated data across all chains and markets. For a multichain asset like USDC, the market cap (about $69B) is therefore much larger than the Solana-only FDV (about $8B). The memo says so and cites the number of chains CoinGecko lists.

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
| `MINT_AUTHORITY_ACTIVE` / `FREEZE_AUTHORITY_ACTIVE` | high | Authority is not null on-chain. This is an **administrative permission**: whoever holds it can mint or freeze. It's normal for issuer-managed assets such as stablecoins and a trust assumption for anything else, but **not by itself evidence of wrongdoing**. For USDC, HIGH means "an issuer controls minting and freezing", not "USDC is a scam" |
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
mint ─▶ collect.py ─ parallel fetch ─▶ raw responses (SHA-256) ─▶ Ledger (R1..Rn)
        │  CoinGecko API (onchain + coins)        each direct receipt = raw_key + JSON pointer + hash
        │  Solana RPC (getAccountInfo, …)         derived receipts keep formula + inputs
        ▼                                        │
      checks.py (deterministic findings → cite receipts)
        ▼
      memo.py (template, or Claude via the anthropic SDK) ── untrusted text
        ▼
      grounding.py (gate: cited? value matches? unit? sign?) ──▶ published memo + blocked list
        ▼
      app.py (FastAPI HTML + JSON + gate playground) · __main__.py (CLI) · watch.py (alerts/webhook)
      verify.py (offline: re-hash raw, re-derive receipts, re-run gate)
```

## Tests

```bash
python -m pytest -q        # 40 tests, offline (recorded fixtures), a few seconds
```

CI runs the suite on Python 3.10–3.13 on every push, and checks that the app starts and serves `/healthz`. The tests cover:
- the gate: verified, uncited, wrong value, wrong unit and wrong sign, plus windows, ranks, dates and receipted names that are not claims. Numbers inside other quoted text are still treated as claims;
- a fully grounded fixture report;
- a synthetic high-risk token where the chain contradicts CoinGecko;
- a regression test for pools reporting implausible reserves;
- a simulated Claude memo with invented numbers, which is blocked;
- the fallback when Claude fails;
- API-key leakage, for both the CoinGecko key and an RPC URL key;
- **evidence-bundle verification and tamper detection** (raw response, receipt value, memo);
- the playground endpoint and evidence download;
- the evidence cache;
- partial-evidence flagging;
- watch-mode alerts and failure isolation;
- HTML anchors and attribution.

## Hackathon timeline (all work built during the hackathon)

Receipts was started from scratch during the Long Tail build window (1–15 Dec 2026). No code existed before 1 Dec, and it isn't a fork, template or Builder Kit recipe. Every commit:

| Commit | Date (UTC) | What it added |
|---|---|---|
| `40ed62d` | 4 Dec 16:39 | First version: evidence ledger, CoinGecko + Solana collection, deterministic checks, grounding gate, memo writers, FastAPI app, CLI, watch mode, tests |
| `fd99742` | 4 Dec 16:59 | SHA-256 provenance + JSON pointers, offline `verify`, "Try to fool the gate" playground, parallel fetch, CI |
| `8648c72` | 4 Dec 17:01 | README screenshots (2–4, per the listing) |
| `391efff` | 4 Dec 17:05 | Stateless hosting support (Vercel) |
| `2b2b8cc` | 4 Dec 17:07 | Retry back-off fix (`Retry-After: 0`) |
| `11aa243` | 4 Dec 17:09 | Missing evidence never reported as LOW risk |
| `ebe6d9f` | 5 Dec 14:07 | `verify` re-computes derived receipts; HMAC-authenticated playground receipts |
| `5da26f8` | 5 Dec 14:27 | Watch mode: partial evidence never clears flags |
| `edcd6d4` | 5 Dec 15:06 | Permission-based risk wording, scope labels, `verify` re-computes findings and risk level |
| `eee5d7f` | 5 Dec 15:14 | Screenshots retaken from the live app |

## Limitations (honest)

- **Source authenticity.** `verify` proves a bundle is internally consistent. It **cannot prove the raw responses came from CoinGecko or Solana**, because those APIs don't sign responses. Re-fetch the recorded URLs to compare.
- **What the HMAC does and doesn't establish.** The playground signature shows that the receipts embedded in a page were produced by this server and weren't edited in the browser. It does **not** make the underlying data true, and it doesn't prove the data came from CoinGecko. It also doesn't stop someone who controls the server.
- **Public API rate limits.** Without a key, CoinGecko's public onchain API (and the public Solana RPC) are rate-limited, especially from shared hosting IPs. A report makes about 4 CoinGecko calls and 2 RPC calls. When a required call fails, the report says **Partial evidence** and the risk level is **INCOMPLETE**.
- **Optional RPC failures.** `getTokenLargestAccounts` is usually rate-limited on the public RPC. It is optional, fails fast and is listed in Notes. It also counts token *accounts*, which can include pool and exchange vaults, so the primary concentration figure comes from CoinGecko's holder distribution.
- **Deterministic vs Claude memos.** The live demo uses the deterministic writer. The optional Claude writer is gated the same way but hasn't been verified live (see above).
- **Watch-mode persistence.** Watch state (the last complete baseline per token) is a JSON file in a local directory (`RECEIPTS_STATE_DIR`):
  - There's no database or locking, and it isn't shared between machines.
  - It doesn't run on the serverless deployment; run it on a machine or as a cron job.
  - Webhook delivery is best effort.
- **Scope.** The gate verifies numbers, not every word; qualitative statements come from deterministic findings or fixed text. Pool data is page 1 (up to 20 pools) of CoinGecko's pool list.
- **Not financial advice.** Receipts reports facts and flags. It never recommends, trades, signs or moves funds.

## Screenshots

Checks and receipts, each with its JSON pointer and response hash:

![Checks and receipts](docs/screenshots/3-checks-and-receipts.jpg)

## Credits

- Market and onchain data provided by [CoinGecko](https://www.coingecko.com/en/api).
- Chain data from Solana JSON-RPC.
- Built with AI assistance (Claude Code), which the hackathon rules permit.

License: MIT.
