"""Tenor b4 — scoring engine v0 (F1: balance-sheet strength).

Transparent and rules-based: each ratio maps to a 0–100 sub-score via piecewise-linear
interpolation between anchor points, then the sub-scores blend by weight into F1.

Curves and weights are no longer constants — they're read from a Methodology config object
(`Methodology.default()` is the reference). Same numbers, now swappable. P3 factors and any
user-supplied methodology read from the same place.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from counterparty_credit.methodology import Methodology
from counterparty_credit.ratios import Ratios


@lru_cache(maxsize=256)
def _event_re(key: str) -> re.Pattern:
    """Word-boundary matcher for an F5 event key. Leading boundary is required; a short
    trailing suffix (s / ed / d) is allowed so plurals and past tense still match."""
    return re.compile(r"\b" + re.escape(key) + r"(?:s|ed|d)?\b")


def _interp(x: float, pts: tuple[tuple[float, float], ...]) -> float:
    p = sorted(pts)
    if x <= p[0][0]:
        return p[0][1]
    if x >= p[-1][0]:
        return p[-1][1]
    for (x0, s0), (x1, s1) in zip(p, p[1:]):
        if x0 <= x <= x1:
            t = (x - x0) / (x1 - x0)
            return s0 + t * (s1 - s0)
    return p[-1][1]  # unreachable


@dataclass(frozen=True)
class SubScore:
    label: str
    ratio_text: str
    score: int
    weight: float
    source: str


@dataclass(frozen=True)
class F1Result:
    score: int
    subscores: list[SubScore]
    value_text: str
    source: str
    note: str


FactorScore = F1Result  # generic alias — every factor scorer returns this shape

# Below this, a computed leverage almost certainly reflects a missing/mistagged debt figure
# rather than a genuinely unlevered balance sheet. Real operating companies in this universe
# carry debt; a sub-0.3x reading is a data gap, not a credit strength.
_MIN_PLAUSIBLE_LEVERAGE = 0.3


def score_f1(r: Ratios, methodology: Methodology | None = None) -> F1Result:
    m = methodology or Methodology.default()
    lev = m.metric("F1", "leverage")
    cov = m.metric("F1", "coverage")
    liq = m.metric("F1", "liquidity")
    subs: list[SubScore] = []

    # Leverage
    debt_unverified = False
    if r.ebitda_negative and lev:
        subs.append(SubScore(lev.label, "EBITDA negative", 6, lev.weight,
                             r.ebitda_src.source if r.ebitda_src else "SEC EDGAR"))
    elif r.leverage is not None and r.leverage < _MIN_PLAUSIBLE_LEVERAGE and lev:
        # A near-zero leverage is almost never real: it means the debt figure came back
        # missing or mistagged and computed as ~0. Scoring that as pristine (top of the curve)
        # is exactly what rated Williams 80 on a phantom 0.0x. Withhold the leverage sub-score
        # rather than reward absent data — its weight redistributes to the ratios that did
        # compute, and the note flags the gap.
        debt_unverified = True
    elif r.leverage is not None and lev:
        subs.append(SubScore(lev.label, f"{r.leverage:.1f}x",
                             round(_interp(r.leverage, lev.anchors)), lev.weight,
                             r.debt_src.source if r.debt_src else "SEC EDGAR"))

    # Coverage
    if r.ebitda_negative and cov:
        subs.append(SubScore(cov.label, "EBITDA negative", 6, cov.weight,
                             r.interest_src.source if r.interest_src else "SEC EDGAR"))
    elif r.coverage is not None and cov:
        subs.append(SubScore(cov.label, f"{r.coverage:.1f}x",
                             round(_interp(r.coverage, cov.anchors)), cov.weight,
                             r.interest_src.source if r.interest_src else "SEC EDGAR"))

    # Liquidity
    if r.current_ratio is not None and liq:
        subs.append(SubScore(liq.label, f"{r.current_ratio:.2f}",
                             round(_interp(r.current_ratio, liq.anchors)), liq.weight,
                             r.ca_src.source if r.ca_src else "SEC EDGAR"))

    if not subs:
        return F1Result(0, [], "insufficient data", "SEC EDGAR",
                        "Not enough cleanly-tagged financials to score F1.")

    tw = sum(s.weight for s in subs)
    composite = round(sum(s.score * s.weight for s in subs) / tw)
    value_text = " · ".join(f"{s.label.split(' (')[0]} {s.ratio_text}" for s in subs)
    source = "; ".join(sorted({s.source for s in subs}))
    note = _f1_note(composite, r)
    if debt_unverified:
        note = ("Debt figure missing or untagged in this filing — leverage excluded from the "
                "score rather than assumed zero. " + note)
    return F1Result(composite, subs, value_text, source, note)


def _f1_note(score: int, r: Ratios) -> str:
    if r.ebitda_negative:
        return "Negative EBITDA — balance-sheet coverage cannot be sustained from operations."
    if score >= 80:
        return "Investment-grade leverage and comfortable coverage."
    if score >= 65:
        return "Solid balance sheet; leverage and coverage in a healthy range."
    if score >= 50:
        return "Moderate leverage; coverage adequate but not generous."
    if score >= 35:
        return "Elevated leverage and/or thin coverage — a balance-sheet to watch."
    return "Stretched balance sheet: high leverage with weak coverage."


# --- F3: market-implied risk (distance-to-default) -------------------------
def score_f3(financials, market, methodology: Methodology | None = None) -> FactorScore | None:
    """Score F3 from market data + the EDGAR debt figure. None if inputs are insufficient."""
    from counterparty_credit.dtd import naive_dtd  # local import avoids a cycle

    m = methodology or Methodology.default()
    dtd_m = m.metric("F3", "dtd")
    vol_m = m.metric("F3", "vol")
    if market is None or financials.shares_outstanding is None or financials.total_debt is None:
        return None
    if not dtd_m or not vol_m:
        return None

    equity_value = financials.shares_outstanding.value * market.price
    debt = financials.total_debt.value
    res = naive_dtd(equity_value, debt, market.annualized_vol)
    if res is None:
        return None

    subs = [
        SubScore(dtd_m.label, f"{res.dtd:.1f}σ",
                 round(_interp(res.dtd, dtd_m.anchors)), dtd_m.weight, market.source_text),
        SubScore(vol_m.label, f"{market.annualized_vol*100:.0f}%",
                 round(_interp(market.annualized_vol, vol_m.anchors)), vol_m.weight, market.source_text),
    ]
    tw = sum(s.weight for s in subs)
    composite = round(sum(s.score * s.weight for s in subs) / tw)
    value_text = f"DtD {res.dtd:.1f}σ · vol {market.annualized_vol*100:.0f}%"
    source = f"{market.source_text}; {financials.total_debt.source}"
    return FactorScore(composite, subs, value_text, source, _f3_note(composite, res))


def _f3_note(score: int, res) -> str:
    if score >= 75:
        return "Market prices the name well clear of distress; low implied risk."
    if score >= 55:
        return "Comfortable distance-to-default; market shows no acute stress."
    if score >= 40:
        return "Moderate market-implied risk; some volatility in the signal."
    if score >= 25:
        return "Narrowing distance-to-default — the market is pricing stress."
    return "Market is pricing the name close to distress."


# --- F2: liquidity / collateral resilience (v0 proxy) ----------------------
def score_f2(financials, methodology: Methodology | None = None) -> FactorScore | None:
    """v0 liquidity-resilience proxy from EDGAR cash + obligations. None if cash absent."""
    m = methodology or Methodology.default()
    c2d = m.metric("F2", "cash_to_debt")
    c2l = m.metric("F2", "cash_to_cl")
    cash = financials.cash
    if cash is None or not c2d or not c2l:
        return None

    subs: list[SubScore] = []
    if financials.total_debt and financials.total_debt.value > 0:
        ratio = cash.value / financials.total_debt.value
        subs.append(SubScore(c2d.label, f"{ratio:.2f}", round(_interp(ratio, c2d.anchors)),
                             c2d.weight, cash.source))
    if financials.current_liabilities and financials.current_liabilities.value > 0:
        ratio = cash.value / financials.current_liabilities.value
        subs.append(SubScore(c2l.label, f"{ratio:.2f}", round(_interp(ratio, c2l.anchors)),
                             c2l.weight, cash.source))
    if not subs:
        return None

    tw = sum(s.weight for s in subs)
    composite = round(sum(s.score * s.weight for s in subs) / tw)
    value_text = " · ".join(f"{s.label} {s.ratio_text}" for s in subs)
    note = ("Liquidity-resilience proxy (cash vs. obligations). Full collateral-stress model "
            "pending revolver + peak-call inputs.")
    return FactorScore(composite, subs, value_text, cash.source, note)


# --- F5: event / news (deduction model) ------------------------------------
def score_f5(headlines: list[str], source: str,
             methodology: Methodology | None = None) -> FactorScore | None:
    """Start at base, apply one delta per matched material event type, clamp 0-100.

    Matching is evaluated headline by headline, not against a joined blob. That matters:
    a blob lets "upgrade" in one story pair with "credit rating" in an unrelated one, which
    is precisely how ordinary operational news ends up moving a credit score.

    Each event may declare required context and excluded terms in the methodology. The
    ambiguous cases in energy coverage are upgrade/downgrade (usually grid investment, not
    a rating action) and outage (usually planned maintenance or nuclear refuelling). An
    event fires only when its term appears, at least one context term appears in the *same*
    headline (if context is required), and no excluded term appears in that headline.
    """
    m = methodology or Methodology.default()
    if not headlines:
        return None

    lowered = [h.lower() for h in headlines]
    matched: list[tuple[str, float, str]] = []   # (key, delta, triggering headline)

    for key, delta in m.f5_events:
        k = key.lower()
        rx = _event_re(k)
        need = m.f5_context_for(key)
        block = m.f5_exclusions_for(key)
        for original, h in zip(headlines, lowered):
            if not rx.search(h):
                continue
            # Word boundaries here too, or an exclusion silently swallows its own negation:
            # substring "planned" sits inside "unplanned", which would mute exactly the
            # unplanned outages the factor exists to catch.
            if block and any(_event_re(b).search(h) for b in block):
                continue
            if need and not any(_event_re(c).search(h) for c in need):
                continue
            matched.append((key, delta, original))
            break        # one delta per event type, however many headlines mention it

    score = m.f5_base + sum(d for _, d, _ in matched)
    score = max(0, min(100, round(score)))

    if matched:
        ups = [k for k, d, _ in matched if d > 0]
        downs = [k for k, d, _ in matched if d < 0]
        bits = []
        if downs:
            bits.append("negative: " + ", ".join(downs))
        if ups:
            bits.append("positive: " + ", ".join(ups))
        value_text = "; ".join(bits)
        # Name the headline behind each event — an unexplained deduction is not auditable.
        evidence = "; ".join(f'{k}: "{_clip(h)}"' for k, _, h in matched)
        note = (f"Adjusted from base {int(m.f5_base)} on {len(matched)} material event(s). "
                f"Evidence — {evidence}")
    else:
        value_text = "no material events detected"
        note = (f"No material events in {len(headlines)} recent headlines; "
                f"held at base {int(m.f5_base)}.")
    sub = SubScore("Event signal", value_text, score, 1.0, source)
    return FactorScore(score, [sub], value_text, source, note)


def _clip(text: str, n: int = 90) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "\u2026"
