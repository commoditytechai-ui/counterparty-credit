"""Counterparty Credit — the counterparty.health I/O contract.

This module is the *locked schema* for the tool's return shape. P1 fills it with
hardcoded values; P2/P3 swap the scoring internals but keep this contract stable,
so nothing downstream of the tool boundary has to change.

Design rule: every score is sourced. A factor without a `source` is not allowed —
"show your work" is structural, not optional, because that's what makes a credit
signal credible.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Band(str, Enum):
    """Descriptive bands, not letter grades — deliberately not mimicking the agencies."""

    STRONG = "Strong"
    STABLE = "Stable"
    WATCH = "Watch"
    STRESSED = "Stressed"
    DISTRESSED = "Distressed"


# Band thresholds are a P3 methodology decision (your call). This default mapping
# exists only so the score -> band seam is real in P1 and there's one place to change it.
def band_for_score(score: int) -> Band:
    if score >= 80:
        return Band.STRONG
    if score >= 65:
        return Band.STABLE
    if score >= 50:
        return Band.WATCH
    if score >= 35:
        return Band.STRESSED
    return Band.DISTRESSED


class Factor(BaseModel):
    """One factor's contribution to the composite. Maps to the F1–F6 framework."""

    id: str = Field(..., description="Factor id, e.g. 'F1'", examples=["F1"])
    name: str = Field(..., description="Human-readable factor name")
    weight: float = Field(..., ge=0, le=1, description="Share of the composite (0–1)")
    score: int = Field(..., ge=0, le=100, description="This factor's sub-score (0–100)")
    value: str = Field(..., description="The underlying metric in plain text, e.g. 'Debt/EBITDA 6.8x'")
    source: str = Field(..., description="The public source behind this factor — required, no exceptions")
    note: str = Field("", description="Short rationale for the sub-score")


class HealthResult(BaseModel):
    """Return shape of counterparty.health(). Stable across P1→P4."""

    name: str = Field(..., description="The query as the caller sent it")
    resolved_name: str = Field(..., description="Canonical entity name after resolution")
    ticker: str | None = Field(None, description="Equity ticker, if resolved")
    score: int = Field(..., ge=0, le=100, description="Composite 0–100 health score")
    band: Band = Field(..., description="Descriptive band derived from the score")
    factors: list[Factor] = Field(..., description="Factor-by-factor breakdown, each independently sourced")
    summary: str = Field(..., description="Plain-language read a desk could act on")
    methodology_version: str = Field(..., description="Versioned methodology id, e.g. 'tenor-0.1.0-stub'")
    as_of: str = Field(..., description="As-of date for the underlying data (YYYY-MM-DD)")
    disclaimer: str = Field(
        "Decision-support, not a credit rating. Transparent public-data methodology; "
        "outputs are explainable and intended for human review.",
        description="Non-negotiable framing — this is not a rating.",
    )
