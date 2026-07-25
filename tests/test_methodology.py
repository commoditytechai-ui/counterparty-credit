"""Tests for the Methodology config object.

Proves three things that matter for "change it later" and "bring your own methodology":
  1. the reference default reproduces P2's exact numbers
  2. a custom methodology (worksheet JSON) actually changes the result
  3. operator config (CCR_METHODOLOGY env) loads a custom methodology

Run: python -m tests.test_methodology
"""

from __future__ import annotations

import json
import os
import tempfile

from counterparty_credit.methodology import Methodology, active
from counterparty_credit.schema import Band
from counterparty_credit.score import build_health


def _fact(val, end, *, start=None, form="10-K", filed="2026-02-20", fy=2025, fp="FY"):
    r = {"val": val, "end": end, "form": form, "filed": filed, "fy": fy, "fp": fp}
    if start:
        r["start"] = start
    return r


def _cf(name, items):
    return {"cik": 1, "entityName": name,
            "facts": {"us-gaap": {c: {"units": {"USD": rows}} for c, rows in items.items()}}}


# Merchant: 9.0B debt / 1.32B EBITDA = 6.8x; coverage 2.1x; current 0.95  → 40 / Stressed
MERCHANT = _cf("Examplar Merchant Power LLC", {
    "LongTermDebtNoncurrent": [_fact(8.0e9, "2025-12-31")],
    "LongTermDebtCurrent": [_fact(1.0e9, "2025-12-31")],
    "OperatingIncomeLoss": [_fact(1.0e9, "2025-12-31", start="2025-01-01")],
    "DepreciationDepletionAndAmortization": [_fact(0.32e9, "2025-12-31", start="2025-01-01")],
    "InterestExpense": [_fact(0.63e9, "2025-12-31", start="2025-01-01")],
    "AssetsCurrent": [_fact(3.0e9, "2025-12-31")],
    "LiabilitiesCurrent": [_fact(3.16e9, "2025-12-31")],
})


def test_default_band_and_metrics():
    m = Methodology.default()
    assert m.band_for(76) == Band.STABLE
    assert m.band_for(40) == Band.STRESSED
    assert m.band_for(95) == Band.STRONG
    lev = m.metric("F1", "leverage")
    assert lev and lev.weight == 0.45 and lev.anchors[0] == (2.0, 95)


def test_default_reproduces_p2():
    hr = build_health("merchant", MERCHANT, methodology=Methodology.default())
    assert hr.score == 40 and hr.band == Band.STRESSED
    assert hr.methodology_version.startswith("tenor-")


def test_band_override_changes_band():
    # Lower the Watch floor so a 40 now reads Watch instead of Stressed.
    custom = Methodology.from_worksheet({
        "version": "loose-bands",
        "bands": [
            {"name": "Strong", "min": 80, "action": ""},
            {"name": "Stable", "min": 65, "action": ""},
            {"name": "Watch", "min": 38, "action": ""},
            {"name": "Stressed", "min": 20, "action": ""},
            {"name": "Distressed", "min": 0, "action": ""},
        ],
    })
    hr = build_health("merchant", MERCHANT, methodology=custom)
    assert hr.score == 40                      # score unchanged
    assert hr.band == Band.WATCH               # band moved
    assert hr.methodology_version == "loose-bands"


def test_curve_override_changes_score():
    # A lenient leverage curve should lift the merchant's composite above the reference 40.
    custom = Methodology.from_worksheet({
        "curves": {"F1": {"metrics": [
            {"anchors": [["4", "90"], ["7", "80"], ["10", "70"]]},  # leverage: much kinder
        ]}},
    })
    hr = build_health("merchant", MERCHANT, methodology=custom)
    assert hr.score > 40, f"expected lenient curve to raise score, got {hr.score}"


def test_inherits_unspecified_fields():
    ref = Methodology.default()
    custom = Methodology.from_worksheet({"staleness_days": 200})
    assert custom.staleness_days == 200
    assert custom.disclaimer == ref.disclaimer          # inherited
    assert custom.factors["F1"].metrics[0].anchors == ref.factors["F1"].metrics[0].anchors


def test_operator_config_via_env():
    spec = {"version": "ops-config", "staleness_days": 123}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(spec, f)
        path = f.name
    try:
        os.environ["CCR_METHODOLOGY"] = path
        m = active()
        assert m.version == "ops-config" and m.staleness_days == 123
    finally:
        os.environ.pop("CCR_METHODOLOGY", None)
        os.unlink(path)
    assert active().version == Methodology.default().version  # back to reference


def test_locked_file_matches_reference():
    """The committed docs/methodology-c0.json must reproduce the code reference exactly."""
    from pathlib import Path
    p = Path(__file__).resolve().parent.parent / "docs" / "methodology-c0.json"
    locked = Methodology.load(p)
    ref = Methodology.default()
    assert locked.version == ref.version, "locked file drifted from code reference version"
    hr_locked = build_health("merchant", MERCHANT, methodology=locked)
    hr_ref = build_health("merchant", MERCHANT, methodology=ref)
    assert hr_locked.score == hr_ref.score == 40
    assert hr_locked.band == hr_ref.band == Band.STRESSED


def _main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"  ok  {t.__name__}")
    print(f"\n{len(tests)} methodology tests passed — config-driven, custom overrides work.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
