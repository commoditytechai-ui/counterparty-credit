"""Tests for F2 (liquidity proxy) and F5 (event/news deduction model).

Offline. Live price/news feeds run on your machine.
Run: python -m tests.test_f2_f5
"""

from __future__ import annotations

from counterparty_credit.edgar import extract_financials
from counterparty_credit.methodology import Methodology
from counterparty_credit.scoring import score_f2, score_f5


def _cf(items):
    gaap = {}
    for concept, (val, unit, flow) in items.items():
        row = {"val": val, "end": "2025-12-31", "form": "10-K", "filed": "2026-02-20",
               "fy": 2025, "fp": "FY"}
        if flow:
            row["start"] = "2025-01-01"
        gaap[concept] = {"units": {unit: [row]}}
    return {"cik": 1, "entityName": "Co", "facts": {"us-gaap": gaap}}


M = Methodology.default()


# --- F2 --------------------------------------------------------------------
def test_f2_scores_and_sourced():
    fin = extract_financials(_cf({
        "CashAndCashEquivalentsAtCarryingValue": (2.0e9, "USD", False),
        "LongTermDebtNoncurrent": (5.0e9, "USD", False),
        "LiabilitiesCurrent": (3.0e9, "USD", False),
    }))
    f2 = score_f2(fin, M)
    assert f2 is not None and len(f2.subscores) == 2
    assert all("SEC EDGAR" in s.source for s in f2.subscores)
    assert 0 <= f2.score <= 100


def test_f2_none_without_cash():
    fin = extract_financials(_cf({"LongTermDebtNoncurrent": (5.0e9, "USD", False)}))
    assert score_f2(fin, M) is None


def test_f2_more_cash_scores_higher():
    lean = extract_financials(_cf({
        "CashAndCashEquivalentsAtCarryingValue": (0.2e9, "USD", False),
        "LongTermDebtNoncurrent": (9.0e9, "USD", False),
    }))
    flush = extract_financials(_cf({
        "CashAndCashEquivalentsAtCarryingValue": (4.0e9, "USD", False),
        "LongTermDebtNoncurrent": (9.0e9, "USD", False),
    }))
    assert score_f2(flush, M).score > score_f2(lean, M).score


# --- F5 --------------------------------------------------------------------
def test_f5_no_events_holds_base():
    f5 = score_f5(["Company opens new regional office", "Quarterly earnings in line"], "feed", M)
    assert f5.score == int(M.f5_base)


def test_f5_negative_event_subtracts():
    f5 = score_f5(["Agency announces downgrade of Examplar Power"], "feed", M)
    assert f5.score == int(M.f5_base) - 15


def test_f5_positive_event_adds():
    f5 = score_f5(["Examplar completes refinancing of revolver"], "feed", M)
    assert f5.score == int(M.f5_base) + 8


def test_f5_mixed_and_clamped():
    mixed = score_f5(["downgrade and covenant breach reported; going concern doubt"], "feed", M)
    assert mixed.score == max(0, int(M.f5_base) - 15 - 30 - 30)  # clamps at 0
    assert mixed.score == 0


def test_f5_empty_none():
    assert score_f5([], "feed", M) is None


def _main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"  ok  {t.__name__}")
    print(f"\n{len(tests)} F2/F5 tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
