"""FastAPI web app: paste a Solana mint, get a memo where every number has a receipt."""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import secrets
from collections import OrderedDict
from threading import Lock

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import grounding
from .agent import run_report, valid_mint
from .config import load_dotenv, load_settings
from .ledger import Ledger, Receipt
from .memo import fmt_value

# Recent reports (with raw evidence) for the gate playground and evidence download.
_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_CACHE_MAX = 64
_LOCK = Lock()


def _remember(rep: dict) -> None:
    with _LOCK:
        _CACHE[rep["report_id"]] = rep
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


def _recall(report_id: str) -> dict:
    with _LOCK:
        rep = _CACHE.get(report_id)
    if rep is None:
        raise HTTPException(status_code=404, detail="report expired; run the token again")
    return rep


# --- receipts signing ---------------------------------------------------------
# The playground never trusts receipts sent by the browser on their own. The page
# carries the server's receipts together with an HMAC; a request is accepted only if
# the HMAC verifies with this server's key. Set RECEIPTS_SIGNING_KEY so every
# instance shares the key; otherwise each process uses its own random key, and
# a request can only be verified by the process that rendered the page.
load_dotenv()  # .env must be loaded before the key is read
_ENV_KEY = (os.getenv("RECEIPTS_SIGNING_KEY") or "").strip()
_SIGNING_KEY = _ENV_KEY.encode() if _ENV_KEY else secrets.token_bytes(32)
SIGNING_KEY_SOURCE = "configured" if _ENV_KEY else "per-process"   # never expose the key itself


def receipts_text(receipts: list[dict]) -> str:
    """Exact JSON text the page carries. The browser sends it back untouched (never re-serialised),
    so values such as 64-bit integer supplies survive byte-for-byte."""
    return json.dumps(receipts, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sign_receipts(report_id: str, text: str) -> str:
    msg = f"{report_id}\n{text}".encode("utf-8")
    return hmac.new(_SIGNING_KEY, msg, hashlib.sha256).hexdigest()


def _signature_ok(report_id: str, text: str, sig: str) -> bool:
    return bool(sig) and hmac.compare_digest(sign_receipts(report_id, text), sig)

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
.risk-INCOMPLETE{background:#eef0f3;color:var(--muted)}
.memo p{margin:0 0 8px}.chip{font:12px ui-monospace,Consolas,monospace;padding:1px 5px;border-radius:5px;background:#eef1fb;color:var(--acc);text-decoration:none}
.blocked{border-left:3px solid var(--bad);padding:6px 10px;margin:6px 0;background:#fff7f6;font-size:14px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
td code{font-size:12px}.sev-high{color:var(--bad);font-weight:600}.sev-medium{color:var(--warn);font-weight:600}
.sev-ok{color:var(--ok)}.muted{color:var(--muted);font-size:13px}footer{margin-top:30px;color:var(--muted);font-size:13px}
tr:target{background:#fff9db}.scroll{overflow-x:auto}
textarea{width:100%;min-height:150px;padding:10px;border:1px solid var(--line);border-radius:8px;font:14px/1.5 ui-monospace,Consolas,monospace}
.res{margin-top:10px;font-size:14px}.res div{padding:6px 10px;margin:4px 0;border-radius:6px}
.v{background:#e8f5ee;border-left:3px solid var(--ok)}.x{background:#fff7f6;border-left:3px solid var(--bad)}
.why{display:block;color:var(--muted);font-size:12px}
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
            f"<form action='/report' onsubmit=\"var b=this.querySelector('button');b.disabled=true;"
            f"b.textContent='Gathering evidence…'\"><input type=text name=mint "
            f"placeholder='Solana token mint address' value='{html.escape(value)}' required>"
            f"<button>Check token</button></form>"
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
        if r.formula:
            extra = (f"<br><span class=muted>{html.escape(r.formula)}"
                     f"{' from ' + ', '.join(r.inputs) if r.inputs else ''}</span>")
        elif r.response_sha256:
            extra = f"<br><span class=muted title='SHA-256 of the raw response'>sha256 {r.response_sha256[:12]}…</span>"
        else:
            extra = ""
        when = html.escape(r.fetched_at.replace("T", " ")[:16]) + "Z"
        rows.append(f"<tr id='{r.id}'><td><b>{r.id}</b></td><td>{src}<br><code>{html.escape(r.endpoint)}</code>"
                    f"<br><span class=muted>{when}</span></td>"
                    f"<td><code>{html.escape(r.field)}</code>{extra}</td><td>{html.escape(fmt_value(r))}</td></tr>")
    errs = "".join(f"<li>{html.escape(e)}</li>" for e in rep["errors"] + rep.get("notes", []))
    score = f"{g['numbers_verified']}/{g['numbers_total']} numbers verified"
    body = (
        _form(rep["mint"]) +
        f"<div class=card><h2 style='margin-top:0'>{name}</h2><div class=badges>"
        f"<span class='risk-{rep['risk_level']}'>Risk: {rep['risk_level']}</span>"
        f"<span>Grounding: {score}</span><span>Writer: {html.escape(rep['memo_writer'])}</span>"
        f"<span>CoinGecko: {html.escape(rep['coingecko_mode'])}</span>"
        + (f"<span class='risk-ELEVATED' title='{html.escape('; '.join(rep['partial_evidence']))}'>"
           f"Partial evidence: {len(rep['partial_evidence'])} source(s) unavailable, see Notes</span>"
           if rep.get("partial_evidence") else "") +
        "</div>"
        f"<div class=memo>{memo}</div>{blocked}</div>"
        + _playground(rep) +
        f"<h2>Checks</h2><div class='card scroll'><table><tr><th>Severity</th><th>Finding</th><th>Receipts</th></tr>"
        f"{findings}</table></div>"
        f"<h2>Receipts</h2><div class='card scroll'><table><tr><th>ID</th><th>Source · fetched (UTC)</th>"
        f"<th>JSON pointer / provenance</th><th>Value</th></tr>{''.join(rows)}</table></div>"
        + (f"<h2>Notes</h2><div class=card><ul class=muted>{errs}</ul></div>" if errs else "")
        + f"<p class=muted>Mint <code>{html.escape(rep['mint'])}</code> · generated {html.escape(rep['generated_at'])}"
          f" · <a href='/api/report/{html.escape(rep['mint'])}'>JSON</a>"
          f" · <a href='/api/evidence/{rep['report_id']}?mint={html.escape(rep['mint'])}'>Evidence bundle</a>"
          f" (verify offline: <code>python -m receipts verify bundle.json</code>)"
          f" · <a href='/report?mint={html.escape(rep['mint'])}&gate_test=true'>Run gate test</a></p>")
    return _page(body, f"Receipts: {rep.get('symbol') or rep['mint'][:6]}")


def _playground(rep: dict) -> str:
    rid = rep["report_id"]
    text = html.escape(rep["grounding"]["published"])
    # The page carries its own receipts, so the check works even on stateless/serverless
    # hosting where the follow-up request may reach an instance without this report cached.
    text_r = receipts_text(rep["receipts"])
    payload = {"receipts_text": text_r, "sig": sign_receipts(rid, text_r)}
    receipts_json = json.dumps(payload).replace("</", "<\\/")
    return (
        f"<script type='application/json' id=rcpts>{receipts_json}</script>"
        "<h2>Try to fool the gate</h2><div class=card><p class=muted style='margin-top:0'>"
        "Edit the memo: change a number, delete a citation, or add a claim. The gate re-checks it "
        "against this report's receipts.</p>"
        f"<textarea id=gt aria-label='Memo text to check'>{text}</textarea>"
        "<p><button id=gb type=button>Check with the gate</button> <span id=gs class=muted></span></p>"
        "<div id=go class=res></div></div>"
        "<script>(function(){var b=document.getElementById('gb'),t=document.getElementById('gt'),"
        "o=document.getElementById('go'),s=document.getElementById('gs');"
        "b.onclick=function(){s.textContent='Checking…';"
        f"fetch('/api/gate/{rid}',{{method:'POST',headers:{{'Content-Type':'application/json'}},"
        "body:(function(){var p=JSON.parse(document.getElementById('rcpts').textContent);"
        "return JSON.stringify({text:t.value,receipts_text:p.receipts_text,sig:p.sig});})()})"
        ".then(function(r){return r.json().then(function(d){"
        "if(!r.ok){s.textContent=d.detail||'error';return;}"
        "s.textContent=d.numbers_verified+'/'+d.numbers_total+' numbers verified, '+d.blocked+' sentence(s) blocked'"
        "+(d.receipts_source==='signed-page'?' (receipts authenticated by server signature)':'');"
        "o.innerHTML='';d.sentences.forEach(function(x){var e=document.createElement('div');"
        "e.className=x.ok?'v':'x';e.textContent=(x.ok?'✓ ':'✗ BLOCKED: ')+x.sentence;"
        "x.numbers.filter(function(n){return n.status!=='verified'}).forEach(function(n){"
        "var w=document.createElement('span');w.className='why';"
        "w.textContent=n.text+' → '+(n.status==='uncited'?'no receipt cited':'does not match the cited receipt(s)');"
        "e.appendChild(w);});o.appendChild(e);});});});};})();</script>")


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return _page(_form())


@app.get("/report", response_class=HTMLResponse)
def report_page(mint: str = Query(..., min_length=32, max_length=44), gate_test: bool = False) -> str:
    mint = mint.strip()
    if not valid_mint(mint):
        return _page(_form(mint) + "<p class=sev-high>That doesn't look like a Solana mint address.</p>")
    rep = run_report(mint, load_settings(), gate_test=gate_test, include_raw=True)
    _remember(rep)
    return render_report(rep)


@app.get("/api/report/{mint}")
def report_json(mint: str) -> dict:
    if not valid_mint(mint):
        raise HTTPException(status_code=422, detail="invalid Solana mint address")
    rep = run_report(mint, load_settings(), include_raw=True)
    _remember(rep)
    return {k: v for k, v in rep.items() if k != "raw"}


class GateRequest(BaseModel):
    text: str = Field(..., max_length=20_000)
    # Optional: the report's receipts as embedded in the page plus the server's HMAC over
    # them (stateless hosting fallback). Unsigned or altered receipts are rejected.
    receipts_text: str | None = Field(default=None, max_length=400_000)
    sig: str | None = Field(default=None, max_length=128)


@app.post("/api/gate/{report_id}")
def gate_check(report_id: str, req: GateRequest) -> dict:
    with _LOCK:
        rep = _CACHE.get(report_id)
    if rep is not None:
        receipts, source = rep["receipts"], "server"          # server copy wins; client data ignored
    elif req.receipts_text is not None:
        if not _signature_ok(report_id, req.receipts_text, req.sig or ""):
            raise HTTPException(status_code=409, detail=(
                "These receipts could not be authenticated by this server instance "
                "(missing or invalid signature). Reload the report and try again."))
        try:
            receipts = json.loads(req.receipts_text)
        except ValueError as e:
            raise HTTPException(status_code=422, detail="invalid receipts") from e
        source = "signed-page"
    else:
        raise HTTPException(status_code=404, detail="report expired; run the token again")
    try:
        ledger = Ledger.from_list(receipts)
    except TypeError as e:
        raise HTTPException(status_code=422, detail=f"invalid receipts: {e}") from e
    res = grounding.check(req.text, ledger)
    return {
        "receipts_source": source,
        "numbers_total": res.numbers_total,
        "numbers_verified": res.numbers_verified,
        "blocked": len(res.blocked),
        "sentences": [{"sentence": s.sentence, "ok": s.ok,
                       "numbers": [{"text": n.text, "status": n.status, "matched": n.matched} for n in s.numbers]}
                      for s in res.sentences],
    }


@app.get("/api/evidence/{report_id}")
def evidence(report_id: str, mint: str | None = None) -> JSONResponse:
    with _LOCK:
        rep = _CACHE.get(report_id)
    if rep is None:
        if not mint or not valid_mint(mint):
            raise HTTPException(status_code=404, detail="report expired; run the token again")
        # Stateless hosting: regenerate a fresh, self-consistent bundle for this mint.
        rep = run_report(mint, load_settings(), include_raw=True)
        _remember(rep)
    name = f"receipts-{(rep.get('symbol') or rep['mint'][:6]).lower()}-{report_id}.json"
    return JSONResponse(json.loads(json.dumps(rep, default=str)),
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/healthz")
def healthz() -> dict:
    # signing_key tells operators whether instances share a key; the key itself is never exposed
    return {"ok": True, "signing_key": SIGNING_KEY_SOURCE}
