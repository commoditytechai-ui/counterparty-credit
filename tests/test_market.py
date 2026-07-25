"""Tests for c1 — market data, distance-to-default, F3, and the multi-factor blend.

All offline against fixtures. The live Stooq fetch runs on your machine.
Run: python -m tests.test_market
"""

from __future__ import annotations

import math

from counterparty_credit.dtd import DTD_CAP, naive_dtd
from counterparty_credit.market import MarketData, compute_market_metrics
from counterparty_credit.methodology import Methodology
from counterparty_credit.schema import HealthResult
from counterparty_credit.score import build_health
from counterparty_credit.scoring import score_f3


# --- market metrics --------------------------------------------------------
def _alternating_series(start=100.0, r=0.02, n=120):
    """Deterministic ±r log-return walk → known annualized vol ≈ r·√252."""
    out, px = [], start
    from datetime import date, timedelta
    d0 = date(2026, 1, 1)
    for i in range(n):
        px *= math.exp(r if i % 2 == 0 else -r)
        out.append(((d0 + timedelta(days=i)).isoformat(), round(px, 4)))
    return out


def test_vol_computation():
    md = compute_market_metrics(_alternating_series(r=0.02), ticker="X")
    assert md is not None
    expected = 0.02 * math.sqrt(252)
    assert abs(md.annualized_vol - expected) < 0.01, md.annualized_vol
    assert md.n_obs >= 20


def test_too_few_points_returns_none():
    assert compute_market_metrics([("2026-01-01", 10.0)], ticker="X") is None


# --- distance-to-default ---------------------------------------------------
def test_dtd_ordering():
    strong = naive_dtd(equity_value=50e9, debt=20e9, equity_vol=0.22)
    weak = naive_dtd(equity_value=2e9, debt=9e9, equity_vol=0.70)
    assert strong.dtd > weak.dtd


def test_dtd_no_debt_caps():
    r = naive_dtd(equity_value=10e9, debt=0, equity_vol=0.3)
    assert r.dtd == DTD_CAP and r.leverage == 0.0


def test_dtd_zero_equity_none():
    assert naive_dtd(equity_value=0, debt=5e9, equity_vol=0.3) is None


# --- F3 scoring ------------------------------------------------------------
def _md(price, vol, ticker="X"):
    return MarketData(ticker=ticker, price=price, annualized_vol=vol,
                      as_of="2026-06-12", n_obs=90, source="StubFeed")


def _cf(name, items):
    """items: {concept: (value, unit, is_flow)} → companyfacts-shaped dict."""
    gaap = {}
    for concept, (val, unit, is_flow) in items.items():
        row = {"val": val, "end": "2025-12-31", "form": "10-K",
               "filed": "2026-02-20", "fy": 2025, "fp": "FY"}
        if is_flow:
            row["start"] = "2025-01-01"
        gaap[concept] = {"units": {unit: [row]}}
    return {"cik": 1, "entityName": name, "facts": {"us-gaap": gaap}}


# merchant: small equity, big debt, high vol → weak F3
MERCHANT = _cf("Merchant Power LLC", {
    "LongTermDebtNoncurrent": (8.0e9, "USD", False),
    "LongTermDebtCurrent": (1.0e9, "USD", False),
    "OperatingIncomeLoss": (1.0e9, "USD", True),
    "DepreciationDepletionAndAmortization": (0.32e9, "USD", True),
    "InterestExpense": (0.63e9, "USD", True),
    "AssetsCurrent": (3.0e9, "USD", False),
    "LiabilitiesCurrent": (3.16e9, "USD", False),
    "CommonStockSharesOutstanding": (200e6, "shares", False),
})
# utility: big equity, lower relative debt, low vol → strong F3
UTILITY = _cf("Regulated Utilities Inc.", {
    "LongTermDebtNoncurrent": (30.0e9, "USD", False),
    "LongTermDebtCurrent": (2.0e9, "USD", False),
    "OperatingIncomeLoss": (6.0e9, "USD", True),
    "DepreciationDepletionAndAmortization": (3.5e9, "USD", True),
    "InterestExpense": (1.3e9, "USD", True),
    "AssetsCurrent": (9.0e9, "USD", False),
    "LiabilitiesCurrent": (11.0e9, "USD", False),
    "CommonStockSharesOutstanding": (600e6, "shares", False),
})


def test_f3_present_and_ordered():
    from counterparty_credit.edgar import extract_financials
    m = Methodology.default()
    f3_merch = score_f3(extract_financials(MERCHANT), _md(8.0, 0.55), m)
    f3_util = score_f3(extract_financials(UTILITY), _md(80.0, 0.22), m)
    assert f3_merch and f3_util
    assert len(f3_merch.subscores) == 2 and all("StubFeed" in s.source for s in f3_merch.subscores)
    assert f3_util.score > f3_merch.score, (f3_util.score, f3_merch.score)


def test_f3_none_without_market():
    from counterparty_credit.edgar import extract_financials
    assert score_f3(extract_financials(MERCHANT), None, Methodology.default()) is None


# --- multi-factor blend ----------------------------------------------------
def test_blend_two_factors_and_weights():
    hr = build_health("merchant", MERCHANT, market=_md(8.0, 0.55))
    HealthResult.model_validate(hr.model_dump())
    ids = [f.id for f in hr.factors]
    assert ids == ["F1", "F3"]
    f1w = next(f.weight for f in hr.factors if f.id == "F1")
    # F1 0.20 + F3 0.15 present → eff F1 = 0.20/0.35 ≈ 0.571
    assert abs(f1w - 0.5714) < 0.01, f1w


def test_market_changes_score():
    with_mkt = build_health("merchant", MERCHANT, market=_md(8.0, 0.55)).score
    no_mkt = build_health("merchant", MERCHANT, market=None).score
    assert no_mkt == 40                       # F1-only unchanged
    assert with_mkt != no_mkt                 # F3 moved the composite
    # high market stress should pull the merchant down, not up
    assert with_mkt < no_mkt


def test_redistribution_when_f3_absent():
    hr = build_health("merchant", MERCHANT, market=None)
    assert [f.id for f in hr.factors] == ["F1"]
    assert hr.factors[0].weight == 1.0        # F3's weight redistributed to F1


def _main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"  ok  {t.__name__}")
    print(f"\n{len(tests)} c1 tests passed — market, DtD, F3, multi-factor blend.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
