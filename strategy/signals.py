"""Signal library for the Tidewater Crypto Momentum desk (predicted-crypto-week-02).

Pure functions only: plain numbers and lists in, plain numbers out, so the
whole module is unit-tested offline without network access.

Design
------
The venue scores annualised MPPM(gamma = 10) over daily equity splits.  The
gamma=10 penalty punishes daily volatility steeply and a single liquidation
scores -100, so the desk trades a small number of liquid crypto perpetuals,
sized inversely to their realised volatility, and only takes a position when
hourly momentum is clearly positive (long) or clearly negative (short).
Everything is computed causally from hourly closes.
"""

from __future__ import annotations

import math

HOURS_PER_YEAR = 24 * 365


def log_returns(closes: list[float]) -> list[float]:
    """Consecutive log returns; empty when fewer than two closes are given."""
    out: list[float] = []
    for prev, cur in zip(closes, closes[1:]):
        if prev > 0.0 and cur > 0.0 and math.isfinite(prev) and math.isfinite(cur):
            out.append(math.log(cur / prev))
    return out


def volatility(closes: list[float], window: int = 72) -> float | None:
    """Annualised volatility of the last ``window`` hourly log returns.

    Returns None when there are too few observations to estimate it: at
    least half the window (and never fewer than ten returns) is required.
    """
    if window < 2:
        return None
    rets = log_returns(closes[-(window + 1):])
    if len(rets) < max(10, window // 2):
        return None
    mean = math.fsum(rets) / len(rets)
    var = math.fsum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(max(var, 0.0)) * math.sqrt(HOURS_PER_YEAR)


def ema(values: list[float], span: int) -> float | None:
    """Exponential moving average with smoothing ``2/(span+1)``."""
    if not values or span <= 0:
        return None
    alpha = 2.0 / (span + 1.0)
    out = float(values[0])
    for v in values[1:]:
        out = alpha * float(v) + (1.0 - alpha) * out
    return out


def momentum_score(closes: list[float], lookback: int = 72, vol_window: int = 72) -> float:
    """Risk-adjusted momentum over ``lookback`` hours: total log return divided
    by the annualised volatility (floored at 0.20 so a quiet coin cannot get an
    unbounded score).  Positive = uptrend, negative = downtrend, 0 = no data."""
    if lookback < 1 or len(closes) < lookback + 1:
        return 0.0
    start = closes[-(lookback + 1)]
    end = closes[-1]
    if start <= 0.0 or end <= 0.0 or not math.isfinite(start) or not math.isfinite(end):
        return 0.0
    total = math.log(end / start)
    vol = volatility(closes, vol_window)
    if vol is None:
        return 0.0
    return total / max(vol, 0.20)


def trend_direction(score: float, threshold: float = 0.05) -> int:
    """+1 for a long signal, -1 for a short signal, 0 for no signal."""
    if score >= threshold:
        return 1
    if score <= -threshold:
        return -1
    return 0


def max_drawdown(closes: list[float]) -> float:
    """Maximum peak-to-trough decline as a positive fraction (0.05 = 5%)."""
    peak = 0.0
    worst = 0.0
    for p in closes:
        if p > peak:
            peak = p
        if peak > 0.0:
            worst = max(worst, (peak - p) / peak)
    return worst


def drawdown_guard(closes: list[float], soft: float = 0.06, hard: float = 0.25) -> float:
    """Multiplier in [0, 1] that fades exposure as drawdown deepens.

    Full exposure while drawdown is at or below ``soft``; it falls linearly
    to zero at ``hard`` and stays at zero beyond it.
    """
    dd = max_drawdown(closes)
    if dd <= soft:
        return 1.0
    if dd >= hard:
        return 0.0
    return (hard - dd) / (hard - soft)


def position_target(score: float, vol: float | None, equity: float, price: float,
                      max_weight: float = 0.15, target_vol: float = 0.30,
                      min_score: float = 0.05) -> float:
    """Notional target (USD) for one symbol.

    * 0 when the score is below ``min_score`` or the price/volatility is invalid.
    * Inverse-volatility weight ``target_vol / vol`` capped at ``max_weight``.
    * Confidence scaling in [0.5, 1.0] from the score strength.
    """
    if price <= 0.0 or equity <= 0.0 or vol is None or vol <= 0.0:
        return 0.0
    if abs(score) < min_score:
        return 0.0
    raw_weight = min(max_weight, target_vol / max(vol, 1e-6))
    confidence = min(1.0, 0.5 + 0.5 * min(1.0, (abs(score) - min_score) / 0.5))
    return equity * raw_weight * confidence


def tranche_notional(target: float, placed: int, first_share: float = 0.5) -> float:
    """Notional of the next entry tranche.

    ``placed`` is how many tranches for this symbol were already sent:
    0 -> first_share of the target, 1 -> the remainder, 2+ -> 0.
    """
    if target <= 0.0:
        return 0.0
    if placed <= 0:
        return target * first_share
    if placed == 1:
        return target * (1.0 - first_share)
    return 0.0
