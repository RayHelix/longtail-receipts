"""FastAPI web app: paste a Solana mint, get a memo where every number has a receipt."""
from __future__ import annotations

import html
import re

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse

from .agent import run_report, valid_mint
from .config import load_settings
from .ledger import Receipt
from .memo import fmt_value

app = FastAPI(title="Receipts", version="0.1.0",
              description="Solana token due diligence where every number has a receipt.")

EXAMPLES = {
    "BONK": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    "JUP": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
    "USDC": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
}

CSS = """
:root{--ink:#16181d;--muted:#5d6470;--line:#e4e6ea;--bg:#fafaf8;--ok:#1d7a46;--warn:#a15c00;--bad:#b42318;--acc:#3b5bdb}
*{box-sizing:border-box}body{margin:0;font:16px/1.55 system-ui,-apple-system,Segoe UI,sans-serif;color:var(--ink);background:var(--bg)}
main{max-width:980px;margin:0 auto;padding:28px 20px 60px}h1{font-size:28px;margin:0 0 4px}h2{font-size:18px;margin:28px 0 10px}
.sub{color:var(--muted);margin:0 0 20px}form{display:flex;gap:8px;flex-wrap:wrap}
input[type=text]{flex:1;min-width:280px;padding:10px 12px;border:1px solid var(--line);border-radius:8px;font:inherit}
button{padding:10px 16px;border:0;border-radius:8px;background:var(--ink);color:#fff;font:inherit;cursor:pointer}
.ex a{margin-right:10px;color:var(--acc)}.card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin-top:14px}
.badges span{display:inline-block;padding:3px 10px;border-radius:999px;font-size:13px;margin:0 6px 6px 0;border:1px solid var(--line)}
.risk-HIGH{background:#fdecea;color:var(--bad)}.risk-ELEVATED{background:#fff4e5;color:var(--warn)}
.risk-MODERATE{background:#fff8e1;color:var(--warn)}.risk-LOW{background:#e8f5ee;color:var(--ok)}
.memo p{margin:0 0 8px}.chip{font:12px ui-monospace,Consolas,monospace;padding:1px 5px;border-radius:5px;background:#eef1fb;color:var(--acc);text-decoration:none}
.blocked{border-left:3px solid var(--bad);padding:6px 10px;margin:6px 0;background:#fff7f6;font-size:14px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
td code{font-size:12px}.sev-high{color:var(--bad);font-weight:600}.sev-medium{color:var(--warn);font-weight:600}
.sev-ok{color:var(--ok)}.muted{color:var(--muted);font-size:13px}footer{margin-top:30px;color:var(--muted);font-size:13px}
tr:target{background:#fff9db}
"""


def _page(body: str, title: str = "Receipts") -> str:
    return (f"<!doctype html><html lang=en><head><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title>"
            f"<style>{CSS}</style></head><body><main>{body}"
            "<footer>Market and onchain data provided by <a href='https://www.coingecko.com/en/api' "
            "target=_blank rel=noopener>CoinGecko</a>. Chain data from Solana JSON-RPC. "
            "Facts only; not financial advice.</footer></main></body></html>")


def _form(value: str = "") -> str:
    ex = " ".join(f"<a href='/report?mint={m}'>{k}</a>" for k, m in EXAMPLES.items())
    return (f"<h1>Receipts</h1><p class=sub>Solana token due diligence where every number has a receipt. "
            f"Numbers that can't be matched to CoinGecko or on-chain data are blocked before you see them.</p>"
            f"<form action='/report'><input type=text name=mint placeholder='Solana token mint address' "
            f"value='{html.escape(value)}' required><button>Check token</button></form>"
            f"<p class='ex muted'>Try: {ex}</p>")


def _chips(text: str) -> str:
    esc = html.escape(text)
    return re.sub(r"\[((?:R\d+(?:,\s*)?)+)\]",
                  lambda m: " ".join(f"<a class=chip href='#{r.strip()}'>{r.strip()}</a>"
                                     for r in m.group(1).split(",")), esc)


def render_report(rep: dict) -> str:
    g = rep["grounding"]
    name = html.escape(f"{rep.get('name') or ''} ({rep.get('symbol') or ''})")
    memo = "".join(f"<p>{_chips(line)}</p>" for line in g["published"].splitlines())
    blocked = "".join(
        f"<div class=blocked><b>Blocked:</b> {html.escape(b['sentence'])}<br><span class=muted>"
        + "; ".join(f"{html.escape(n['text'])}: {n['status']}" for n in b["numbers"] if n["status"] != "verified")
        + "</span></div>" for b in g["blocked"])
    findings = "".join(
        f"<tr><td class='sev-{f['severity']}'>{f['severity']}</td><td>{html.escape(f['title'])}</td>"
        f"<td>{_chips('[' + ', '.join(f['receipts']) + ']') if f['receipts'] else ''}</td></tr>"
        for f in rep["findings"])
    rows = []
    for d in rep["receipts"]:
        r = Receipt(**d)
        src = (f"<a href='{html.escape(r.url)}' target=_blank rel=noopener>{html.escape(r.source)}</a>"
               if r.url.startswith("http") else html.escape(r.source))
        extra = f"<br><span class=muted>{html.escape(r.formula)} from {', '.join(r.inputs)}</span>" if r.formula else ""
        rows.append(f"<tr id='{r.id}'><td><b>{r.id}</b></td><td>{src}<br><code>{html.escape(r.endpoint)}</code></td>"
                    f"<td><code>{html.escape(r.field)}</code>{extra}</td><td>{html.escape(fmt_value(r))}</td>"
                    f"<td class=muted style='white-space:nowrap'>"
                    f"{html.escape(r.fetched_at.replace('T', ' ')[:16])}Z</td></tr>")
    errs = "".join(f"<li>{html.escape(e)}</li>" for e in rep["errors"] + rep.get("notes", []))
    score = f"{g['numbers_verified']}/{g['numbers_total']} numbers verified"
    body = (
        _form(rep["mint"]) +
        f"<div class=card><h2 style='margin-top:0'>{name}</h2><div class=badges>"
        f"<span class='risk-{rep['risk_level']}'>Risk: {rep['risk_level']}</span>"
        f"<span>Grounding: {score}</span><span>Writer: {html.escape(rep['memo_writer'])}</span>"
        f"<span>CoinGecko: {html.escape(rep['coingecko_mode'])}</span></div>"
        f"<div class=memo>{memo}</div>{blocked}</div>"
        f"<h2>Checks</h2><div class=card><table><tr><th>Severity</th><th>Finding</th><th>Receipts</th></tr>"
        f"{findings}</table></div>"
        f"<h2>Receipts</h2><div class=card><table><tr><th>ID</th><th>Source</th><th>Field</th><th>Value</th>"
        f"<th>Fetched (UTC)</th></tr>{''.join(rows)}</table></div>"
        + (f"<h2>Notes</h2><div class=card><ul class=muted>{errs}</ul></div>" if errs else "")
        + f"<p class=muted>Mint <code>{html.escape(rep['mint'])}</code> · generated {html.escape(rep['generated_at'])}"
          f" · <a href='/api/report/{html.escape(rep['mint'])}'>JSON</a>"
          f" · <a href='/report?mint={html.escape(rep['mint'])}&gate_test=true'>Run gate test</a></p>")
    return _page(body, f"Receipts: {rep.get('symbol') or rep['mint'][:6]}")


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return _page(_form())


@app.get("/report", response_class=HTMLResponse)
def report_page(mint: str = Query(..., min_length=32, max_length=44), gate_test: bool = False) -> str:
    mint = mint.strip()
    if not valid_mint(mint):
        return _page(_form(mint) + "<p class=sev-high>That doesn't look like a Solana mint address.</p>")
    return render_report(run_report(mint, load_settings(), gate_test=gate_test))


@app.get("/api/report/{mint}")
def report_json(mint: str) -> dict:
    if not valid_mint(mint):
        raise HTTPException(status_code=422, detail="invalid Solana mint address")
    return run_report(mint, load_settings())


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}
