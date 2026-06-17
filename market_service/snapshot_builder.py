"""Builds latest_snapshot.json from Tradier data (quotes + options chain + history).

Generic — works with any US stock symbol.
"""

import json
from datetime import datetime
from . import config


def build_snapshot(
    primary_symbol: str,
    quotes: dict,
    history_daily: list[dict],
    options_chain: dict = None,
    options_expirations: list[str] = None,
    selected_expiry: str = None,
    benchmarks: dict = None,
    market_clock: dict = None,
) -> dict:
    """Build the complete analysis snapshot from Tradier data.

    Args:
        primary_symbol: main stock ticker (e.g. "NVDA")
        quotes: {symbol: {last, bid, ask, volume, change_pct, ...}}
        history_daily: [{date, open, high, low, close, volume}, ...]
        options_chain: {"calls": [...], "puts": [...]} with greeks
        options_expirations: list of all available expiry dates
        selected_expiry: the expiry chosen for this analysis
        benchmarks: benchmark quotes, e.g. {"QQQ": {...}, "SPY": {...}}
        market_clock: {state, next_open, next_close}

    Returns: dict for dumping as latest_snapshot.json
    """
    symbol_data = quotes.get(primary_symbol, {})
    last_price = symbol_data.get("last")
    change_pct = symbol_data.get("change_pct")

    # Calculate intraday range from history if available
    intraday_high = None
    intraday_low = None
    if history_daily:
        recent = history_daily[:1]
        if recent:
            intraday_high = recent[0].get("high")
            intraday_low = recent[0].get("low")
            if not last_price:
                last_price = recent[0].get("close")

    # Build primary section
    snapshot = {
        "timestamp": datetime.now().astimezone().isoformat(),
        "primary": {
            "symbol": primary_symbol,
            "last_price": last_price,
            "change_pct": change_pct,
            "intraday_high": intraday_high,
            "intraday_low": intraday_low,
            "daily_history": history_daily,
            "atr_14": _calc_atr(history_daily),
        },
        "benchmarks": [],
        "regime": {},
        "market_clock": market_clock or {},
    }

    # Build benchmark sections
    if benchmarks:
        for bm_symbol, bm_data in benchmarks.items():
            entry = {
                "symbol": bm_symbol,
                "last_price": bm_data.get("last"),
                "change_pct": bm_data.get("change_pct"),
            }
            snapshot["benchmarks"].append(entry)

    # Determine regime
    tsla_pct = change_pct or 0.0
    qqq_data = benchmarks.get("QQQ", {}) if benchmarks else {}
    qqq_pct = qqq_data.get("change_pct")
    snapshot["regime"] = _determine_regime(tsla_pct, qqq_pct)

    # Options section
    snapshot["options"] = {}
    if options_chain:
        snapshot["options"]["calls"] = options_chain.get("calls", [])
        snapshot["options"]["puts"] = options_chain.get("puts", [])

        # Compute ATM IV from the nearest strike
        atm_iv = _find_atm_iv(options_chain, last_price)
        if atm_iv:
            snapshot["options"]["atm_iv"] = atm_iv

    if options_expirations:
        snapshot["options"]["expirations"] = options_expirations

    if selected_expiry:
        snapshot["options"]["selected_expiry"] = selected_expiry

    return snapshot


def save_snapshot(snapshot: dict):
    """Write snapshot to disk."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.SNAPSHOT_PATH, "w") as f:
        json.dump(snapshot, f, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _calc_atr(history: list[dict], period: int = 14) -> float | None:
    """Simple ATR from daily OHLCV history."""
    if not history or len(history) < period + 1:
        return None

    trs = []
    for i in range(min(period, len(history) - 1)):
        h = history[i].get("high") or 0
        l = history[i].get("low") or 0
        prev_c = history[i + 1].get("close") or 0
        tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
        trs.append(tr)

    if not trs:
        return None
    return round(sum(trs) / len(trs), 2)


def _find_atm_iv(chain: dict, current_price: float) -> float | None:
    """Find ATM implied volatility (average of nearest put and call IV)."""
    if not current_price:
        return None

    all_strikes = []
    for opt in chain.get("calls", []):
        if opt.get("iv") is not None:
            all_strikes.append((opt["strike"], "call", opt["iv"]))
    for opt in chain.get("puts", []):
        if opt.get("iv") is not None:
            all_strikes.append((opt["strike"], "put", opt["iv"]))

    if not all_strikes:
        return None

    all_strikes.sort(key=lambda x: abs(x[0] - current_price))
    nearest = all_strikes[:2]  # nearest call + nearest put
    if not nearest:
        return None
    return round(sum(x[2] for x in nearest) / len(nearest), 4)


def _determine_regime(symbol_change_pct: float, qqq_change_pct: float | None) -> dict:
    """Determine market regime and relative strength."""
    regime = "unknown"
    relative = "unknown"

    if qqq_change_pct is not None:
        if qqq_change_pct < -0.5:
            regime = "risk_off"
        elif qqq_change_pct > 0.5:
            regime = "risk_on"
        else:
            regime = "chop"

        diff = symbol_change_pct - qqq_change_pct
        if diff > 0.5:
            relative = "stronger"
        elif diff < -0.5:
            relative = "weaker"
        else:
            relative = "neutral"
    else:
        if symbol_change_pct < -1.0:
            regime = "risk_off"
        elif symbol_change_pct > 1.0:
            regime = "risk_on"
        else:
            regime = "chop"

    return {
        "market_regime": regime,
        "relative_strength_vs_benchmark": relative,
    }
