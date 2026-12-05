"""Autonomous watch mode.

Re-runs the report for each mint on an interval, diffs it against the last saved
state, and emits alerts only when something changed. It never trades, signs or
moves funds: it stops at the alert and hands the decision to a human.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from . import http
from .agent import run_report
from .checks import SEVERITY_ORDER
from .config import Settings, load_settings
from .memo import fmt_pct


@dataclass
class Alert:
    mint: str
    symbol: str
    kind: str        # NEW_FLAG | CLEARED_FLAG | SEVERITY_CHANGE | PRICE_MOVE | LIQUIDITY_DROP | FIRST_RUN
                     # | PARTIAL_EVIDENCE | ERROR
    message: str
    receipts: list[str]

    def text(self) -> str:
        cites = f" [{', '.join(self.receipts)}]" if self.receipts else ""
        return f"[{self.symbol or self.mint[:6]}] {self.kind}: {self.message}{cites}"


def _state_path(s: Settings, mint: str) -> Path:
    p = Path(s.state_dir)
    p.mkdir(parents=True, exist_ok=True)
    return p / f"{mint}.json"


def _snapshot(report: dict) -> dict:
    return {
        "generated_at": report["generated_at"],
        "symbol": report.get("symbol") or "",
        "risk_level": report["risk_level"],
        "flags": {f["code"]: f["severity"] for f in report["findings"] if f["severity"] != "ok"},
        "metrics": report["metrics"],
    }


def diff(prev: dict | None, report: dict, s: Settings) -> list[Alert]:
    mint = report["mint"]
    sym = report.get("symbol") or (prev or {}).get("symbol") or ""
    rid = {f["code"]: f["receipts"] for f in report["findings"]}
    cur = _snapshot(report)
    missing = report.get("partial_evidence") or []
    if missing:
        # Missing data must never read as "risk cleared": no flag/metric diff on partial evidence.
        msg = "some sources unavailable (" + "; ".join(missing) + "); flags not compared this cycle"
        out = [Alert(mint, sym, "PARTIAL_EVIDENCE", msg, [])]
        if prev is not None:
            for code, sev in cur["flags"].items():     # genuinely new risks are still worth raising
                if code not in prev["flags"] and sev == "high":
                    out.append(Alert(mint, sym, "NEW_FLAG", f"{code} ({sev})", rid.get(code, [])))
        return out
    if prev is None:
        return [Alert(mint, sym, "FIRST_RUN",
                      f"baseline recorded; risk level {cur['risk_level']}, {len(cur['flags'])} flag(s)", [])]
    out: list[Alert] = []
    for code, sev in cur["flags"].items():
        old = prev["flags"].get(code)
        if old is None:
            out.append(Alert(mint, sym, "NEW_FLAG", f"{code} ({sev})", rid.get(code, [])))
        elif SEVERITY_ORDER[sev] != SEVERITY_ORDER[old]:
            out.append(Alert(mint, sym, "SEVERITY_CHANGE", f"{code}: {old} -> {sev}", rid.get(code, [])))
    for code in prev["flags"]:
        if code not in cur["flags"]:
            out.append(Alert(mint, sym, "CLEARED_FLAG", f"{code} no longer triggered", []))

    t = s.thresholds
    pm, cm = prev.get("metrics") or {}, cur["metrics"]
    if pm.get("price") and cm.get("price"):
        move = 100.0 * (cm["price"] - pm["price"]) / pm["price"]
        if abs(move) >= t.alert_price_move_pct:
            out.append(Alert(mint, sym, "PRICE_MOVE",
                             f"price moved {fmt_pct(move)} since {prev['generated_at']}", []))
    if pm.get("liquidity") and cm.get("liquidity"):
        drop = 100.0 * (pm["liquidity"] - cm["liquidity"]) / pm["liquidity"]
        if drop >= t.alert_liquidity_drop_pct:
            out.append(Alert(mint, sym, "LIQUIDITY_DROP",
                             f"liquidity fell {fmt_pct(drop)} since {prev['generated_at']}", []))
    return out


def watch_once(mints: list[str], s: Settings | None = None, report_fn=run_report) -> list[Alert]:
    s = s or load_settings()
    alerts: list[Alert] = []
    for mint in mints:
        try:
            report = report_fn(mint, s)
        except Exception as e:  # noqa: BLE001 - one bad mint must not stop the watch
            alerts.append(Alert(mint, "", "ERROR", f"report failed: {e}", []))
            continue
        path = _state_path(s, mint)
        prev = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        alerts += diff(prev, report, s)
        if not report.get("partial_evidence"):      # keep the last complete baseline
            path.write_text(json.dumps(_snapshot(report), indent=2), encoding="utf-8")
    return alerts


def deliver(alerts: list[Alert], s: Settings, mints: list[str] | None = None) -> None:
    for a in alerts:
        print(a.text(), flush=True)
    if not alerts:
        n = len(mints) if mints is not None else 0
        print(f"(watch) {n} token(s) checked: no changes since the last run, no alerts", flush=True)
    if s.alert_webhook_url and alerts:
        body = "\n".join(a.text() for a in alerts)[:1900]
        try:  # Discord/Slack-style incoming webhooks accept {"content"} / {"text"}
            http.post_json(s.alert_webhook_url, {"content": body, "text": body}, retries=1)
        except http.FetchError as e:
            print(f"(webhook delivery failed: {e})", flush=True)


def watch_loop(mints: list[str], interval: int, s: Settings | None = None, once: bool = False) -> None:
    s = s or load_settings()
    while True:
        deliver(watch_once(mints, s), s, mints)
        if once:
            return
        time.sleep(max(60, interval))
