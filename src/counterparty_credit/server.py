"""Counterparty Credit MCP server.

One tool, `counterparty.health`, over stdio. An agent reads the tool description, calls the
tool, and gets back a scored, sourced HealthResult from live public data.

On failure this tool raises. That is deliberate. The P1 build shipped a canned-fixture
fallback so the demo always returned something, but a scoring tool that invents a number
when its data source is down is worse than one that says nothing: the caller cannot tell the
difference between a real 71 and a placeholder 71, and a caveat buried in prose does not
survive being summarised by an agent. An error is legible to both humans and models; a
fabricated score is not.

Run locally:
    python -m counterparty_credit.server          # speaks MCP over stdio
"""

from __future__ import annotations

import logging

from mcp.server.fastmcp import FastMCP

from counterparty_credit.schema import HealthResult
from counterparty_credit.score import ResolutionError, health_for

log = logging.getLogger("counterparty_credit.server")

mcp = FastMCP(
    "counterparty-credit",
    instructions=(
        "Counterparty Credit scores the credit health of public energy companies from public data. "
        "Use counterparty.health when asked how risky an energy counterparty is, whether "
        "a utility/generator/midstream name is financially sound, or to compare names."
    ),
)


@mcp.tool(name="counterparty.health")
def counterparty_health(name: str) -> HealthResult:
    """Assess the credit health of a public energy company from public data.

    Use this when asked how financially sound or risky an energy counterparty is —
    a regulated utility, merchant generator/IPP, midstream operator, or power/gas
    marketer. Accepts a company name or ticker.

    Returns a 0-100 health score and descriptive band (Strong/Stable/Watch/Stressed/
    Distressed), a factor-by-factor breakdown with the public source behind each factor,
    a plain-language summary, the methodology version, and an as-of date. This is
    transparent decision-support, not a credit rating.

    Raises rather than guessing when the company cannot be resolved or its public data
    cannot be retrieved. A score is only ever returned when it was actually computed.
    """
    try:
        return health_for(name)
    except ResolutionError as exc:
        log.warning("resolution failed for %r: %s", name, exc)
        raise ValueError(
            f"Could not resolve '{name}' to a public SEC filer. Counterparty Credit only covers companies "
            f"that file with the SEC; check the spelling or try a ticker."
        ) from exc
    except Exception as exc:
        log.exception("health_for(%r) failed", name)
        raise RuntimeError(
            f"Counterparty Credit could not score '{name}': {type(exc).__name__}: {exc}. "
            f"This is a data-retrieval failure (SEC EDGAR or the price feed), not a "
            f"judgment that the company is risky. No score is available for this request."
        ) from exc


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
