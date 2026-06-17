"""Main market service — polls REST API for data and builds snapshots.

Generic — works with any US stock symbol.
Start with: python run.py --symbol NVDA
"""

import asyncio
import signal
import argparse
import aiohttp
from datetime import datetime

from . import config

# Provider-aware import
if config.API_PROVIDER == "yfinance":
    from .yfinance_client import fetch_all
elif config.API_PROVIDER == "polygon":
    from .polygon_client import fetch_all
elif config.API_PROVIDER == "tradier":
    from .tradier_client import fetch_all
else:
    raise RuntimeError(f"Unknown API_PROVIDER: {config.API_PROVIDER}")

from .snapshot_builder import build_snapshot, save_snapshot
from .event_engine import detect_events, save_event


class MarketService:
    """Background service that maintains market data for options analysis."""

    def __init__(self, symbol: str, benchmarks: list[str] = None, expiry: str = None):
        self.symbol = symbol
        self.benchmarks = benchmarks or config.DEFAULT_BENCHMARKS
        self.expiry_override = expiry
        self.latest_snapshot: dict = {}
        self._running = False

    async def run(self):
        """Start service — poll REST API periodically."""
        self._running = True
        print(f"[Service] Starting Market Service for {self.symbol}")
        print(f"[Service] Benchmarks: {self.benchmarks}")
        print(f"[Service] API: {config.API_PROVIDER}")

        async with aiohttp.ClientSession() as session:
            while self._running:
                try:
                    data = await fetch_all(
                        session,
                        self.symbol,
                        self.benchmarks,
                        self.expiry_override,
                    )
                    self._build_snapshot(data)
                except Exception as e:
                    print(f"[Service] Poll error: {e}")

                await asyncio.sleep(60)  # 60s between refreshes

    def _build_snapshot(self, data: dict):
        snapshot = build_snapshot(
            primary_symbol=self.symbol,
            quotes=data["quotes"],
            history_daily=data["history_daily"],
            options_chain=data["options_chain"],
            options_expirations=data["options_expirations"],
            selected_expiry=data["selected_expiry"],
            benchmarks=data["benchmarks"],
            market_clock=data["market_clock"],
        )
        save_snapshot(snapshot)

        event = detect_events(snapshot, self.latest_snapshot)
        if event:
            save_event(event)
            print(f"[Event] {event['event_type']}: {event['summary']}")

        self.latest_snapshot = snapshot

        primary = snapshot.get("primary", {})
        price = primary.get("last_price", "N/A")
        regime = snapshot.get("regime", {}).get("market_regime", "N/A")
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[Snapshot] {ts} | {self.symbol} ${price} | regime: {regime}")

    def stop(self):
        self._running = False


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", type=str, required=True)
    parser.add_argument("--benchmarks", type=str, default="QQQ,SPY")
    parser.add_argument("--expiry", type=str, default=None)
    args = parser.parse_args()

    benchmarks = [b.strip() for b in args.benchmarks.split(",")]

    service = MarketService(args.symbol, benchmarks, args.expiry)

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, service.stop)

    try:
        await service.run()
    except asyncio.CancelledError:
        pass
    finally:
        service.stop()
        print("[Service] Stopped.")


if __name__ == "__main__":
    asyncio.run(main())
