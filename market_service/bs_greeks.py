"""Black-Scholes Greeks calculator.

Injects delta, gamma, theta, vega into option chain entries from yfinance.
yfinance provides IV but not Greeks, so we compute them here.

Uses scipy.stats.norm if available; falls back to math.erf approximation.
"""

import math
from datetime import date
from . import config

try:
    from scipy.stats import norm

    def _norm_cdf(x):
        return norm.cdf(x)

    def _norm_pdf(x):
        return norm.pdf(x)

    SCIPY_AVAILABLE = True
except ImportError:
    SCIPY_AVAILABLE = False


def _erf_norm_cdf(x):
    """Normal CDF via the error function (pure-math fallback)."""
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _erf_norm_pdf(x):
    """Normal PDF via the exponential (pure-math fallback)."""
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def greeks_for_chain(
    chain: dict,
    current_price: float,
    risk_free: float = 0.05,
) -> dict:
    """Compute and inject Greeks into every option in an options chain.

    Args:
        chain: {"calls": [{strike, iv, expiration_date, ...}, ...],
                "puts":  [{strike, iv, expiration_date, ...}, ...]}
        current_price: current spot price
        risk_free: risk-free interest rate (default 5%)

    Returns:
        Same chain with delta/gamma/theta/vega fields added in-place.
    """
    if SCIPY_AVAILABLE:
        norm_cdf = _norm_cdf
        norm_pdf = _norm_pdf
    else:
        norm_cdf = _erf_norm_cdf
        norm_pdf = _erf_norm_pdf

    today = date.today()

    for side in ("calls", "puts"):
        for opt in chain.get(side, []):
            strike = opt.get("strike")
            iv = opt.get("iv")
            exp_date = opt.get("expiration_date")

            if not all([strike, iv is not None, exp_date]):
                continue

            iv = float(iv) if iv else 0.0
            S = current_price
            K = float(strike)

            # Time to expiry in years
            try:
                T = max((date.fromisoformat(exp_date) - today).days / 365.0, 1 / 365)
            except (ValueError, TypeError):
                T = 7 / 365  # fallback: ~1 week

            if iv <= 0 or T <= 0:
                opt["delta"] = None
                opt["gamma"] = None
                opt["theta"] = None
                opt["vega"] = None
                continue

            # Black-Scholes pricing
            sigma = iv * math.sqrt(T)
            r = risk_free

            if sigma <= 0:
                opt["delta"] = None
                opt["gamma"] = None
                opt["theta"] = None
                opt["vega"] = None
                continue

            d1 = (math.log(S / K) + (r + 0.5 * iv * iv) * T) / (iv * math.sqrt(T))
            d2 = d1 - iv * math.sqrt(T)

            nd1 = norm_cdf(d1)
            n_d1 = norm_pdf(d1)

            delta = nd1 if side == "calls" else nd1 - 1
            gamma = n_d1 / (S * iv * math.sqrt(T))
            theta = (
                -(S * n_d1 * iv) / (2 * math.sqrt(T))
                - r * K * math.exp(-r * T) * norm_cdf(d2)
            ) / 365  # daily theta
            if side == "puts":
                nd2 = norm_cdf(-d2)
                theta = (
                    -(S * n_d1 * iv) / (2 * math.sqrt(T))
                    + r * K * math.exp(-r * T) * nd2
                ) / 365
            vega = S * n_d1 * math.sqrt(T) / 100  # vega per 1% IV change

            opt["delta"] = round(delta, 4)
            opt["gamma"] = round(gamma, 6) if abs(gamma) < 1e6 else None
            opt["theta"] = round(theta, 6)
            opt["vega"] = round(vega, 4)

    return chain
