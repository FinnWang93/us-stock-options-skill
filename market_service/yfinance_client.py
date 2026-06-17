"""Yahoo Finance direct HTTP client — quotes, history, options chain with Greeks.

No API key required. Uses raw HTTP requests to Yahoo Finance APIs with
crumb-based authentication (no yfinance dependency). All public async
functions delegate to asyncio.to_thread() for blocking I/O.

Interface matches tradier_client.py / polygon_client.py so snapshot_builder.py
works unchanged.
"""

import asyncio
import json
import math
import time
import requests
from datetime import datetime, date, timedelta, timezone

from . import config
from . import bs_greeks


# ---------------------------------------------------------------------------
# Yahoo Finance session helpers
# ---------------------------------------------------------------------------

def _new_session():
    """Create a requests session with proper headers for Yahoo Finance."""
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return s


def _get_crumb(session: requests.Session = None) -> tuple[requests.Session, str]:
    """Acquire a Yahoo Finance crumb for API access.

    Returns: (session, crumb)
    """
    own_session = session is None
    if own_session:
        session = _new_session()

    # Step 1: consent cookie
    session.get("https://fc.yahoo.com/", timeout=15)

    # Step 2: crumb
    resp = session.get(
        "https://query2.finance.yahoo.com/v1/test/getcrumb",
        timeout=15,
    )
    crumb = resp.text.strip() if resp.status_code == 200 else ""

    if own_session:
        return session, crumb
    return session, crumb


# ---------------------------------------------------------------------------
# Quotes
# ---------------------------------------------------------------------------

async def fetch_quotes(
    session,  # kept for interface compatibility, unused
    symbols: list[str],
    greeks: bool = False,  # unused
) -> dict:
    """Fetch stock quotes via Yahoo Finance chart API.

    Returns: {symbol: {last, bid, ask, volume, change_pct, prev_close, ...}}
    """
    def _fetch():
        sess, crumb = _get_crumb()
        result = {}

        for sym in symbols:
            try:
                resp = sess.get(
                    f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                    params={"interval": "1d", "range": "5d", "crumb": crumb},
                    timeout=15,
                )
                if resp.status_code != 200:
                    result[sym] = {"symbol": sym}
                    continue

                data = resp.json()
                meta = data.get("chart", {}).get("result", [{}])[0].get("meta", {})
                quotes = data.get("chart", {}).get("result", [{}])[0].get("indicators", {}).get("quote", [{}])[0] or {}

                closes = quotes.get("close", [])
                prev_closes = meta.get("previousClose")
                last = None
                change_pct = None
                for c in reversed(closes):
                    if c is not None:
                        last = c
                        break

                if last is not None and prev_closes and prev_closes > 0:
                    change_pct = (last - prev_closes) / prev_closes * 100

                result[sym] = {
                    "symbol": sym,
                    "last": last,
                    "bid": None,
                    "ask": None,
                    "volume": int(quotes.get("volume", [0])[-1]) if quotes.get("volume") else None,
                    "change_pct": change_pct,
                    "prev_close": prev_closes,
                    "high": meta.get("regularMarketDayHigh") or meta.get("dayHigh"),
                    "low": meta.get("regularMarketDayLow") or meta.get("dayLow"),
                    "open": meta.get("regularMarketOpen") or meta.get("open"),
                }
            except Exception:
                result[sym] = {"symbol": sym}

        return result

    return await asyncio.to_thread(_fetch)


# ---------------------------------------------------------------------------
# Historical data
# ---------------------------------------------------------------------------

async def fetch_history(
    session,  # unused
    symbol: str,
    start: str = None,
    end: str = None,
    interval: str = "daily",  # unused, returns daily
) -> list[dict]:
    """Fetch daily OHLCV history via Yahoo Finance chart API.

    Returns: [{date, open, high, low, close, volume}, ...] (newest first)
    """
    def _fetch():
        try:
            sess, crumb = _get_crumb()
            resp = sess.get(
                f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                params={"interval": "1d", "range": "1mo", "crumb": crumb},
                timeout=15,
            )
            if resp.status_code != 200:
                return []

            data = resp.json()
            result_data = data.get("chart", {}).get("result", [{}])[0]
            timestamps = result_data.get("timestamp", [])
            quotes = result_data.get("indicators", {}).get("quote", [{}])[0] or {}

            result = []
            for i, ts in enumerate(timestamps):
                dt_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
                result.append({
                    "date": dt_str,
                    "open": float(quotes.get("open", [0])[i] or 0) if i < len(quotes.get("open", [])) else 0,
                    "high": float(quotes.get("high", [0])[i] or 0) if i < len(quotes.get("high", [])) else 0,
                    "low": float(quotes.get("low", [0])[i] or 0) if i < len(quotes.get("low", [])) else 0,
                    "close": float(quotes.get("close", [0])[i] or 0) if i < len(quotes.get("close", [])) else 0,
                    "volume": int(quotes.get("volume", [0])[i] or 0) if i < len(quotes.get("volume", [])) else 0,
                })

            result.reverse()
            return result
        except Exception:
            return []

    return await asyncio.to_thread(_fetch)


# ---------------------------------------------------------------------------
# Options chain
# ---------------------------------------------------------------------------

async def fetch_expirations(
    session,  # unused
    symbol: str,
    current_price: float = None,  # unused
) -> list[str]:
    """Fetch available option expiration dates.

    Returns: sorted list of YYYY-MM-DD strings
    """
    def _fetch():
        try:
            sess, crumb = _get_crumb()
            resp = sess.get(
                f"https://query2.finance.yahoo.com/v7/finance/options/{symbol}",
                params={"crumb": crumb},
                timeout=15,
            )
            if resp.status_code != 200:
                return []

            data = resp.json()
            result = data.get("optionChain", {}).get("result", [{}])[0]
            timestamps = result.get("expirationDates", [])

            return sorted(
                datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
                for ts in timestamps if ts
            )
        except Exception:
            return []

    return await asyncio.to_thread(_fetch)


async def fetch_options_chain(
    session,  # unused
    symbol: str,
    expiration: str,
    greeks: bool = True,  # if True, inject BS-computed Greeks
    current_price_for_greeks: float = None,
) -> dict:
    """Fetch options chain with pricing via Yahoo Finance.

    Injects Greeks via Black-Scholes when greeks=True.

    Returns: {
        "calls": [{strike, bid, ask, last, volume, oi, delta, gamma,
                    theta, vega, iv, expiration_type, ...}, ...],
        "puts": [...],
    }
    """
    def _fetch():
        result = {"calls": [], "puts": []}

        try:
            # Convert YYYY-MM-DD to Unix timestamp (UTC, matching Yahoo's format)
            exp_date = datetime.strptime(expiration, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            exp_ts = int(exp_date.timestamp())

            sess, crumb = _get_crumb()
            resp = sess.get(
                f"https://query2.finance.yahoo.com/v7/finance/options/{symbol}",
                params={"date": str(exp_ts), "crumb": crumb},
                timeout=15,
            )
            if resp.status_code != 200:
                return result

            data = resp.json()
            options_list = (
                data.get("optionChain", {})
                .get("result", [{}])[0]
                .get("options", [])
            )
            if not options_list:
                return result

            options_data = options_list[0]
            for side in ("calls", "puts"):
                for opt in options_data.get(side, []):
                    bid = opt.get("bid")
                    ask = opt.get("ask")
                    vol = opt.get("volume")
                    oi = opt.get("openInterest")
                    iv = opt.get("impliedVolatility")

                    entry = {
                        "strike": float(opt.get("strike", 0)),
                        "bid": float(bid) if bid is not None else None,
                        "ask": float(ask) if ask is not None else None,
                        "last": float(opt.get("lastPrice", 0) or 0),
                        "volume": int(vol) if vol is not None else 0,
                        "open_interest": int(oi) if oi is not None else 0,
                        "iv": round(float(iv), 4) if iv is not None and iv > 0 else None,
                        "expiration_date": expiration,
                        "expiration_type": _expiry_type(expiration),
                        "in_the_money": bool(opt.get("inTheMoney", False)),
                    }
                    result[side].append(entry)

        except Exception:
            pass

        return result

    chain = await asyncio.to_thread(_fetch)

    if current_price_for_greeks:
        bs_greeks.greeks_for_chain(chain, current_price_for_greeks)

    return chain


# ---------------------------------------------------------------------------
# Helpers (shared with polygon_client.py / tradier_client.py)
# ---------------------------------------------------------------------------

def _expiry_type(expiration: str) -> str:
    """Rough heuristic: classify expiration as weekly or monthly."""
    try:
        dt = date.fromisoformat(expiration)
    except (ValueError, TypeError):
        return "weekly"
    dom = dt.day
    if dt.weekday() == 4 and 15 <= dom <= 21:
        return "monthly"
    return "weekly"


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
    """Select the best expiration date for a short-dated option trade.

    Prefers standard Friday expirations (both weekly and monthly).
    """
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

    # Prefer Friday expirations (standard weekly/monthly options)
    fridays = [e for e in in_range if date.fromisoformat(e).weekday() == 4]
    if not fridays:
        return min(in_range, key=lambda d: date.fromisoformat(d))

    if prefer_monthly:
        monthly = []
        for e in fridays:
            ed = date.fromisoformat(e)
            dom = ed.day
            if 15 <= dom <= 21:
                monthly.append(e)
        if monthly:
            return min(monthly, key=lambda d: date.fromisoformat(d))

    return min(fridays, key=lambda d: date.fromisoformat(d))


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
    session,  # unused by Yahoo Finance client
    symbol: str,
    benchmark_symbols: list[str] = None,
    expiry: str = None,
) -> dict:
    """One-shot: fetch everything needed for a full analysis.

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

    all_symbols = [symbol] + benchmark_symbols
    quotes = await fetch_quotes(None, all_symbols)

    current_price = None
    if symbol in quotes:
        current_price = quotes[symbol].get("last")

    history_task = asyncio.create_task(fetch_history(None, symbol))
    expirations_task = asyncio.create_task(fetch_expirations(None, symbol))

    history = await history_task
    expirations = await expirations_task

    if expiry is None and expirations:
        expiry = select_expiry(expirations)

    chain = {"calls": [], "puts": []}
    if expiry:
        chain = await fetch_options_chain(None, symbol, expiry, current_price_for_greeks=current_price)
        if current_price:
            chain = filter_chain_by_strike(chain, current_price)

    return {
        "symbol": symbol,
        "current_price": current_price,
        "quotes": quotes,
        "benchmarks": {b: quotes.get(b, {}) for b in benchmark_symbols},
        "history_daily": history,
        "options_chain": chain,
        "options_expirations": expirations,
        "selected_expiry": expiry,
        "market_clock": {"state": "unknown"},
    }
