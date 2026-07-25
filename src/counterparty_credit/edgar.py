"""Counterparty Credit b2 — EDGAR adapter.

Pull XBRL financials from SEC's companyfacts API and reduce them to the handful of figures
the engine needs: total debt, EBITDA, interest expense, cash, current assets/liabilities.

Two design calls, both documented and easy to retune:

  total_debt = LongTermDebtNoncurrent + LongTermDebtCurrent
               (fallbacks cover capital-lease-combined and short-term borrowing tags)

  EBITDA     = OperatingIncomeLoss + DepreciationDepletionAndAmortization
               (fallback build-up: NetIncomeLoss + InterestExpense
                                   + IncomeTaxExpenseBenefit + D&A)

Selection rule: balance-sheet (instant) concepts take the latest period end from a 10-K/10-Q.
Flow concepts take the latest ~annual window (~350-380 days), which keeps leverage/coverage
on a clean full-year basis rather than mixing quarterly and year-to-date figures.

FALLBACK SEMANTICS (changed in 1.3). A concept chain resolves to the *freshest* fact across
every concept in the chain, not the first concept that happens to carry data. The old
first-match-wins rule silently preferred a deprecated tag holding years-old rows over a
current tag holding this year's — us-gaap deprecated `InterestExpense` in favour of
`InterestExpenseNonoperating`, and filers who migrated left the old tag populated with
historical data only. List order still breaks ties at equal period end, so the chains below
remain preference-ordered; recency simply outranks preference.

Every metric is stamped with the age of its newest component and flagged when that exceeds
the methodology's staleness threshold. The flag renders in `Metric.source`, so a stale figure
announces itself wherever provenance is displayed.

`fetch_companyfacts(cik)` does network + cache. `extract_financials(companyfacts)` is pure —
all the logic lives there so it's fully testable offline against a fixture.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from counterparty_credit.resolve import CACHE_DIR, DEFAULT_UA

COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
CACHE_TTL_SECONDS = 24 * 3600
_FORMS = ("10-K", "10-Q")  # startswith — also catches 10-K/A, 10-Q/A

DEFAULT_STALENESS_DAYS = 400  # mirrors the reference methodology; caller should pass its own

# --- concept chains --------------------------------------------------------
# Preference-ordered, but resolved by recency first (see module docstring).
LONG_TERM_DEBT = [
    "LongTermDebtNoncurrent",
    "LongTermDebtAndCapitalLeaseObligations",
    "LongTermDebt",
]
CURRENT_DEBT = [
    "LongTermDebtCurrent",
    "LongTermDebtAndCapitalLeaseObligationsCurrent",
    "DebtCurrent",
]
INTEREST_EXPENSE = [
    "InterestExpenseNonoperating",   # current us-gaap tag
    "InterestExpense",               # deprecated 2024; still populated historically
    "InterestExpenseDebt",
    "InterestAndDebtExpense",
    "InterestExpenseBorrowings",
]
# Fallback tier, used ONLY when no concept above exists. Some large filers (NextEra, for one)
# never tag interest expense under any standard income-statement concept, so the only public
# figure is cash interest paid from the cash-flow statement. It is a proxy, not the accrual
# expense — it excludes capitalized interest and moves with payment timing. `Metric.formula`
# records which concept was used, so a coverage ratio built on the proxy is inspectable.
INTEREST_PROXY = [
    "InterestPaidNet",
    "InterestPaid",
]
D_AND_A = [
    "DepreciationDepletionAndAmortization",
    "DepreciationAmortizationAndAccretionNet",
    "DepreciationAndAmortization",
]
CASH = [
    "CashAndCashEquivalentsAtCarryingValue",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
]


# --- data structures -------------------------------------------------------
@dataclass(frozen=True)
class Fact:
    concept: str
    value: float
    unit: str
    end: str
    start: str | None
    form: str
    filed: str
    fy: int | None
    fp: str | None


@dataclass(frozen=True)
class Metric:
    name: str
    value: float
    formula: str
    components: list[Fact] = field(default_factory=list)
    age_days: int | None = None   # age of the newest component, in days
    stale: bool = False           # age_days exceeded the methodology threshold
    proxy: str = ""               # set when the figure substitutes for the intended concept

    @property
    def source(self) -> str:
        """Human-readable provenance for the schema, from the primary component."""
        if not self.components:
            return "SEC EDGAR (derived)"
        f = max(self.components, key=lambda c: (c.end, c.filed))
        fy = f"FY{f.fy}" if f.fy else f.end
        s = f"SEC EDGAR {f.form} ({fy}, filed {f.filed})"
        if self.proxy:
            s += f" [PROXY: {self.proxy}]"
        if self.stale and self.age_days is not None:
            s += f" [STALE: {self.age_days}d old]"
        return s


@dataclass(frozen=True)
class Financials:
    entity_name: str
    cik: str
    as_of: str
    total_debt: Metric | None = None
    ebitda: Metric | None = None
    interest_expense: Metric | None = None
    cash: Metric | None = None
    current_assets: Metric | None = None
    current_liabilities: Metric | None = None
    shares_outstanding: Metric | None = None

    @property
    def stale_metrics(self) -> list[str]:
        """Names of metrics whose newest component is past the staleness threshold."""
        return [m.name for m in (
            self.total_debt, self.ebitda, self.interest_expense,
            self.cash, self.current_assets, self.current_liabilities,
        ) if m is not None and m.stale]


# --- fact selection (pure) -------------------------------------------------
def _all_facts(cf: dict, concept: str, ns: str = "us-gaap") -> list[Fact]:
    node = cf.get("facts", {}).get(ns, {}).get(concept)
    if not node:
        return []
    out: list[Fact] = []
    for unit, rows in node.get("units", {}).items():
        for r in rows:
            form = r.get("form", "")
            if not form.startswith(_FORMS):
                continue
            out.append(Fact(
                concept=concept, value=float(r["val"]), unit=unit,
                end=r["end"], start=r.get("start"), form=form,
                filed=r.get("filed", ""), fy=r.get("fy"), fp=r.get("fp"),
            ))
    return out


def _duration_days(f: Fact) -> int | None:
    if not f.start:
        return None
    return (date.fromisoformat(f.end) - date.fromisoformat(f.start)).days


def _latest_instant(cf: dict, concept: str) -> Fact | None:
    """Balance-sheet item: most recent period end."""
    facts = [f for f in _all_facts(cf, concept) if f.start is None or f.start == f.end
             or _is_instant_like(f)]
    if not facts:
        facts = _all_facts(cf, concept)  # some filers tag instants with a start; fall back
    return max(facts, key=lambda f: (f.end, f.filed)) if facts else None


def _is_instant_like(f: Fact) -> bool:
    d = _duration_days(f)
    return d is not None and d <= 1


def _latest_annual(cf: dict, concept: str) -> Fact | None:
    """Flow item: most recent ~full-year window (350-380 days)."""
    annual = [f for f in _all_facts(cf, concept)
              if (d := _duration_days(f)) is not None and 350 <= d <= 380]
    return max(annual, key=lambda f: (f.end, f.filed)) if annual else None


def _best(cf: dict, selector, concepts: list[str]) -> Fact | None:
    """Resolve a concept chain to its freshest fact.

    Every concept in the chain is evaluated; the winner is the one with the latest period
    end. Ties break toward the earlier entry in the chain, so the list stays preference-
    ordered for equally-recent data. This replaces the pre-1.3 first-match-wins rule, which
    let a deprecated tag holding only historical rows shadow a current tag holding fresh
    ones — the cause of multi-year-stale coverage figures on migrated filers.
    """
    ranked: list[tuple[str, str, int, Fact]] = []
    for i, c in enumerate(concepts):
        f = selector(cf, c)
        if f is not None:
            ranked.append((f.end, f.filed, -i, f))
    if not ranked:
        return None
    return max(ranked)[3]


def _best_tiered(cf: dict, selector, *tiers: list[str]) -> Fact | None:
    """Resolve tier by tier. Recency decides *within* a tier, never across them.

    This matters because the later tiers are proxies. A fresh proxy must not outrank a
    slightly older figure that is actually the accrual expense — preference between tiers is
    a correctness judgment, not a recency one.
    """
    for tier in tiers:
        f = _best(cf, selector, tier)
        if f is not None:
            return f
    return None


# --- metric builders -------------------------------------------------------
def _total_debt(cf: dict) -> Metric | None:
    lt = _best(cf, _latest_instant, LONG_TERM_DEBT)
    cur = _best(cf, _latest_instant, CURRENT_DEBT)
    if lt is None and cur is None:
        return None
    parts = [p for p in (lt, cur) if p]
    total = sum(p.value for p in parts)
    formula = " + ".join(p.concept for p in parts)
    return Metric("total_debt", total, formula, parts)


def _ebitda(cf: dict) -> Metric | None:
    oi = _best(cf, _latest_annual, ["OperatingIncomeLoss"])
    da = _best(cf, _latest_annual, D_AND_A)
    if oi is not None and da is not None:
        return Metric("ebitda", oi.value + da.value,
                      f"{oi.concept} + {da.concept}", [oi, da])

    # Build-up fallback when operating income or D&A isn't cleanly tagged.
    ni = _best(cf, _latest_annual, ["NetIncomeLoss"])
    ie = _best_tiered(cf, _latest_annual, INTEREST_EXPENSE, INTEREST_PROXY)
    tax = _best(cf, _latest_annual, ["IncomeTaxExpenseBenefit"])
    if ni is not None and da is not None and ie is not None:
        parts = [p for p in (ni, ie, tax, da) if p]
        val = ni.value + ie.value + (tax.value if tax else 0) + da.value
        return Metric("ebitda", val,
                      "NetIncomeLoss + InterestExpense + IncomeTaxExpenseBenefit + D&A", parts)
    return None


def _simple(cf: dict, name: str, concepts: list[str], *, annual: bool = False) -> Metric | None:
    sel = _latest_annual if annual else _latest_instant
    f = _best(cf, sel, concepts)
    return Metric(name, f.value, f.concept, [f]) if f else None


def _interest(cf: dict) -> Metric | None:
    """Annual interest expense, falling back to cash interest paid when the filer tags no
    standard income-statement concept at all."""
    f = _best_tiered(cf, _latest_annual, INTEREST_EXPENSE, INTEREST_PROXY)
    if f is None:
        return None
    if f.concept in INTEREST_PROXY:
        return Metric(
            "interest_expense", f.value, f.concept, [f],
            proxy="cash interest paid; filer tags no interest-expense concept, "
                  "so coverage excludes capitalized interest")
    return Metric("interest_expense", f.value, f.concept, [f])


def _shares(cf: dict) -> Metric | None:
    """Shares outstanding for market cap. us-gaap first, then the dei cover-page fact."""
    f = _latest_instant(cf, "CommonStockSharesOutstanding")
    if f is None:
        # dei lives in its own namespace; reuse the instant selector via a shim.
        facts = [x for x in _all_facts(cf, "EntityCommonStockSharesOutstanding", ns="dei")]
        f = max(facts, key=lambda x: (x.end, x.filed)) if facts else None
    return Metric("shares_outstanding", f.value, f.concept, [f]) if f else None


def _stamp(m: Metric | None, threshold: int, today: date) -> Metric | None:
    """Record how old a metric's newest component is, and flag it past the threshold."""
    if m is None or not m.components:
        return m
    newest = max(c.end for c in m.components)
    try:
        age = (today - date.fromisoformat(newest)).days
    except ValueError:
        return m
    return replace(m, age_days=age, stale=age > threshold)


def extract_financials(cf: dict, *, staleness_days: int = DEFAULT_STALENESS_DAYS,
                       today: date | None = None) -> Financials:
    """Reduce a companyfacts payload to the figure set the engine needs. Pure — no network."""
    now = today or date.today()
    total_debt = _total_debt(cf)
    ebitda = _ebitda(cf)
    interest = _interest(cf)
    cash = _simple(cf, "cash", CASH)
    ca = _simple(cf, "current_assets", ["AssetsCurrent"])
    cl = _simple(cf, "current_liabilities", ["LiabilitiesCurrent"])
    shares = _shares(cf)

    total_debt, ebitda, interest, cash, ca, cl = (
        _stamp(m, staleness_days, now)
        for m in (total_debt, ebitda, interest, cash, ca, cl)
    )

    ends = [m.components[0].end for m in (total_debt, cash, ca, cl)
            if m and m.components]
    as_of = max(ends) if ends else ""

    return Financials(
        entity_name=cf.get("entityName", ""), cik=str(cf.get("cik", "")).zfill(10),
        as_of=as_of, total_debt=total_debt, ebitda=ebitda, interest_expense=interest,
        cash=cash, current_assets=ca, current_liabilities=cl, shares_outstanding=shares,
    )


# --- network + cache (thin) ------------------------------------------------
def fetch_companyfacts(cik: str, *, user_agent: str | None = None, force_refresh: bool = False) -> dict:
    cik10 = str(cik).zfill(10)
    path = CACHE_DIR / f"companyfacts_{cik10}.json"
    fresh = path.exists() and (time.time() - path.stat().st_mtime) < CACHE_TTL_SECONDS
    if fresh and not force_refresh:
        return json.loads(path.read_text())

    ua = user_agent or os.environ.get("SEC_USER_AGENT") or DEFAULT_UA
    url = COMPANYFACTS_URL.format(cik=cik10)
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (trusted SEC URL)
        cf = json.loads(resp.read().decode("utf-8"))
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cf))
    return cf
