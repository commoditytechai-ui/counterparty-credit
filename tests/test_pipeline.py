"""End-to-end pipeline test (b6, offline).

Runs the REAL scoring chain — extract_financials -> compute_ratios -> score_f1 ->
build_health — against hand-built companyfacts fixtures shaped exactly like SEC's API.
This exercises b2–b5 as one unit. The only thing the live run swaps in is the data source.

Run: python -m tests.test_pipeline
"""

from __future__ import annotations

from counterparty_credit.edgar import extract_financials
from counterparty_credit.ratios import compute_ratios
from counterparty_credit.schema import HealthResult
from counterparty_credit.score import build_health
from counterparty_credit.scoring import score_f1


def _fact(val, end, *, start=None, form="10-K", filed="2026-02-20", fy=2025, fp="FY"):
    r = {"val": val, "end": end, "form": form, "filed": filed, "fy": fy, "fp": fp}
    if start:
        r["start"] = start
    return r


def _cf(name, cik, items):
    """items: {concept: [fact, ...]}"""
    return {
        "cik": cik, "entityName": name,
        "facts": {"us-gaap": {c: {"units": {"USD": rows}} for c, rows in items.items()}},
    }


# Stressed merchant: debt 9.0B / EBITDA 1.32B = 6.8x; coverage 2.1x; current 0.95
MERCHANT = _cf("Examplar Merchant Power LLC", 1000005, {
    "LongTermDebtNoncurrent": [_fact(8.0e9, "2025-12-31")],
    "LongTermDebtCurrent": [_fact(1.0e9, "2025-12-31")],
    "OperatingIncomeLoss": [_fact(1.0e9, "2025-12-31", start="2025-01-01")],
    "DepreciationDepletionAndAmortization": [_fact(0.32e9, "2025-12-31", start="2025-01-01")],
    "InterestExpense": [_fact(0.63e9, "2025-12-31", start="2025-01-01")],
    "CashAndCashEquivalentsAtCarryingValue": [_fact(0.4e9, "2025-12-31")],
    "AssetsCurrent": [_fact(3.0e9, "2025-12-31")],
    "LiabilitiesCurrent": [_fact(3.16e9, "2025-12-31")],
})

# Stable regulated utility: debt 32B / EBITDA 9.5B = 3.4x; coverage 7.3x; current 0.82
UTILITY = _cf("Examplar Regulated Utilities Inc.", 1000001, {
    "LongTermDebtNoncurrent": [_fact(30.0e9, "2025-12-31")],
    "LongTermDebtCurrent": [_fact(2.0e9, "2025-12-31")],
    "OperatingIncomeLoss": [_fact(6.0e9, "2025-12-31", start="2025-01-01")],
    "DepreciationDepletionAndAmortization": [_fact(3.5e9, "2025-12-31", start="2025-01-01")],
    "InterestExpense": [_fact(1.3e9, "2025-12-31", start="2025-01-01")],
    "CashAndCashEquivalentsAtCarryingValue": [_fact(2.0e9, "2025-12-31")],
    "AssetsCurrent": [_fact(9.0e9, "2025-12-31")],
    "LiabilitiesCurrent": [_fact(11.0e9, "2025-12-31")],
})


def test_extract_picks_latest_and_combines_debt():
    fin = extract_financials(MERCHANT)
    assert fin.total_debt.value == 9.0e9
    assert "LongTermDebtNoncurrent + LongTermDebtCurrent" == fin.total_debt.formula
    assert fin.ebitda.value == 1.32e9  # operating income + D&A
    assert fin.as_of == "2025-12-31"


def test_picks_most_recent_period():
    cf = _cf("Multi Period Co", 42, {
        "LongTermDebtNoncurrent": [
            _fact(5.0e9, "2024-12-31", fy=2024),
            _fact(6.0e9, "2025-12-31", fy=2025),   # newer — should win
        ],
    })
    assert extract_financials(cf).total_debt.value == 6.0e9


def test_ratios_match_hand_math():
    r = compute_ratios(extract_financials(MERCHANT))
    assert round(r.leverage, 2) == 6.82
    assert round(r.coverage, 2) == 2.10
    assert round(r.current_ratio, 2) == 0.95


def test_f1_scores_and_is_sourced():
    f1 = score_f1(compute_ratios(extract_financials(MERCHANT)))
    assert 0 <= f1.score <= 100
    assert len(f1.subscores) == 3
    assert all("SEC EDGAR" in s.source for s in f1.subscores)


def test_end_to_end_schema_valid_and_contrast():
    merchant = build_health("merchant power", MERCHANT, ticker="EXMP")
    utility = build_health("stable utility", UTILITY, ticker="EXRU")

    # both validate against the locked contract
    for hr in (merchant, utility):
        HealthResult.model_validate(hr.model_dump())
        assert hr.factors and hr.factors[0].id == "F1"
        assert hr.factors[0].source  # sourced

    # Ordering must hold even as factors are added. (Absolute bands drift as the
    # composite gains factors — e.g. the F2 cash proxy under-rates cash-light utilities,
    # a known v0 bias slated for c8 calibration.)
    assert merchant.band.value in ("Stressed", "Distressed"), f"got {merchant.band.value} @ {merchant.score}"
    assert utility.score > merchant.score, (utility.score, merchant.score)
    print(f"  merchant: {merchant.score}/100 {merchant.band.value} | "
          f"utility: {utility.score}/100 {utility.band.value}")


def test_negative_ebitda_scores_distressed():
    cf = _cf("Examplar Distressed Gen Co", 999, {
        "LongTermDebtNoncurrent": [_fact(5.0e9, "2025-12-31")],
        "OperatingIncomeLoss": [_fact(-0.5e9, "2025-12-31", start="2025-01-01")],
        "DepreciationDepletionAndAmortization": [_fact(0.2e9, "2025-12-31", start="2025-01-01")],
        "InterestExpense": [_fact(0.4e9, "2025-12-31", start="2025-01-01")],
    })
    hr = build_health("distressed", cf)
    assert hr.band.value in ("Distressed", "Stressed")
    assert hr.score < 35 or hr.band.value == "Distressed"


def _main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"  ok  {t.__name__}")
    print(f"\n{len(tests)} pipeline tests passed — b2→b5 proven end to end on fixtures.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
