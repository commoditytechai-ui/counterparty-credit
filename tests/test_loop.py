"""Loop proof for Counterparty Credit P1.

Launches server.py as a subprocess and talks to it over stdio exactly the way an MCP
client (Claude Desktop) would: initialize, list tools, call the tool, parse the result.
Then validates the structured result against the HealthResult schema.

This is the real evidence for P1:
  a2 — agent-calls-tool over stdio  -> we list + call across a real stdio transport
  a3 — input/output schema shape    -> we re-validate the returned structuredContent

Run:
    python -m tests.test_loop        # from the project root, with the package installed
"""

from __future__ import annotations

import asyncio
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from counterparty_credit.schema import HealthResult

TOOL = "counterparty.health"


async def _run() -> int:
    # Launch the server as its own process; communicate purely over stdio.
    params = StdioServerParameters(command=sys.executable, args=["-m", "counterparty_credit.server"])

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # --- a2: the tool is discoverable over the transport ---
            tools = await session.list_tools()
            names = [t.name for t in tools.tools]
            assert TOOL in names, f"expected {TOOL} in tool list, got {names}"
            tool = next(t for t in tools.tools if t.name == TOOL)
            assert tool.description, "tool must ship a description for the agent to route on"
            assert "name" in tool.inputSchema.get("properties", {}), "input schema must expose `name`"
            print(f"[a2] discovered {TOOL!r} over stdio — description + input schema present")

            # --- a2: the tool is callable and returns ---
            result = await session.call_tool(TOOL, {"name": "merchant power"})
            assert not result.isError, f"tool returned an error: {result.content}"
            assert result.structuredContent is not None, "expected structuredContent on the result"
            print("[a2] called the tool over stdio — got a non-error structured result")

            # --- a3: the returned shape validates against the locked contract ---
            parsed = HealthResult.model_validate(result.structuredContent)
            assert 0 <= parsed.score <= 100
            assert parsed.factors, "every result must carry a factor breakdown"
            assert all(f.source for f in parsed.factors), "every factor must be sourced"
            print(
                f"[a3] schema valid — {parsed.resolved_name} "
                f"({parsed.ticker}): {parsed.score}/100 → {parsed.band.value}, "
                f"{len(parsed.factors)} sourced factors"
            )

            # Sanity on the demo contrast: stressed name should not score as Strong.
            stable = HealthResult.model_validate(
                (await session.call_tool(TOOL, {"name": "stable utility"})).structuredContent
            )
            assert stable.score > parsed.score, "the regulated utility should outscore the merchant"
            print(
                f"[demo] contrast holds — {stable.resolved_name} {stable.score} "
                f"> {parsed.resolved_name} {parsed.score}"
            )

    print("\nP1 loop proven: agent → tool → schema-valid result, end to end over stdio.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run()))
