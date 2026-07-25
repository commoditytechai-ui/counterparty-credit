"""Counterparty Credit c1 — distance-to-default (the F3 signal).

The naive Merton predictor from Bharath & Shumway (2008). It skips the iterative Merton solve
and approximates asset volatility directly, while predicting default about as well — the right
trade for a transparent, reproducible reference model.

    σ_D ≈ 0.05 + 0.25·σ_E              (debt vol proxy)
    σ_V = (E/(E+F))·σ_E + (F/(E+F))·σ_D
    DtD = [ ln((E+F)/F) + (μ − ½σ_V²)·T ] / (σ_V·√T)

E = market cap, F = total debt (default point), σ_E = equity vol, T = 1y. Drift μ defaults to
the risk-free rate (a conservative simplification of the original's prior-year return).
Higher DtD = safer. All pure; no I/O.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

DEFAULT_RISK_FREE = 0.045
HORIZON_YEARS = 1.0
DTD_CAP = 12.0   # debt-free / near-debt-free names: clamp rather than report infinity


@dataclass(frozen=True)
class DtDResult:
    dtd: float
    asset_vol: float
    equity_vol: float
    leverage: float        # F / (E + F)


def naive_dtd(equity_value: float, debt: float, equity_vol: float, *,
              drift: float = DEFAULT_RISK_FREE, horizon: float = HORIZON_YEARS) -> DtDResult | None:
    """Naive distance-to-default. Returns None if inputs can't support a calculation."""
    E, F, sE = equity_value, debt, equity_vol
    if E <= 0 or sE <= 0:
        return None
    if F <= 0:
        # No debt to default on — maximal distance, clamped.
        return DtDResult(DTD_CAP, sE, sE, 0.0)

    V = E + F
    sigma_D = 0.05 + 0.25 * sE
    sigma_V = (E / V) * sE + (F / V) * sigma_D
    if sigma_V <= 0:
        return None

    dtd = (math.log(V / F) + (drift - 0.5 * sigma_V ** 2) * horizon) / (sigma_V * math.sqrt(horizon))
    dtd = max(min(dtd, DTD_CAP), -DTD_CAP)
    return DtDResult(dtd=dtd, asset_vol=sigma_V, equity_vol=sE, leverage=F / V)
