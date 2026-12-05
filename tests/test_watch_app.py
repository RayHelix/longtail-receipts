from conftest import BONK, clients

from receipts import agent, watch
from receipts.app import render_report


def _report(settings, fake):
    cg, rpc = clients(settings, fake)
    return agent.run_report(BONK, settings, cg, rpc, writer="deterministic")


def test_watch_baseline_then_changes(settings, fake):
    base = _report(settings, fake)
    state = {"n": 0}

    def report_fn(mint, s):
        state["n"] += 1
        if state["n"] == 1:
            return base
        changed = dict(base)
        changed["findings"] = base["findings"] + [
            {"code": "LIQUIDITY_THIN", "severity": "high", "title": "thin", "receipts": ["R6"]}]
        changed["metrics"] = dict(base["metrics"], price=base["metrics"]["price"] * 1.2,
                                  liquidity=base["metrics"]["liquidity"] * 0.5)
        return changed

    first = watch.watch_once([BONK], settings, report_fn)
    assert [a.kind for a in first] == ["FIRST_RUN"]
    second = watch.watch_once([BONK], settings, report_fn)
    kinds = {a.kind for a in second}
    assert {"NEW_FLAG", "PRICE_MOVE", "LIQUIDITY_DROP"} <= kinds
    assert any(a.receipts == ["R6"] for a in second if a.kind == "NEW_FLAG")


def test_partial_evidence_never_clears_flags_or_overwrites_baseline(settings, fake):
    base = _report(settings, fake)
    base = dict(base, findings=base["findings"] + [
        {"code": "HOLDERS_CONCENTRATED", "severity": "medium", "title": "t", "receipts": ["R11"]}])
    partial = dict(base, symbol=None, findings=[f for f in base["findings"] if f["code"] != "HOLDERS_CONCENTRATED"],
                   partial_evidence=["CoinGecko onchain token info"])
    seq = iter([base, partial, base])
    first = watch.watch_once([BONK], settings, lambda m, s: next(seq))
    assert [a.kind for a in first] == ["FIRST_RUN"]
    second = watch.watch_once([BONK], settings, lambda m, s: next(seq))
    assert [a.kind for a in second] == ["PARTIAL_EVIDENCE"]          # no false CLEARED_FLAG
    assert second[0].symbol == "Bonk"                               # symbol falls back to the baseline
    third = watch.watch_once([BONK], settings, lambda m, s: next(seq))
    assert third == []                                              # baseline was kept, nothing changed


def test_quiet_cycle_says_so(settings, capsys):
    watch.deliver([], settings, [BONK])
    assert "no changes since the last run" in capsys.readouterr().out


def test_watch_survives_a_failing_mint(settings):
    def bad(mint, s):
        raise RuntimeError("upstream down")

    alerts = watch.watch_once([BONK], settings, bad)
    assert alerts[0].kind == "ERROR"


def test_gate_test_injections_are_blocked(settings, fake):
    cg, rpc = clients(settings, fake)
    rep = agent.run_report(BONK, settings, cg, rpc, writer="deterministic", gate_test=True)
    g = rep["grounding"]
    assert len(g["blocked"]) == 2 and "[GATE TEST]" not in g["published"]
    assert {n["status"] for b in g["blocked"] for n in b["numbers"]} == {"uncited", "mismatch"}


def test_html_render_has_receipt_anchors_and_attribution(settings, fake):
    page = render_report(_report(settings, fake))
    assert "href='#R3'" in page and "id='R3'" in page
    assert "CoinGecko" in page and "not financial advice" in page.lower()
    assert "<script src" not in page          # only the small inline playground script, no external JS
    assert "Try to fool the gate" in page and "/api/evidence/" in page


def test_stateless_fallbacks_for_serverless_hosting(settings, fake, monkeypatch):
    """A follow-up request may reach an instance that never saw the report."""
    import json as _json

    import pytest
    from fastapi import HTTPException

    from receipts import app as webapp

    cg, rpc = clients(settings, fake)
    rep = agent.run_report(BONK, settings, cg, rpc, writer="deterministic", include_raw=True)
    rid = rep["report_id"]
    page = render_report(rep)                       # rendered but NOT cached: simulates another instance
    payload = _json.loads(page.split("id=rcpts>")[1].split("</script>")[0].replace("<\\/", "</"))
    text_r, sig = payload["receipts_text"], payload["sig"]
    embedded = _json.loads(text_r)
    assert embedded == _json.loads(_json.dumps(rep["receipts"], default=str))
    raw_supply = next(r for r in embedded if r["field"] == "supply (base units)")["value"]
    assert raw_supply > 2 ** 53                      # 64-bit value survives because the text is never re-serialised

    # signed page receipts -> accepted
    res = webapp.gate_check(rid, webapp.GateRequest(text="FDV is $1B [R4].", receipts_text=text_r, sig=sig))
    assert res["blocked"] == 1 and res["receipts_source"] == "signed-page"

    # forged receipts (make the false FDV "true") with the old signature -> rejected
    forged = _json.dumps([dict(r, value=1e9) if r["id"] == "R4" else r for r in embedded],
                         sort_keys=True, separators=(",", ":"))
    for bad in (webapp.GateRequest(text="FDV is $1B [R4].", receipts_text=forged, sig=sig),
                webapp.GateRequest(text="FDV is $1B [R4].", receipts_text=text_r),            # no signature
                webapp.GateRequest(text="FDV is $1B [R4].", receipts_text=text_r, sig="0" * 64)):
        with pytest.raises(HTTPException) as exc:
            webapp.gate_check(rid, bad)
        assert exc.value.status_code == 409
    # a valid signature for a different report id is not reusable
    with pytest.raises(HTTPException):
        webapp.gate_check("other-id", webapp.GateRequest(text="x", receipts_text=text_r, sig=sig))
    # not cached + nothing supplied -> clear 404
    with pytest.raises(HTTPException) as exc:
        webapp.gate_check("unknown-id", webapp.GateRequest(text="x"))
    assert exc.value.status_code == 404

    # evidence download regenerates for the mint when the report isn't cached
    monkeypatch.setattr(webapp, "run_report",
                        lambda mint, s, include_raw=False: agent.run_report(mint, settings, cg, rpc,
                                                                            writer="deterministic",
                                                                            include_raw=include_raw))
    resp = webapp.evidence("unknown-id", mint=BONK)
    from receipts.verify import verify_bundle
    assert verify_bundle(_json.loads(resp.body)).ok


def test_index_entrypoint_exposes_app():
    import index
    assert index.app.title == "Receipts"


def test_playground_endpoint_blocks_edits_and_evidence_downloads(settings, fake):
    import json as _json

    from receipts import app as webapp

    cg, rpc = clients(settings, fake)
    rep = agent.run_report(BONK, settings, cg, rpc, writer="deterministic", include_raw=True)
    webapp._remember(rep)
    fdv = next(r for r in rep["receipts"] if r["field"].endswith("fdv_usd"))
    ok = webapp.gate_check(rep["report_id"], webapp.GateRequest(text=rep["grounding"]["published"]))
    assert ok["blocked"] == 0 and ok["numbers_verified"] == ok["numbers_total"] > 0
    bad = webapp.gate_check(rep["report_id"],
                            webapp.GateRequest(text=f"FDV is $999M [{fdv['id']}].\nVolume was $5M."))
    assert bad["blocked"] == 2
    assert {n["status"] for s in bad["sentences"] for n in s["numbers"]} == {"mismatch", "uncited"}
    resp = webapp.evidence(rep["report_id"])
    body = _json.loads(resp.body)
    assert "raw" in body and "attachment" in resp.headers["content-disposition"]
    from receipts.verify import verify_bundle
    assert verify_bundle(body).ok
