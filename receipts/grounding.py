"""The grounding gate.

Every number in a memo must sit in a sentence that cites at least one receipt
([R3] or [R3, R7]) whose value matches the number, with a compatible unit.
Sentences that fail are blocked from the published memo and reported.
This runs after generation, for deterministic and LLM-written memos alike.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .ledger import Ledger

CITE_RE = re.compile(r"\[(R\d+(?:\s*,\s*R?\d+)*)\]")
NUM_RE = re.compile(
    r"(?P<sign>(?<![A-Za-z0-9])[-−])?(?P<cur>\$)?(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<suf>[kKmMbBtT]|bn|mn)(?![A-Za-z]))?\s?(?P<pct>%)?(?P<x>x(?![A-Za-z]))?"
)
SUFFIX = {"k": 1e3, "m": 1e6, "mn": 1e6, "b": 1e9, "bn": 1e9, "t": 1e12}
# Not claims: ISO dates/times, time windows (24h, 7d, 30-day), list ranks (top 10, top-10)
QUOTED_RE = re.compile(r'"([^"]*)"')
IGNORE_RES = [
    re.compile(r"\bToken-2022\b"),
    re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?Z?)?"),
    re.compile(r"\b\d+(?:h|d)\b", re.I),                     # 24h, 7d, 30d windows
    re.compile(r"\b\d+-(?:day|hour)\b", re.I),               # 30-day window
    re.compile(r"\btop[\s-]\d+\b", re.I),                    # rank labels
]
REL_TOL = 0.011   # displayed values are rounded to ~3 significant figures


@dataclass
class NumberCheck:
    text: str
    value: float
    unit: str
    status: str            # verified | uncited | mismatch
    matched: str = ""


@dataclass
class SentenceCheck:
    sentence: str
    cited: list[str]
    numbers: list[NumberCheck] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(n.status == "verified" for n in self.numbers)


@dataclass
class GroundingReport:
    published: str
    blocked: list[SentenceCheck]
    sentences: list[SentenceCheck]
    numbers_total: int
    numbers_verified: int

    @property
    def score(self) -> float:
        return 1.0 if self.numbers_total == 0 else self.numbers_verified / self.numbers_total

    def to_dict(self) -> dict:
        return {
            "published": self.published,
            "score": round(self.score, 4),
            "numbers_total": self.numbers_total,
            "numbers_verified": self.numbers_verified,
            "blocked": [asdict(s) for s in self.blocked],
        }


def split_sentences(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # split on sentence end followed by space + capital/[ / bullet, not inside decimals
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\[\(\-•*])", line)
        out.extend(p.strip() for p in parts if p.strip())
    return out


def _unit_of(m: re.Match) -> str:
    if m.group("cur"):
        return "usd"
    if m.group("pct"):
        return "pct"
    if m.group("x"):
        return "ratio"
    return "plain"


def _value_of(m: re.Match) -> float:
    v = float(m.group("num").replace(",", ""))
    suf = (m.group("suf") or "").lower()
    sign = -1.0 if m.group("sign") else 1.0
    return sign * v * SUFFIX.get(suf, 1.0)


def _compatible(num_unit: str, rec_unit: str) -> bool:
    if num_unit == "plain":
        return rec_unit in {"count", "tokens", "ratio", "days", "score"}
    return num_unit == rec_unit


def _matches(v: float, target: float) -> bool:
    if target == 0:
        return abs(v) < 1e-12
    return abs(v - target) <= REL_TOL * abs(target)


def check(memo: str, ledger: Ledger) -> GroundingReport:
    # Quoted text is skipped only when it is exactly a text value we hold a receipt for
    # (e.g. a pool name such as "SOL / USDC 0.25%"). Any other quoted number is a claim.
    names = {str(r.value).strip() for r in ledger.receipts if r.unit == "text" and r.value is not None}
    sentences: list[SentenceCheck] = []
    for s in split_sentences(memo):
        cited = []
        for grp in CITE_RE.findall(s):
            cited += ["R" + c.strip().lstrip("Rr") for c in grp.split(",")]
        body = CITE_RE.sub(" ", s)
        body = QUOTED_RE.sub(lambda m: " " if m.group(1).strip() in names else f" {m.group(1)} ", body)
        for rx in IGNORE_RES:
            body = rx.sub(" ", body)
        sc = SentenceCheck(sentence=s, cited=cited)
        for m in NUM_RE.finditer(body):
            if not m.group("num"):
                continue
            unit, value = _unit_of(m), _value_of(m)
            nc = NumberCheck(text=m.group(0).strip(), value=value, unit=unit, status="uncited")
            if cited:
                nc.status = "mismatch"
                for rid in cited:
                    rec = ledger.get(rid)
                    if rec is None or rec.numeric is None or not _compatible(unit, rec.unit):
                        continue
                    if _matches(value, rec.numeric):
                        nc.status, nc.matched = "verified", rid
                        break
            sc.numbers.append(nc)
        sentences.append(sc)

    published = "\n".join(s.sentence for s in sentences if s.ok)
    blocked = [s for s in sentences if not s.ok]
    total = sum(len(s.numbers) for s in sentences)
    verified = sum(1 for s in sentences for n in s.numbers if n.status == "verified")
    return GroundingReport(published, blocked, sentences, total, verified)
