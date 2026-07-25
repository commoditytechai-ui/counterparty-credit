"""Counterparty Credit — F4: business-mix / commodity exposure.

The simplest factor in the system, and deliberately so. F4 carries *structural* signal
only: what kind of business is this, and how insulated are its cash flows from commodity
prices? It is a lookup, not a model — the universe file assigns each name a health anchor
(0-100, higher = more credit-insulated) from the six-bucket taxonomy in the reference
methodology.

Name-specific financial nuance belongs in F1/F2/F3. The temptation to encode "but this
utility has a weak balance sheet" here is exactly what F4 must not do, or it double-counts
against the factors that already measure it.

Architecturally F4 is the counterweight to F2's cash-based penalty: rate-based utilities
hold little cash and score badly on a cash proxy, while their business mix is the most
credit-insulated in the universe. The regulated anchor of 85 is what stops that distortion
from dominating the composite.

Weights live in methodology.py. This module owns no weight of its own.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from counterparty_credit.methodology import Methodology
from counterparty_credit.scoring import FactorScore, SubScore

log = logging.getLogger("counterparty_credit.f4")

UNIVERSE_ENV = "CCR_UNIVERSE"
_FILENAME = "universe.json"


@dataclass(frozen=True)
class UniverseRow:
    name: str
    ticker: str
    bucket: str
    anchor: float
    note: str
    is_override: bool


def _candidate_paths() -> list[Path]:
    """Where to look for the universe, in order. Env var wins."""
    p = os.environ.get(UNIVERSE_ENV)
    here = Path(__file__).resolve()
    out = [Path(p)] if p else []
    out += [
        here.parent / _FILENAME,                    # packaged alongside the module
        here.parent / "data" / _FILENAME,
        here.parents[2] / "docs" / _FILENAME,       # repo: src/counterparty_credit/.. -> docs/
        here.parents[2] / _FILENAME,                # repo root
    ]
    return out


@lru_cache(maxsize=1)
def load_universe() -> dict[str, UniverseRow]:
    """Load and index the universe by ticker and by lowercased name. Empty dict if absent."""
    for path in _candidate_paths():
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text())
        except Exception as e:
            log.warning("universe at %s failed to load (%s); trying next candidate.", path, e)
            continue

        index: dict[str, UniverseRow] = {}
        for raw in data.get("names", []):
            if "anchor" not in raw:
                # Pre-1.3 files carry an inverted `exposure` (higher = worse). Reading it as
                # an anchor would flip every F4 score silently, so skip and say so.
                if "exposure" in raw:
                    log.error("universe %s uses the pre-1.3 'exposure' key — F4 disabled. "
                              "Convert to health 'anchor' (higher = more insulated).", path)
                    return {}
                continue
            row = UniverseRow(
                name=raw["name"], ticker=(raw.get("ticker") or "").upper(),
                bucket=raw["bucket"], anchor=float(raw["anchor"]),
                note=raw.get("override_note") or raw.get("note", ""),
                is_override="override_note" in raw,
            )
            if row.ticker:
                index[row.ticker] = row
            index[row.name.lower()] = row
        log.debug("F4 universe loaded from %s (%d names).", path, len(data.get("names", [])))
        return index

    log.info("No %s found (looked in %s). F4 will not score.",
             _FILENAME, ", ".join(str(p) for p in _candidate_paths()))
    return {}


def lookup(ticker: str | None, name: str | None = None) -> UniverseRow | None:
    """Resolve a name to its universe row. Ticker first, then exact lowercased name."""
    idx = load_universe()
    if not idx:
        return None
    if ticker and ticker.upper() in idx:
        return idx[ticker.upper()]
    if name and name.lower() in idx:
        return idx[name.lower()]
    return None


def score_f4(ticker: str | None, name: str | None = None,
             methodology: Methodology | None = None) -> FactorScore | None:
    """Score F4 from the universe. None when the name isn't classified — the missing-data
    policy then redistributes F4's weight across the factors that did compute, which is the
    honest outcome: we decline to guess a business mix we haven't classified."""
    row = lookup(ticker, name)
    if row is None:
        return None

    m = methodology or Methodology.default()
    bucket_default = next((b.anchor for b in m.taxonomy if b.bucket == row.bucket), None)

    label = row.bucket.replace("_", " ")
    score = round(row.anchor)
    value_text = f"{label} (anchor {score})"
    source = "Business-mix classification (Counterparty Credit universe, from public filings)"

    if row.is_override and bucket_default is not None and row.anchor != bucket_default:
        note = (f"Classified {label}; anchor adjusted from the bucket default "
                f"{round(bucket_default)} to {score}. {row.note}")
    else:
        note = f"Classified {label}. {row.note}".strip()

    sub = SubScore("Business mix", value_text, score, 1.0, source)
    return FactorScore(score, [sub], value_text, source, note)
