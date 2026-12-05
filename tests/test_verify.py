import copy
import json

from conftest import BONK, clients

from receipts import agent
from receipts.verify import verify_bundle


def _bundle(settings, fake):
    cg, rpc = clients(settings, fake)
    # round-trip through JSON exactly like a saved bundle file
    return json.loads(json.dumps(agent.run_report(BONK, settings, cg, rpc, writer="deterministic",
                                                  include_raw=True), default=str))


def test_genuine_bundle_verifies(settings, fake):
    b = _bundle(settings, fake)
    res = verify_bundle(b)
    assert res.ok, res.summary()
    assert res.raw_checked >= 5 and res.receipts_rederived >= 25 and res.gate["matches"]
    # every non-derived receipt carries provenance
    direct = [r for r in b["receipts"] if r["source"] != "Derived"]
    assert all(r["pointer"] and r["response_sha256"] and r["raw_key"] for r in direct)


def test_every_derived_receipt_is_recomputed(settings, fake):
    b = _bundle(settings, fake)
    res = verify_bundle(b)
    derived = [r for r in b["receipts"] if r["source"] == "Derived"]
    assert derived and all(r["calc"] for r in derived)
    assert res.derived_recomputed == res.receipts_derived == len(derived), res.summary()


def test_tampered_derived_value_is_detected(settings, fake):
    b = _bundle(settings, fake)
    rec = next(r for r in b["receipts"] if r["field"] == "liquidity / FDV")
    rec["value"] = rec["value"] * 1.5
    # keep the memo consistent with the edited value so only the recomputation can catch it
    res = verify_bundle(b)
    assert not res.ok and any(rec["id"] in p and "re-computes" in p for p in res.problems)


def test_derived_without_calc_is_not_silently_accepted(settings, fake):
    b = _bundle(settings, fake)
    rec = next(r for r in b["receipts"] if r["source"] == "Derived")
    rec["calc"] = ""
    res = verify_bundle(b)
    assert not res.ok and any("names no calculation" in p for p in res.problems)


def test_risk_findings_and_level_are_recomputed(settings, fake):
    b = _bundle(settings, fake)
    res = verify_bundle(b)
    assert res.ok and res.findings_match, res.summary()
    assert "internally consistent" in res.summary() and "cannot prove" in res.summary()
    # hiding a finding, inventing one, or relabelling the risk level are all caught
    hidden = copy.deepcopy(b)
    hidden["findings"] = hidden["findings"][1:]
    invented = copy.deepcopy(b)
    invented["findings"].append({"code": "HONEYPOT_FLAG", "severity": "high", "title": "x", "receipts": []})
    relabel = copy.deepcopy(b)
    relabel["risk_level"] = "HIGH"
    for bad in (hidden, invented, relabel):
        r = verify_bundle(bad)
        assert not r.ok and not r.findings_match


def test_high_risk_bundle_recomputes_too(settings):
    from test_agent import _risky
    fake = _risky()
    cg, rpc = clients(settings, fake)
    b = json.loads(json.dumps(agent.run_report(BONK, settings, cg, rpc, writer="deterministic",
                                               include_raw=True), default=str))
    assert b["risk_level"] == "HIGH"
    assert verify_bundle(b).ok


def test_tampered_raw_response_is_detected(settings, fake):
    b = _bundle(settings, fake)
    b["raw"]["cg_token"]["body"]["data"]["attributes"]["price_usd"] = "1.0"
    res = verify_bundle(b)
    assert not res.ok and any("SHA-256" in p for p in res.problems)


def test_tampered_receipt_value_is_detected(settings, fake):
    b = _bundle(settings, fake)
    rec = next(r for r in b["receipts"] if r["field"].endswith("fdv_usd"))
    rec["value"] = rec["value"] * 2
    res = verify_bundle(b)
    assert not res.ok and any(rec["id"] in p for p in res.problems)


def test_tampered_memo_is_detected(settings, fake):
    b = _bundle(settings, fake)
    b2 = copy.deepcopy(b)
    b2["memo_raw"] += "\nLiquidity is $999M [R6]."
    res = verify_bundle(b2)
    assert not res.ok and not res.gate["matches"]


def test_gate_test_bundle_still_reproduces(settings, fake):
    cg, rpc = clients(settings, fake)
    b = json.loads(json.dumps(agent.run_report(BONK, settings, cg, rpc, writer="deterministic",
                                               include_raw=True, gate_test=True), default=str))
    res = verify_bundle(b)
    assert res.ok and res.gate["matches"] and len(b["grounding"]["blocked"]) == 2
