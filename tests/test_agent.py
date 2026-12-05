from conftest import BONK, FakeHTTP, clients

from receipts import agent, memo
from receipts.config import Settings
from receipts.sources import CoinGecko


def test_bonk_fixture_report_is_fully_grounded(settings, fake):
    cg, rpc = clients(settings, fake)
    rep = agent.run_report(BONK, settings, cg, rpc, writer="deterministic")
    g = rep["grounding"]
    assert g["numbers_total"] >= 10
    assert g["numbers_verified"] == g["numbers_total"] and g["blocked"] == []
    codes = {f["code"] for f in rep["findings"]}
    assert {"MINT_AUTHORITY_REVOKED", "FREEZE_AUTHORITY_REVOKED"} <= codes
    assert not any(c.endswith("SOURCE_MISMATCH") for c in codes)
    assert rep["risk_level"] == "LOW"
    # recorded RPC 429 for getTokenLargestAccounts is reported, not fatal
    assert any("getTokenLargestAccounts" in e for e in rep["errors"])


def _risky(fake_cls=FakeHTTP):
    def token(d):
        a = d["data"]["attributes"]
        a["total_reserve_in_usd"] = "18000"
        return d

    def info(d):
        a = d["data"]["attributes"]
        a["mint_authority"] = "no"            # CoinGecko says revoked...
        a["holders"]["distribution_percentage"]["top_10"] = "86.5"
        return d

    def pools(d):
        d["data"][0]["attributes"]["pool_created_at"] = "2099-01-01T00:00:00Z"
        for p in d["data"][1:]:
            p["attributes"]["reserve_in_usd"] = "1"
        return d

    def account(d):
        info_ = d["result"]["value"]["data"]["parsed"]["info"]
        info_["mintAuthority"] = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"   # ...chain says active
        info_["freezeAuthority"] = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"
        return d

    return fake_cls({"token": token, "info": info, "pools": pools, "getAccountInfo": account})


def test_risky_token_flags_and_chain_beats_coingecko(settings):
    fake = _risky()
    cg, rpc = clients(settings, fake)
    rep = agent.run_report(BONK, settings, cg, rpc, writer="deterministic")
    sev = {f["code"]: f["severity"] for f in rep["findings"]}
    assert sev["MINT_AUTHORITY_ACTIVE"] == "high"
    assert sev["FREEZE_AUTHORITY_ACTIVE"] == "high"
    assert sev["MINT_AUTHORITY_SOURCE_MISMATCH"] == "medium"
    assert sev["HOLDERS_CONCENTRATED"] == "high"
    assert sev["LIQUIDITY_THIN"] == "high"
    assert rep["risk_level"] == "HIGH"
    pub = rep["grounding"]["published"]
    assert "ACTIVE" in pub
    # active authorities are explained as permissions, never as fraud
    assert "administrative permissions" in pub and "not by itself evidence of wrongdoing" in pub
    assert "fraudulent" not in pub or "not a finding that the token is fraudulent" in pub
    assert rep["grounding"]["blocked"] == []


def test_spoofed_pool_is_excluded_not_trusted(settings):
    def pools(d):
        d["data"][0]["attributes"]["name"] = "FAKE / BONK"
        d["data"][0]["attributes"]["reserve_in_usd"] = "9840000000"   # > token's total liquidity
        d["data"][0]["attributes"]["pool_created_at"] = "2099-01-01T00:00:00Z"
        return d

    fake = FakeHTTP({"pools": pools})
    cg, rpc = clients(settings, fake)
    rep = agent.run_report(BONK, settings, cg, rpc, writer="deterministic")
    codes = {f["code"] for f in rep["findings"]}
    assert "POOL_LIQUIDITY_ANOMALY" in codes
    assert "NEW_TOP_POOL" not in codes                 # the spoofed pool was not chosen as "deepest"
    pub = rep["grounding"]["published"]
    assert '"FAKE / BONK"' in pub and "$9.84B" not in pub
    assert rep["grounding"]["blocked"] == []


def test_claude_hallucination_is_blocked(settings, fake, monkeypatch):
    cg, rpc = clients(settings, fake)

    def fake_claude(ev, findings, model):
        fdv = memo.fmt_value(ev.r["fdv"])
        return (f"Bonk has an FDV of {fdv} [{ev.r['fdv'].id}].\n"
                f"Analysts expect a 300% rally to $1B [{ev.r['fdv'].id}].\n"
                "It has about 2,000,000 holders.")

    monkeypatch.setattr(agent, "claude_memo", fake_claude)
    rep = agent.run_report(BONK, settings, cg, rpc, writer="claude")
    g = rep["grounding"]
    assert rep["memo_writer"] == "claude"
    assert g["published"].startswith("Bonk has an FDV of $174M")
    assert len(g["blocked"]) == 2
    statuses = {n["status"] for b in g["blocked"] for n in b["numbers"]}
    assert statuses == {"mismatch", "uncited"}


def test_claude_failure_falls_back(settings, fake, monkeypatch):
    cg, rpc = clients(settings, fake)

    def boom(*a, **k):
        raise RuntimeError("no credentials")

    monkeypatch.setattr(agent, "claude_memo", boom)
    rep = agent.run_report(BONK, settings, cg, rpc, writer="claude")
    assert rep["memo_writer"] == "deterministic"
    assert rep["notes"] and "no credentials" in rep["notes"][0]


def test_key_modes_and_no_key_leak(fake):
    pro = CoinGecko(Settings(coingecko_api_key="SECRET123"), get=fake.get)
    assert pro.onchain_url("/networks/solana/tokens/x").startswith("https://pro-api.coingecko.com/api/v3/onchain/")
    assert pro.headers == {"x-cg-pro-api-key": "SECRET123"}
    demo = CoinGecko(Settings(coingecko_api_key="K", coingecko_plan="demo"), get=fake.get)
    assert demo.headers == {"x-cg-demo-api-key": "K"} and demo.base.startswith("https://api.coingecko.com")
    pub = CoinGecko(Settings(), get=fake.get)
    assert pub.onchain_url("/networks/solana/tokens/x").startswith("https://api.geckoterminal.com/api/v2/")

    from receipts.sources import SolanaRPC
    rep = agent.run_report(BONK, Settings(coingecko_api_key="SECRET123",
                                          solana_rpc_url="https://rpc.example/?api-key=RPCSECRET"),
                           pro, SolanaRPC(Settings(solana_rpc_url="https://rpc.example/?api-key=RPCSECRET"),
                                          post=fake.post), writer="deterministic")
    blob = str(rep)
    assert "SECRET123" not in blob and "RPCSECRET" not in blob


def test_evidence_cache_reuses_hashed_responses(tmp_path):
    s = Settings(state_dir=str(tmp_path), cache_ttl=60)
    fake = FakeHTTP()
    cg, rpc = clients(s, fake)
    mint = "So11111111111111111111111111111111111111112"   # distinct key so other tests can't collide
    first = agent.run_report(mint, s, cg, rpc, writer="deterministic")
    n_calls = len(fake.calls)
    second = agent.run_report(mint, s, cg, rpc, writer="deterministic")
    assert len(fake.calls) == n_calls + 1          # only the uncached optional RPC call (it failed) repeats
    assert first["raw_sha256"] == second["raw_sha256"]
    f1 = {r["id"]: r["fetched_at"] for r in first["receipts"] if r["source"] != "Derived"}
    f2 = {r["id"]: r["fetched_at"] for r in second["receipts"] if r["source"] != "Derived"}
    assert f1 == f2


def test_missing_required_source_is_flagged_partial(settings):
    from receipts.http import FetchError

    fake = FakeHTTP()
    real_get = fake.get

    def flaky(url, headers=None, timeout=30):
        if url.split("?")[0].endswith("/pools"):
            raise FetchError("429 from pools")
        return real_get(url, headers, timeout)

    fake.get = flaky
    cg, rpc = clients(settings, fake)
    rep = agent.run_report(BONK, settings, cg, rpc, writer="deterministic")
    assert rep["partial_evidence"] == ["CoinGecko onchain pools"]
    assert rep["grounding"]["blocked"] == []          # what is shown is still fully grounded
    # missing evidence must never read as "LOW" risk
    assert rep["risk_level"] == "INCOMPLETE"
    assert "not evidence of low risk" in rep["grounding"]["published"]
    from receipts.app import render_report
    assert "Partial evidence" in render_report(rep)


def test_invalid_mint_rejected(settings):
    import pytest
    with pytest.raises(ValueError):
        agent.run_report("not-a-mint", settings)
