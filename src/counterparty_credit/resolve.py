"""Counterparty Credit b1 — entity resolver.

name or ticker  ->  { cik (10-digit), ticker, title }

Source: SEC's public company_tickers.json (ticker -> CIK -> title for every filer).
SEC requires a descriptive User-Agent with contact info or it returns 403, so we set one
(override via the SEC_USER_AGENT env var) and cache the file locally to stay polite.

The resolver is injectable: `EntityResolver(rows=...)` builds from an in-memory table so
the matching logic is testable without the network. `EntityResolver.from_sec()` does the
live fetch + cache. Nothing above the tool layer needs to know which one it got.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
DEFAULT_UA = "Counterparty Credit/0.1 (open reference MCP; set SEC_USER_AGENT with your contact)"
CACHE_DIR = Path(os.environ.get("CCR_CACHE", Path.home() / ".cache" / "counterparty-credit"))
CACHE_TTL_SECONDS = 24 * 3600

# Corporate suffixes stripped during name normalization so "NextEra Energy Inc." and
# "NextEra Energy" collapse to the same key.
_SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "llc", "lp", "llp",
    "ltd", "limited", "plc", "holdings", "holding", "group", "the", "sa", "nv", "ag",
}
_WORD_RE = re.compile(r"[a-z0-9]+")


def _normalize(name: str) -> str:
    tokens = _WORD_RE.findall(name.lower())
    tokens = [t for t in tokens if t not in _SUFFIXES]
    return " ".join(tokens)


@dataclass(frozen=True)
class Entity:
    cik: str          # 10-digit zero-padded, e.g. "0000320193"
    ticker: str
    title: str

    @property
    def cik_int(self) -> int:
        return int(self.cik)


class EntityResolver:
    def __init__(self, rows: list[dict]):
        """`rows` are SEC-shaped dicts: {cik_str, ticker, title}."""
        self._by_ticker: dict[str, Entity] = {}
        self._by_norm: dict[str, Entity] = {}
        self._norm_keys: list[str] = []
        for r in rows:
            ent = Entity(
                cik=str(r["cik_str"]).zfill(10),
                ticker=str(r["ticker"]).upper(),
                title=str(r["title"]),
            )
            self._by_ticker.setdefault(ent.ticker, ent)
            norm = _normalize(ent.title)
            if norm and norm not in self._by_norm:
                self._by_norm[norm] = ent
                self._norm_keys.append(norm)

    # --- construction ------------------------------------------------------
    @classmethod
    def from_sec(cls, *, user_agent: str | None = None, force_refresh: bool = False) -> "EntityResolver":
        rows = _load_company_tickers(user_agent=user_agent, force_refresh=force_refresh)
        return cls(rows)

    # --- resolution --------------------------------------------------------
    def resolve(self, query: str) -> Entity | None:
        """Resolve a ticker or company name. Ticker match wins; then name matching."""
        q = query.strip()
        if not q:
            return None

        # 1) Exact ticker (case-insensitive). Tickers are short and unambiguous.
        if q.upper() in self._by_ticker and len(q) <= 6:
            return self._by_ticker[q.upper()]

        norm = _normalize(q)
        if not norm:
            return None

        # 2) Exact normalized name.
        if norm in self._by_norm:
            return self._by_norm[norm]

        # 3) Unique prefix / containment (e.g. "duke" -> "duke energy").
        contains = [k for k in self._norm_keys if k.startswith(norm) or norm in k]
        if len(contains) == 1:
            return self._by_norm[contains[0]]
        if contains:
            # Prefer the shortest containing key — usually the parent name.
            best = min(contains, key=len)
            return self._by_norm[best]

        # 4) Fuzzy fallback for typos.
        close = difflib.get_close_matches(norm, self._norm_keys, n=1, cutoff=0.84)
        if close:
            return self._by_norm[close[0]]

        return None


# --- SEC fetch + cache -----------------------------------------------------
def _cache_path() -> Path:
    return CACHE_DIR / "company_tickers.json"


def _load_company_tickers(*, user_agent: str | None, force_refresh: bool) -> list[dict]:
    path = _cache_path()
    fresh = path.exists() and (time.time() - path.stat().st_mtime) < CACHE_TTL_SECONDS
    if fresh and not force_refresh:
        raw = json.loads(path.read_text())
    else:
        ua = user_agent or os.environ.get("SEC_USER_AGENT") or DEFAULT_UA
        req = urllib.request.Request(SEC_TICKERS_URL, headers={"User-Agent": ua})
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (trusted SEC URL)
            raw = json.loads(resp.read().decode("utf-8"))
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(raw))

    # company_tickers.json is keyed by stringified index: {"0": {...}, "1": {...}}.
    return list(raw.values())
