#!/usr/bin/env python3
"""One-shot data fetch via yfinance, Polygon.io, or Tradier.

Usage:
    python fetch_now.py --symbol NVDA
    python fetch_now.py --symbol TSLA --expiry 2026-06-12 --benchmarks QQQ,SPY

Default provider: yfinance (no API key required).
Set API_PROVIDER in .env to switch between yfinance/polygon/tradier.
"""

import asyncio
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import aiohttp
from market_service import config

# Select provider based on available keys
_provider = config.API_PROVIDER
if _provider == "yfinance":
    from market_service.yfinance_client import fetch_all
elif _provider == "polygon":
    from market_service.polygon_client import fetch_all
elif _provider == "tradier":
    from market_service.tradier_client import fetch_all
else:
    print(f"[fetch_now] Unknown API_PROVIDER: {_provider}", file=sys.stderr)
    sys.exit(1)

from market_service.snapshot_builder import build_snapshot, save_snapshot
from trade_memory.state_manager import init_empty_state


async def fetch(symbol: str, expiry: str = None, benchmarks: list[str] = None):
    init_empty_state()

    async with aiohttp.ClientSession() as session:
        data = await fetch_all(session, symbol, benchmarks, expiry)

    snapshot = build_snapshot(
        primary_symbol=symbol,
        quotes=data["quotes"],
        history_daily=data["history_daily"],
        options_chain=data["options_chain"],
        options_expirations=data["options_expirations"],
        selected_expiry=data["selected_expiry"],
        benchmarks=data["benchmarks"],
        market_clock=data.get("market_clock", {}),
    )
    save_snapshot(snapshot)

    # Print summary
    primary = snapshot.get("primary", {})
    price = primary.get("last_price", "N/A")
    atr = primary.get("atr_14", "N/A")
    opts = snapshot.get("options", {})
    expiry_used = opts.get("selected_expiry", "N/A")
    atm_iv = opts.get("atm_iv", "N/A")
    regime = snapshot.get("regime", {}).get("market_regime", "N/A")

    puts_count = len(opts.get("puts", []))
    calls_count = len(opts.get("calls", []))

    iv_str = f"{atm_iv:.1%}" if isinstance(atm_iv, (int, float)) else "N/A"
    print(
        "{} ${} | ATR14:{} expiry:{} IV:{} puts:{} calls:{} | regime:{} [{}]".format(
            symbol, price, atr, expiry_used, iv_str,
            puts_count, calls_count, regime, _provider,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fetch market data for options analysis.")
    parser.add_argument("--symbol", type=str, required=True,
                        help="Stock ticker (e.g. NVDA, TSLA, AAPL)")
    parser.add_argument("--expiry", type=str, default=None,
                        help="Option expiration date YYYY-MM-DD (auto-select if omitted)")
    parser.add_argument("--benchmarks", type=str, default="QQQ,SPY",
                        help="Comma-separated benchmark tickers (default: QQQ,SPY)")
    parser.add_argument("--provider", type=str, default=None,
                        help="Override API provider (yfinance, polygon, tradier)")
    args = parser.parse_args()

    if args.provider:
        _provider = args.provider
        if _provider == "yfinance":
            from market_service.yfinance_client import fetch_all
        elif _provider == "polygon":
            from market_service.polygon_client import fetch_all
        elif _provider == "tradier":
            from market_service.tradier_client import fetch_all
        else:
            print(f"Unknown provider: {_provider}", file=sys.stderr)
            sys.exit(1)

    benchmarks = [b.strip() for b in args.benchmarks.split(",") if b.strip()]

    asyncio.run(fetch(args.symbol, args.expiry, benchmarks))
