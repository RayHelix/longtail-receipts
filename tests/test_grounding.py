from receipts import grounding
from receipts.ledger import Ledger


def ledger():
    L = Ledger()
    L.add("CoinGecko", "/x", "price_usd", 0.000001980838, "usd")      # R1
    L.add("CoinGecko", "/x", "fdv_usd", 174302386.01, "usd")          # R2
    L.add("CoinGecko", "/x", "top_10", 40.6784, "pct")                # R3
    L.add("CoinGecko", "/x", "holders", 1015157, "count")             # R4
    L.add("CoinGecko", "/x", "chg_30d", -36.967, "pct")               # R5
    L.add("Derived", "local", "vol/liq", 0.4683, "ratio")             # R6
    L.add("Derived", "local", "age", 217.6, "days")                   # R7
    return L


def test_verified_numbers_pass():
    memo = ("Bonk trades at $0.000001981 [R1] with an FDV of $174M [R2].\n"
            "The top 10 hold 40.7% of supply [R3] across 1,015,157 holders [R4].\n"
            "It fell -37.0% over 30d [R5]; volume is 0.468x liquidity [R6] and the pool is 218 days old [R7].")
    rep = grounding.check(memo, ledger())
    assert rep.numbers_total == 7 and rep.numbers_verified == 7
    assert rep.blocked == [] and rep.score == 1.0


def test_uncited_number_is_blocked():
    rep = grounding.check("Liquidity is about $5M.\nFDV is $174M [R2].", ledger())
    assert [b.sentence for b in rep.blocked] == ["Liquidity is about $5M."]
    assert rep.blocked[0].numbers[0].status == "uncited"
    assert rep.published == "FDV is $174M [R2]."


def test_wrong_value_with_real_citation_is_blocked():
    rep = grounding.check("FDV is $250M [R2].", ledger())
    assert rep.blocked and rep.blocked[0].numbers[0].status == "mismatch"


def test_unit_must_match():
    # 40.7 is the top-10 percentage; stating it as dollars must not verify
    rep = grounding.check("Holders hold $40.7 [R3].", ledger())
    assert rep.blocked[0].numbers[0].status == "mismatch"


def test_sign_matters():
    rep = grounding.check("It rose 37.0% over 30d [R5].", ledger())
    assert rep.blocked, "a positive number must not verify against a negative receipt"


def test_windows_ranks_dates_and_receipted_names_are_not_claims():
    L = ledger()
    L.add("CoinGecko", "/pools", "top_pool.name", "Bonk / SOL 0.25%", "text")   # a real, receipted name
    memo = ('Over 24h and 7d, the top 10 holders and the "Bonk / SOL 0.25%" pool on Token-2022 '
            'since 2026-05-01 are unchanged.')
    rep = grounding.check(memo, L)
    assert rep.numbers_total == 0 and rep.blocked == []


def test_numbers_inside_double_quotes_are_still_claims():
    # quoting must not be a way to smuggle an unsupported number past the gate
    rep = grounding.check('An insider said "liquidity is $50M and rising".', ledger())
    assert rep.numbers_total == 1 and rep.blocked
    assert rep.blocked[0].numbers[0].status == "uncited"
    # a quoted name that is NOT a receipt value is treated the same way
    rep2 = grounding.check('The "Bonk / SOL 0.25%" pool is deep.', ledger())
    assert rep2.blocked and rep2.blocked[0].numbers[0].text == "0.25%"
    # and a quoted number with a matching citation still verifies
    rep3 = grounding.check('The memo says "FDV $174M" [R2].', ledger())
    assert rep3.numbers_verified == 1 and not rep3.blocked


def test_multi_citation_and_decimal_sentences():
    rep = grounding.check("Price $0.000001981 and FDV $174M [R1, R2]. Next sentence has none.", ledger())
    assert rep.numbers_verified == 2 and not rep.blocked
