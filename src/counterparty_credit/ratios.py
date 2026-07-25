"""Counterparty Credit b3 — core ratios.

From the extracted financials, compute the three F1 ratios:

    leverage      = total_debt / EBITDA          (lower is better)
    coverage      = EBITDA / interest_expense    (higher is better)
    current_ratio = current_assets / current_liabilities

Pure function. Pathological denominators (non-positive EBITDA or interest) are reported as
flags rather than silently producing garbage numbers, so the scorer can treat them as the
stress signals they are.
"""

from __future__ import annotations

from dataclasses import dataclass

from counterparty_credit.edgar import Financials, Metric


@dataclass(frozen=True)
class Ratios:
    leverage: float | None
    coverage: float | None
    current_ratio: float | None
    ebitda_negative: bool          # EBITDA <= 0: leverage meaningless, name is stressed
    # source metrics carried through for citation in the schema
    debt_src: Metric | None
    ebitda_src: Metric | None
    interest_src: Metric | None
    ca_src: Metric | None
    cl_src: Metric | None


def compute_ratios(fin: Financials) -> Ratios:
    debt = fin.total_debt
    ebitda = fin.ebitda
    interest = fin.interest_expense
    ca = fin.current_assets
    cl = fin.current_liabilities

    ebitda_negative = ebitda is not None and ebitda.value <= 0

    leverage = None
    if debt is not None and ebitda is not None and ebitda.value > 0:
        leverage = debt.value / ebitda.value

    coverage = None
    if ebitda is not None and interest is not None and interest.value > 0:
        coverage = ebitda.value / interest.value

    current_ratio = None
    if ca is not None and cl is not None and cl.value > 0:
        current_ratio = ca.value / cl.value

    return Ratios(
        leverage=leverage, coverage=coverage, current_ratio=current_ratio,
        ebitda_negative=ebitda_negative,
        debt_src=debt, ebitda_src=ebitda, interest_src=interest, ca_src=ca, cl_src=cl,
    )
