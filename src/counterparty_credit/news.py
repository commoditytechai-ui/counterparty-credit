"""Counterparty Credit c2 — news adapter (feeds F5).

Returns recent headlines for a company so F5 can scan for material events. The default source
is a keyless RSS/Atom feed; it's pluggable (any callable returning list[str] of headlines
works), so an operator can drop in a licensed news API.

Network thin; the F5 scoring logic is pure and tested against fixture headlines. The live
feed runs on the operator's machine.
"""

from __future__ import annotations

import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from counterparty_credit.resolve import CACHE_DIR

# Google News RSS — keyless, returns recent headlines for a query.
NEWS_URL = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
CACHE_TTL_SECONDS = 6 * 3600
MAX_HEADLINES = 25


@dataclass(frozen=True)
class NewsResult:
    headlines: list[str]
    source: str
    n: int


def _parse_rss(xml_text: str) -> list[str]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    titles = [el.text or "" for el in root.iter("title")]
    # first <title> is the feed title; drop it
    return [t for t in titles[1:] if t][:MAX_HEADLINES]


def fetch_headlines(name: str, *, force_refresh: bool = False) -> NewsResult:
    q = urllib.parse.quote_plus(f'"{name}" (credit OR debt OR rating OR liquidity OR outage)')
    safe = "".join(c for c in name.lower() if c.isalnum())[:40]
    path = CACHE_DIR / f"news_{safe}.xml"
    fresh = path.exists() and (time.time() - path.stat().st_mtime) < CACHE_TTL_SECONDS
    if fresh and not force_refresh:
        text = path.read_text()
    else:
        req = urllib.request.Request(NEWS_URL.format(q=q), headers={"User-Agent": "Counterparty Credit/0.1"})
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (trusted source)
            text = resp.read().decode("utf-8", errors="replace")
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    heads = _parse_rss(text)
    return NewsResult(headlines=heads, source="Google News RSS", n=len(heads))


def news_for(name: str, *, force_refresh: bool = False) -> NewsResult | None:
    try:
        r = fetch_headlines(name, force_refresh=force_refresh)
        return r if r.headlines else None
    except Exception:
        return None
