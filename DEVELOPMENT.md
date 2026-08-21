# Development Guide

Setup, tests, and contribution rules for Counterparty Credit. For what the tool does and how the scoring works, see `README.md` and `docs/methodology-c0.md`.

---

## Status: v1, deliberately stable

This repo is a **scope-frozen reference implementation**. It stays published and working, and its scope does not grow.

**In scope:** bug fixes, upstream-breakage patches (SEC endpoint or XBRL tag changes, dependency incompatibilities), documentation corrections, additional tests.

**Out of scope:** new factors, new data sources, new tools, methodology recalibration. A successor project built on a canonical entity model and a published evidence specification is in development separately; new capability belongs there.

If you're unsure which side of that line a change falls on, open an issue before writing code.

---

## Setup

Requires Python 3.10-3.14.

```bash
git clone git@github.com:comtechai/counterparty-credit.git
cd counterparty-credit
python3 -m venv venv && source venv/bin/activate    # Windows: venv\Scripts\activate
pip install -e .
```

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `SEC_USER_AGENT` | **Yes** | Contact User-Agent for SEC requests, e.g. `"Your Name you@example.com"`. SEC returns HTTP 403 without it. |
| `TIINGO_TOKEN` | No | Daily price feed for F3 (market-implied risk). Without it, F3 drops and its weight redistributes. |
| `CCR_METHODOLOGY` | No | Path to a methodology JSON overriding the locked reference. Results stamp the version used. |
| `CCR_CACHE` | No | Cache directory for filings and the ticker map. Defaults to `~/.cache/counterparty-credit`, 24-hour TTL. |

## Running it

```bash
export SEC_USER_AGENT="Your Name you@example.com"
python3 -m counterparty_credit.cli "Constellation Energy"
python3 -m counterparty_credit.cli DUK
```

The MCP server entry point:

```bash
python3 -c "import counterparty_credit.server"      # import check
```

For Claude Desktop, copy `claude_desktop_config.example.json` into your Claude config, set `command` to this repo's venv Python (absolute path), and put your keys in `env`. Config locations are in the README.

## Tests

```bash
pytest
```

| File | Covers |
|---|---|
| `test_resolve.py` | Name/ticker to CIK resolution |
| `test_market.py` | Price retrieval and volatility |
| `test_pipeline.py` | End-to-end scoring path |
| `test_methodology.py` | **Methodology drift guard** - `methodology.py` must agree with `docs/methodology-c0.json` |
| `test_f2_f5.py` | Factor scorers |
| `test_loop.py` | Orchestration |

`test_methodology.py` earns special mention: it exists so the locked reference methodology cannot drift silently away from its published spec. If it fails, either the code changed or the spec did - reconcile deliberately, never by editing the test.

## The two load-bearing entry points

The CLI and the MCP server both get demonstrated live. Both must work at every commit on `main`:

```bash
python3 -m counterparty_credit.cli "Constellation Energy"      # returns a scored read
python3 -c "import counterparty_credit.server"                 # imports clean
```

## Dependency policy

Dependencies carry **upper bounds** (`mcp>=1.27,<2`). This is not caution for its own sake: `mcp` 2.x removed `mcp.server.fastmcp`, which `server.py` imports, so an unbounded pin silently breaks a fresh install. A frozen repo that isn't pinned breaks on someone else's release schedule. Any new dependency gets an upper bound at the next major version.

## Making changes

- Branch from `main`, keep changes small.
- Run `pytest` before pushing, and run both entry points above.
- Methodology changes are version bumps, never silent rewrites - see the methodology section of the README.

## Layout

The package layout is documented in the README. In short: `resolve` then `edgar`/`market`/`news`, then `ratios`/`dtd`, then `scoring`/`f4_business_mix`, then `score` (composite), then `schema` (locked I/O contract) - with `cli.py` and `server.py` as the two entry points and `methodology.py` as the config source of truth.

Supporting docs live in `docs/`: `methodology-c0.md` (methodology of record), `methodology-c0.json` (machine spec, drift-tested), plus the worksheet and universe drafts.

## Licence

Apache-2.0 - see `LICENSE` and `NOTICE`.
