import os
from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).parent.parent / ".env")

# ---------------------------------------------------------------------------
# API provider selection
# "yfinance"  — free, no API key, options chain + IV (no Greeks, computed via BS)
# "polygon"  — stock + options chain + greeks (free tier: 5 req/min)
# "tradier"  — full options chain + greeks + real-time quotes (sandbox: free)
# "twelvedata" — stock candles only, no options data
# ---------------------------------------------------------------------------
API_PROVIDER = os.getenv("API_PROVIDER", "yfinance").lower()

# ---------------------------------------------------------------------------
# Polygon.io API
# ---------------------------------------------------------------------------
POLYGON_API_KEY = os.getenv("POLYGON_API_KEY")
POLYGON_BASE_URL = "https://api.polygon.io"

# ---------------------------------------------------------------------------
# Tradier API (legacy / alternative)
# ---------------------------------------------------------------------------
TRADIER_API_KEY = os.getenv("TRADIER_API_KEY")
TRADIER_BASE_URL = os.getenv(
    "TRADIER_BASE_URL", "https://sandbox.tradier.com/v1"
)

# ---------------------------------------------------------------------------
# Twelve Data API (legacy / fallback)
# ---------------------------------------------------------------------------
TWELVE_DATA_API_KEY = os.getenv("TWELVE_DATA_API_KEY")
TWELVE_DATA_BASE_URL = "https://api.twelvedata.com"
TWELVE_DATA_WS_URL = "wss://ws.twelvedata.com/v1/quotes/price"
TWELVE_DATA_INTERVALS = ["1min", "5min", "15min"]
TWELVE_DATA_REST_POLL_INTERVAL = 60
TWELVE_DATA_SNAPSHOT_INTERVAL = 30

# ---------------------------------------------------------------------------
# Option expiry defaults (auto-select range in days)
# ---------------------------------------------------------------------------
DEFAULT_EXPIRY_MIN_DAYS = 5
DEFAULT_EXPIRY_MAX_DAYS = 14

# ---------------------------------------------------------------------------
# Options chain strike filter range (±% around current price)
# ---------------------------------------------------------------------------
STRIKE_RANGE_PCT = 0.15  # ±15%

# ---------------------------------------------------------------------------
# Default benchmarks and sector mapping
# ---------------------------------------------------------------------------
DEFAULT_BENCHMARKS = ["QQQ", "SPY"]

SECTOR_BENCHMARKS = {
    "Technology": ["QQQ"],
    "Electronic Technology": ["QQQ"],
    "Finance": ["XLF"],
    "Energy": ["XLE"],
    "Energy Minerals": ["XLE"],
    "Healthcare": ["XLV"],
    "Health Technology": ["XLV"],
    "Consumer Discretionary": ["XLY"],
    "Consumer Non-Durables": ["XLP"],
    "Consumer Staples": ["XLP"],
    "Industrial": ["XLI"],
    "Producer Manufacturing": ["XLI"],
    "Materials": ["XLB"],
    "Non-Energy Minerals": ["XLB"],
    "Real Estate": ["XLRE"],
    "Utilities": ["XLU"],
    "Communication": ["XLC"],
    "Communications": ["XLC"],
}

# ---------------------------------------------------------------------------
# Data directories
# ---------------------------------------------------------------------------
DATA_DIR = Path(__file__).parent / "data"
SNAPSHOT_PATH = DATA_DIR / "latest_snapshot.json"
EVENT_PATH = DATA_DIR / "latest_event.json"


def get_benchmarks_for_symbol(symbol: str, manual_override: list[str] = None) -> list[str]:
    """Return appropriate benchmark symbols for a stock.

    If manually overridden, use that. Otherwise look up sector.
    Sector lookup requires a separate API call (Tradier doesn't expose
    sector in its basic endpoints), so the caller should pass the sector
    or fall back to DEFAULT_BENCHMARKS.
    """
    if manual_override:
        return manual_override
    return DEFAULT_BENCHMARKS
