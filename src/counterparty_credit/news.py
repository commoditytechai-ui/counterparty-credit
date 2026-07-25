"""Tenor c2 — news adapter (feeds F5).

Returns recent headlines for a company so F5 can scan for material events. The default source
is a keyless RSS/Atom feed; it's pluggable (any callable returning list[str] of headlines
works), so an operator can drop in a licensed news API.

RECENCY (added ccr-ref-1.3): Google News RSS returns items well beyond the current news cycle
— a query for a company that was distressed years ago still surfaces those old headlines. F5
has no way to know a headline is stale, so a 2019 bankruptcy or downgrade would score as if it
were today's news. We therefore parse each item's <pubDate> and keep only items inside a
recency window (default 90 days). Items with no parseable date are dropped rather than
assumed current — an undated headline is exactly the kind we can't vouch for.

Network thin; the F5 scoring logic is pure and tested against fixture headlines. The live
feed runs on the operator's machine.
"""

from __future__ import annotations

import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

from counterparty_credit.resolve import CACHE_DIR

# Google News RSS — keyless, returns recent headlines for a query.
NEWS_URL = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
CACHE_TTL_SECONDS = 6 * 3600
MAX_HEADLINES = 25
RECENCY_DAYS = 90   # F5 only sees headlines published within this window


@dataclass(frozen=True)
class NewsResult:
    headlines: list[str]
    source: str
    n: int
    n_seen: int = 0      # items in the feed before the recency filter
    n_undated: int = 0   # items dropped for having no parseable date


def _parse_pubdate(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text)   # RFC 822, e.g. "Mon, 21 Jul 2025 14:03:00 GMT"
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _parse_rss(xml_text: str, *, recency_days: int = RECENCY_DAYS,
               now: datetime | None = None) -> tuple[list[str], int, int]:
    """Return (fresh_headlines, n_seen, n_undated). Only items with a pubDate inside the
    window survive; undated items are dropped and counted."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return [], 0, 0

    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=recency_days)

    fresh: list[str] = []
    n_seen = 0
    n_undated = 0
    for item in root.iter("item"):
        title_el = item.find("title")
        title = (title_el.text or "").strip() if title_el is not None else ""
        if not title:
            continue
        n_seen += 1
        dt = _parse_pubdate(item.findtext("pubDate"))
        if dt is None:
            n_undated += 1
            continue
        if dt >= cutoff:
            fresh.append(title)
        if len(fresh) >= MAX_HEADLINES:
            break
    return fresh, n_seen, n_undated


def fetch_headlines(name: str, *, force_refresh: bool = False,
                    recency_days: int = RECENCY_DAYS) -> NewsResult:
    q = urllib.parse.quote_plus(f'"{name}" (credit OR debt OR rating OR liquidity OR outage)')
    safe = "".join(c for c in name.lower() if c.isalnum())[:40]
    path = CACHE_DIR / f"news_{safe}.xml"
    fresh_cache = path.exists() and (time.time() - path.stat().st_mtime) < CACHE_TTL_SECONDS
    if fresh_cache and not force_refresh:
        text = path.read_text()
    else:
        req = urllib.request.Request(NEWS_URL.format(q=q), headers={"User-Agent": "Tenor/0.1"})
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (trusted source)
            text = resp.read().decode("utf-8", errors="replace")
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    heads, n_seen, n_undated = _parse_rss(text, recency_days=recency_days)
    label = f"Google News RSS (past {recency_days}d)"
    return NewsResult(headlines=heads, source=label, n=len(heads),
                      n_seen=n_seen, n_undated=n_undated)


def news_for(name: str, *, force_refresh: bool = False) -> NewsResult | None:
    try:
        r = fetch_headlines(name, force_refresh=force_refresh)
        return r if r.headlines else None
    except Exception:
        return None
