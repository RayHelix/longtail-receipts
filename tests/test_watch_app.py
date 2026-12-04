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
    assert "<script" not in page
