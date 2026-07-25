"""Counterparty Credit c1 — market-data adapter (feeds F3). Tiingo daily EOD."""
from __future__ import annotations
import json, math, os, time, urllib.request
from dataclasses import dataclass
from datetime import date, timedelta
from counterparty_credit.resolve import CACHE_DIR

TIINGO_URL = "https://api.tiingo.com/tiingo/daily/{sym}/prices?startDate={start}"
HISTORY_DAYS = 220
CACHE_TTL_SECONDS = 12 * 3600
TRADING_DAYS = 252
VOL_WINDOW = 90
MIN_OBS = 20


class MissingTokenError(RuntimeError):
    """Raised when no Tiingo token is configured."""


@dataclass(frozen=True)
class MarketData:
    ticker: str
    price: float
    annualized_vol: float
    as_of: str
    n_obs: int
    source: str

    @property
    def source_text(self) -> str:
        return f"{self.source} daily prices ({self.n_obs} obs, as of {self.as_of})"


def compute_market_metrics(closes, *, ticker="", source="Tiingo"):
    rows = [(d, c) for d, c in closes if c and c > 0]
    rows.sort(key=lambda r: r[0])
    if len(rows) < MIN_OBS + 1:
        return None
    window = rows[-(VOL_WINDOW + 1):]
    rets = [math.log(window[i][1] / window[i - 1][1]) for i in range(1, len(window))]
    n = len(rets)
    mean = sum(rets) / n
    var = sum((r - mean) ** 2 for r in rets) / (n - 1)
    ann_vol = math.sqrt(var) * math.sqrt(TRADING_DAYS)
    return MarketData(ticker, rows[-1][1], ann_vol, rows[-1][0], n, source)


def _parse_tiingo(payload):
    out = []
    for row in payload:
        try:
            d = str(row["date"])[:10]
            close = row.get("adjClose")
            if close is None:
                close = row["close"]
            out.append((d, float(close)))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def fetch_prices(ticker, *, token=None, force_refresh=False):
    token = token or os.environ.get("TIINGO_TOKEN")
    if not token:
        raise MissingTokenError("No Tiingo token. Set TIINGO_TOKEN=<your token>.")
    sym = ticker.upper()
    path = CACHE_DIR / f"prices_{sym.lower()}.json"
    fresh = path.exists() and (time.time() - path.stat().st_mtime) < CACHE_TTL_SECONDS
    if fresh and not force_refresh:
        return _parse_tiingo(json.loads(path.read_text()))
    start = (date.today() - timedelta(days=HISTORY_DAYS)).isoformat()
    url = TIINGO_URL.format(sym=sym, start=start)
    req = urllib.request.Request(url, headers={
        "Content-Type": "application/json",
        "Authorization": f"Token {token}",
        "User-Agent": "Counterparty Credit/0.1",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"unexpected Tiingo payload for {ticker!r}")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))
    return _parse_tiingo(payload)


def market_for(ticker, *, token=None, force_refresh=False):
    closes = fetch_prices(ticker, token=token, force_refresh=force_refresh)
    return compute_market_metrics(closes, ticker=ticker, source="Tiingo")
