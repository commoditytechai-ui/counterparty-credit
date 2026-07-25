"""Counterparty Credit — orchestration: real data -> HealthResult.

`build_health(...)` is pure: hand it a companyfacts payload (and optionally market data) and
it scores every implemented factor, then blends them by methodology weight. `health_for(name)`
does the live path: resolve, fetch SEC + market data, build.

Composite is a renormalized weighted blend over the factors that actually computed this run.
When a factor's inputs are missing (e.g. no market data for F3), its weight redistributes to
the present factors — that's the locked `missing_data: redistribute` policy in action.
"""

from __future__ import annotations

from counterparty_credit.edgar import extract_financials, fetch_companyfacts
from counterparty_credit.f4_business_mix import score_f4
from counterparty_credit.market import MarketData, market_for
from counterparty_credit.methodology import Methodology, active
from counterparty_credit.ratios import compute_ratios
from counterparty_credit.resolve import Entity, EntityResolver
from counterparty_credit.schema import Factor, HealthResult
from counterparty_credit.scoring import FactorScore, score_f1, score_f2, score_f3, score_f5

# Factors the engine can compute, in display order. F2 is implemented but withheld: its v0
# cash proxy returns a near-identical score for every name regardless of credit quality, so
# it adds no discrimination. Restore it when the collateral-stress model replaces the proxy.
IMPLEMENTED = ["F1", "F3", "F4", "F5"]


class ResolutionError(Exception):
    """Raised when a query can't be matched to a filer."""


def build_health(name: str, companyfacts: dict, *, ticker: str | None = None,
                 market: MarketData | None = None,
                 headlines: list[str] | None = None, news_source: str = "news",
                 methodology: Methodology | None = None) -> HealthResult:
    """Pure assembly from already-fetched data, under a methodology config."""
    m = methodology or active()
    fin = extract_financials(companyfacts, staleness_days=m.staleness_days)
    ratios = compute_ratios(fin)

    # Score each implemented factor; None means inputs were insufficient this run.
    scored: dict[str, FactorScore] = {}
    f1 = score_f1(ratios, m)
    if f1.subscores:
        scored["F1"] = f1
    f2 = score_f2(fin, m)
    if f2 is not None:
        scored["F2"] = f2
    f3 = score_f3(fin, market, m)
    if f3 is not None:
        scored["F3"] = f3
    f4 = score_f4(ticker, fin.entity_name or name, m)
    if f4 is not None:
        scored["F4"] = f4
    if headlines:
        f5 = score_f5(headlines, news_source, m)
        if f5 is not None:
            scored["F5"] = f5

    present = [fid for fid in IMPLEMENTED if fid in scored]
    if not present:                        # nothing computed — degrade gracefully
        return HealthResult(
            name=name, resolved_name=fin.entity_name or name, ticker=ticker,
            score=0, band=m.band_for(0),
            factors=[Factor(id="F1", name=m.factors["F1"].name, weight=0.0, score=0,
                            value="insufficient data", source="SEC EDGAR",
                            note="Not enough cleanly-tagged data to score.")],
            summary=f"Insufficient public data to score {fin.entity_name or name}.",
            methodology_version=m.version, as_of=fin.as_of or "", disclaimer=m.disclaimer,
        )

    wsum = sum(m.factors[fid].weight for fid in present)
    factors: list[Factor] = []
    composite = 0.0
    for fid in present:
        eff = m.factors[fid].weight / wsum
        fs = scored[fid]
        composite += fs.score * eff
        factors.append(Factor(id=fid, name=m.factors[fid].name, weight=round(eff, 4),
                              score=fs.score, value=fs.value_text, source=fs.source, note=fs.note))
    score = round(composite)
    band = m.band_for(score)

    # Factors defined in the methodology that this build never attempts.
    pending = [m.factors[f].name for f in m.factors if f not in IMPLEMENTED]
    missing_impl = [fid for fid in IMPLEMENTED if fid not in present]
    summary = _summary(fin.entity_name or name, score, band.value, factors, pending, missing_impl, m)

    return HealthResult(
        name=name, resolved_name=fin.entity_name or name, ticker=ticker,
        score=score, band=band, factors=factors, summary=summary,
        methodology_version=m.version, as_of=fin.as_of or "", disclaimer=m.disclaimer,
    )


def _summary(who, score, band, factors, pending, missing_impl, m) -> str:
    drivers = "; ".join(f"{f.id} {f.name.split('/')[0].strip()} {f.score}" for f in factors)
    s = f"{who} scores {score}/100 ({band}). Drivers: {drivers}. "
    if missing_impl:
        names = ", ".join(m.factors[fid].name for fid in missing_impl)
        s += f"({names} unavailable this run — weight redistributed.) "
    if pending:
        s += f"Pending in this methodology: {', '.join(pending)}."
    return s.strip()


def health_for(name: str, *, resolver: EntityResolver | None = None,
               user_agent: str | None = None,
               methodology: Methodology | None = None) -> HealthResult:
    """Live path: resolve -> fetch SEC + market -> build. Needs sec.gov + price source."""
    resolver = resolver or EntityResolver.from_sec(user_agent=user_agent)
    ent: Entity | None = resolver.resolve(name)
    if ent is None:
        raise ResolutionError(f"Could not resolve '{name}' to a public filer.")
    cf = fetch_companyfacts(ent.cik, user_agent=user_agent)
    market = None
    try:
        market = market_for(ent.ticker)     # F3 is best-effort; F1 stands alone if it fails
    except Exception:
        market = None
    news = None
    try:
        from counterparty_credit.news import news_for
        news = news_for(ent.title)          # F5 is best-effort too
    except Exception:
        news = None
    return build_health(
        name, cf, ticker=ent.ticker, market=market,
        headlines=news.headlines if news else None,
        news_source=news.source if news else "news",
        methodology=methodology,
    )
