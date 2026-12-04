"""CLI.

  python -m receipts report <MINT> [--json] [--writer deterministic|claude] [--bundle FILE] [--gate-test]
  python -m receipts verify FILE          # offline: re-hash raw responses, re-derive receipts, re-run gate
  python -m receipts watch <MINT> [<MINT> ...] [--interval 300] [--once]
  python -m receipts serve [--port 8000]
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import load_settings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="receipts")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report", help="one due-diligence report")
    r.add_argument("mint")
    r.add_argument("--json", action="store_true", help="print the full JSON report")
    r.add_argument("--writer", choices=["deterministic", "claude"])
    r.add_argument("--bundle", metavar="FILE", help="also save an evidence bundle (raw responses + hashes)")
    r.add_argument("--gate-test", action="store_true", help="inject two false sentences to demo the gate")
    v = sub.add_parser("verify", help="verify an evidence bundle offline (no network)")
    v.add_argument("bundle")
    w = sub.add_parser("watch", help="autonomous watch: alert on changes, never trade")
    w.add_argument("mints", nargs="+")
    w.add_argument("--interval", type=int, default=300, help="seconds between runs (min 60)")
    w.add_argument("--once", action="store_true", help="run one cycle and exit")
    sv = sub.add_parser("serve", help="run the web app")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args(argv)
    s = load_settings()

    if a.cmd == "report":
        from .agent import run_report
        rep = run_report(a.mint, s, writer=a.writer, gate_test=a.gate_test, include_raw=bool(a.bundle))
        if a.bundle:
            with open(a.bundle, "w", encoding="utf-8") as fh:
                json.dump(rep, fh, indent=1, default=str)
            print(f"evidence bundle written to {a.bundle} (verify with: python -m receipts verify {a.bundle})",
                  file=sys.stderr)
            rep.pop("raw", None)
        if a.json:
            print(json.dumps(rep, indent=2, default=str))
            return 0
        g = rep["grounding"]
        print(f"{rep.get('name')} ({rep.get('symbol')}) | risk {rep['risk_level']} | "
              f"grounding {g['numbers_verified']}/{g['numbers_total']} | writer {rep['memo_writer']}\n")
        print(g["published"])
        for b in g["blocked"]:
            print(f"\nBLOCKED: {b['sentence']}")
        print("\nReceipts:")
        for rc in rep["receipts"]:
            print(f"  {rc['id']:>4}  {rc['source']} {rc['endpoint']}  {rc['field']} = {rc['value']}")
        for e in rep["errors"] + rep["notes"]:
            print(f"note: {e}", file=sys.stderr)
        return 0
    if a.cmd == "verify":
        from .verify import verify_file
        res = verify_file(a.bundle)
        print(res.summary())
        return 0 if res.ok else 1
    if a.cmd == "watch":
        from .watch import watch_loop
        watch_loop(a.mints, a.interval, s, once=a.once)
        return 0
    if a.cmd == "serve":
        import uvicorn
        uvicorn.run("receipts.app:app", host=a.host, port=a.port)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
