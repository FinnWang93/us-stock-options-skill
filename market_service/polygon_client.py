"""Polygon.io API client - options chain, quotes, history, market data.

Authentication: API key in query string (?apiKey=xxx).
Base URL: https://api.polygon.io
Free tier: 5 requests/minute.

Endpoints used:
  /v2/snapshot  - stock quotes (multi-ticker in one call)
  /v2/aggs      - OHLCV history
  /v3/reference/options/expirations - options expiry calendar
  /v3/snapshot/options  - options chain with greeks + iv
  /v1/marketstatus/now  - market open/closed
"""

import asyncio
import time
import aiohttp
from datetime import datetime, date, timedelta, timezone
from . import config


# ---------------------------------------------------------------------------
# Rate limiter (5 req/min free tier → 12s between calls minimum)
# ---------------------------------------------------------------------------
class _RateLimiter:
    def __init__(self, max_per_minute: int = 5):
        self._min_interval = 60.0 / max_per_minute
        self._last_call = 0.0

    async def wait(self):
        now = time.monotonic()
        wait_s = self._last_call + self._min_interval - now
        if wait_s > 0:
            await asyncio.sleep(wait_s)
        self._last_call = time.monotonic()


_rate = _RateLimiter(max_per_minute=5)


def _api_key():
    return config.POLYGON_API_KEY or ""


# ---------------------------------------------------------------------------
# Market status
# ---------------------------------------------------------------------------

async def get_market_status(session: aiohttp.ClientSession = None) -> dict:
    """Fetch current market status.

    Returns: {
        "state": "open" | "closed" | "extended-hours",
        "next_open": "...",
        "next_close": "...",
    }
    """
    own_session = session is None
    if own_session:
        session = aiohttp.ClientSession()

    try:
        await _rate.wait()
        async with session.get(
            f"{config.POLYGON_BASE_URL}/v1/marketstatus/now",
            params={"apiKey": _api_key()},
        ) as resp:
            data = await resp.json()

        status = data.get("market", "unknown")
        # Polygon market status: "open", "closed", "extended-hours"
        state = status if status in ("open", "closed") else "closed"

        return {
            "state": state,
            "next_open": None,
            "next_close": None,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    finally:
        if own_session:
            await session.close()


# ---------------------------------------------------------------------------
# Quotes (via snapshot — one call for all tickers)
# ---------------------------------------------------------------------------

async def fetch_quotes(
    session: aiohttp.ClientSession,
    symbols: list[str],
    greeks: bool = False,  # ignored, kept for interface compatibility
) -> dict:
    """Fetch stock quotes via Polygon snapshot endpoint.

    Polygon's snapshot can handle multiple tickers in one call:
      GET /v2/snapshot/locale/us/markets/stocks/tickers/{ticker1},{ticker2},...

    Returns: {symbol: {last, bid, ask, volume, change_pct, prev_close, ...}}
    """
    if not symbols:
        return {}

    tickers = ",".join(s.upper() for s in symbols)
    result = {}

    await _rate.wait()
    async with session.get(
        f"{config.POLYGON_BASE_URL}/v2/snapshot/locale/us/markets/stocks/tickers/{tickers}",
        params={"apiKey": _api_key()},
    ) as resp:
        if resp.status != 200:
            return result
        data = await resp.json()

    ticker_data = data.get("tickers", [])
    if isinstance(ticker_data, dict):
        ticker_data = [ticker_data]

    for t in ticker_data:
        sym = t.get("ticker", "")
        day = t.get("day", {}) or {}
        prev = t.get("prevDay", {}) or {}

        last = t.get("lastTrade", {}).get("p") if t.get("lastTrade") else None
        if last is None:
            last = day.get("c")

        result[sym] = {
            "symbol": sym,
            "last": last,
            "bid": None,   # Polygon snapshot doesn't include bid/ask
            "ask": None,
            "volume": day.get("v"),
            "high": day.get("h"),
            "low": day.get("l"),
            "open": day.get("o"),
            "change_pct": day.get(" TodaysChangePerc"),
            "prev_close": prev.get("c"),
        }

    return result


# ---------------------------------------------------------------------------
# Historical data
# ---------------------------------------------------------------------------

async def fetch_history(
    session: aiohttp.ClientSession,
    symbol: str,
    start: str = None,
    end: str = None,
    interval: str = "daily",
) -> list[dict]:
    """Fetch daily OHLCV history from Polygon.

    Polygon aggregates endpoint:
      GET /v2/aggs/ticker/{ticker}/range/1/day/{from}/{to}

    Returns: [{date, open, high, low, close, volume}, ...]
    """
    if end is None:
        end = date.today().isoformat()
    if start is None:
        start = (date.today() - timedelta(days=30)).isoformat()

    result = []

    await _rate.wait()
    async with session.get(
        f"{config.POLYGON_BASE_URL}/v2/aggs/ticker/{symbol.upper()}/range/1/day/{start}/{end}",
        params={
            "apiKey": _api_key(),
            "adjusted": "true",
            "sort": "desc",
            "limit": 250,
        },
    ) as resp:
        if resp.status != 200:
            return result
        data = await resp.json()

    for bar in data.get("results", []) or []:
        ts_ms = bar.get("t")
        if ts_ms:
            dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        else:
            dt = None
        result.append({
            "date": dt,
            "open": bar.get("o"),
            "high": bar.get("h"),
            "low": bar.get("l"),
            "close": bar.get("c"),
            "volume": int(bar.get("v", 0)),
        })

    return result


# ---------------------------------------------------------------------------
# Options chain
# ---------------------------------------------------------------------------

async def fetch_expirations(
    session: aiohttp.ClientSession,
    symbol: str,
) -> list[str]:
    """Fetch available option expiration dates.

    Polygon doesn't have a dedicated expirations endpoint.
    We fetch contracts and extract unique expiration dates.

      GET /v3/reference/options/contracts?underlying_ticker={symbol}&limit=250

    Returns: sorted list of YYYY-MM-DD strings
    """
    await _rate.wait()
    async with session.get(
        f"{config.POLYGON_BASE_URL}/v3/reference/options/contracts",
        params={
            "apiKey": _api_key(),
            "underlying_ticker": symbol.upper(),
            "limit": 250,
        },
    ) as resp:
        if resp.status != 200:
            return []
        data = await resp.json()

    dates = set()
    for entry in data.get("results", []) or []:
        d = entry.get("expiration_date")
        if d:
            dates.add(d)
    return sorted(dates)


async def fetch_options_chain(
    session: aiohttp.ClientSession,
    symbol: str,
    expiration: str,
    greeks: bool = True,  # ignored, polygon always includes greeks
) -> dict:
    """Fetch options chain with pricing and greeks.

      GET /v3/snapshot/options/{underlying_ticker}?expiration_date={date}&limit=250

    Returns: {
        "calls": [{strike, bid, ask, last, volume, oi, delta, gamma,
                    theta, vega, iv, ...}, ...],
        "puts": [...],
    }
    """
    result = {"calls": [], "puts": []}

    # Polygon snapshot: get all options for this underlying+expiry
    await _rate.wait()
    async with session.get(
        f"{config.POLYGON_BASE_URL}/v3/snapshot/options/{symbol.upper()}",
        params={
            "apiKey": _api_key(),
            "expiration_date": expiration,
            "limit": 250,
        },
    ) as resp:
        if resp.status != 200:
            return result
        data = await resp.json()

    for entry in data.get("results", []) or []:
        details = entry.get("details", {}) or {}
        day_data = entry.get("day", {}) or {}
        greeks_data = entry.get("greeks", {}) or {}

        opt_type = details.get("contract_type", "").lower()
        strike = details.get("strike_price")

        opt_entry = {
            "strike": strike,
            "bid": day_data.get("bid"),
            "ask": day_data.get("ask"),
            "last": day_data.get("close"),
            "volume": day_data.get("volume"),
            "open_interest": entry.get("open_interest"),
            "expiration_date": details.get("expiration_date"),
            "delta": greeks_data.get("delta"),
            "gamma": greeks_data.get("gamma"),
            "theta": greeks_data.get("theta"),
            "vega": greeks_data.get("vega"),
            "iv": entry.get("implied_volatility"),
        }

        if opt_type == "call":
            result["calls"].append(opt_entry)
        elif opt_type == "put":
            result["puts"].append(opt_entry)

    # Sort by strike
    result["calls"].sort(key=lambda x: x["strike"] or 0)
    result["puts"].sort(key=lambda x: x["strike"] or 0)

    return result


# ---------------------------------------------------------------------------
# Helpers (same logic as tradier_client.py)
# ---------------------------------------------------------------------------

def filter_chain_by_strike(
    chain: dict,
    current_price: float,
    range_pct: float = None,
) -> dict:
    """Filter options chain to strikes within +/-range_pct of current price."""
    if range_pct is None:
        range_pct = config.STRIKE_RANGE_PCT

    lo = current_price * (1 - range_pct)
    hi = current_price * (1 + range_pct)

    return {
        "calls": [c for c in chain["calls"] if lo <= (c["strike"] or 0) <= hi],
        "puts": [p for p in chain["puts"] if lo <= (p["strike"] or 0) <= hi],
    }


def select_expiry(
    expirations: list[str],
    min_days: int = None,
    max_days: int = None,
    prefer_monthly: bool = True,
) -> str | None:
    """Select the best expiration date for a short-dated option trade."""
    if min_days is None:
        min_days = config.DEFAULT_EXPIRY_MIN_DAYS
    if max_days is None:
        max_days = config.DEFAULT_EXPIRY_MAX_DAYS

    today = date.today()
    lo = today + timedelta(days=min_days)
    hi = today + timedelta(days=max_days)

    in_range = [e for e in expirations if e and lo <= date.fromisoformat(e) <= hi]
    if not in_range:
        return None

    if prefer_monthly:
        monthly = []
        for e in in_range:
            ed = date.fromisoformat(e)
            dom = ed.day
            if 14 <= dom <= 21 and ed.weekday() == 4:
                monthly.append(e)
        if monthly:
            return min(monthly, key=lambda d: date.fromisoformat(d))

    return min(in_range, key=lambda d: date.fromisoformat(d))


def select_expiry_for_stock(
    expirations: list[str],
    atr_pct: float = None,
) -> str | None:
    """Auto-select expiry based on stock volatility."""
    if atr_pct is None:
        return select_expiry(expirations)

    if atr_pct < 1.5:
        return select_expiry(expirations, min_days=7, max_days=14)
    elif atr_pct >= 3.0:
        return select_expiry(expirations, min_days=5, max_days=10)
    else:
        return select_expiry(expirations, min_days=5, max_days=14)


# ---------------------------------------------------------------------------
# One-shot fetch
# ---------------------------------------------------------------------------

async def fetch_all(
    session: aiohttp.ClientSession,
    symbol: str,
    benchmark_symbols: list[str] = None,
    expiry: str = None,
) -> dict:
    """One-shot: fetch everything needed for a full analysis.

    Polygon call budget (5 req/min):
      1. Stock snapshot (primary + benchmarks in one call)
      2. Stock daily history
      3. Options expirations
      4. Options chain snapshot (pricing + greeks)

    Returns: {
        "symbol": str,
        "current_price": float | None,
        "quotes": {symbol: {...}},
        "benchmarks": {symbol: {...}},
        "history_daily": [{date, open, high, low, close, volume}, ...],
        "options_chain": {calls: [...], puts: [...]},
        "options_expirations": [str, ...],
        "selected_expiry": str | None,
        "market_clock": {state, ...},
    }
    """
    if benchmark_symbols is None:
        benchmark_symbols = config.DEFAULT_BENCHMARKS

    # 1. Stock quotes — primary + benchmarks in ONE call via snapshot
    all_tickers = [symbol] + benchmark_symbols
    quotes = await fetch_quotes(session, all_tickers)

    current_price = None
    if symbol in quotes:
        current_price = quotes[symbol].get("last")

    # 2 & 3 in "parallel" but sequential due to rate limiting
    # Fetch history
    history = await fetch_history(session, symbol)

    # Fetch expirations
    expirations = await fetch_expirations(session, symbol)

    # 4. Select expiry & fetch options chain
    if expiry is None and expirations and current_price:
        expiry = select_expiry(expirations)

    chain = {"calls": [], "puts": []}
    if expiry:
        chain = await fetch_options_chain(session, symbol, expiry)
        if current_price:
            chain = filter_chain_by_strike(chain, current_price)

    # Market clock (don't burn a call for this on free tier, use simple check)
    # Polygon's /v1/marketstatus is lightweight, but optional.
    clock = {"state": "unknown", "next_open": None, "next_close": None}

    return {
        "symbol": symbol,
        "current_price": current_price,
        "quotes": quotes,
        "benchmarks": {b: quotes.get(b, {}) for b in benchmark_symbols},
        "history_daily": history,
        "options_chain": chain,
        "options_expirations": expirations,
        "selected_expiry": expiry,
        "market_clock": clock,
    }
