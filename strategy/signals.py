"""Signal engine for the Tidewater Crypto Momentum desk (predicted-crypto-week-02).

Every routine is a pure function over plain numbers and lists: no network, no
clock, no files, so the desk can be verified offline.

Why this shape
----------------
predicted.gg ranks entries by annualised MPPM at risk aversion gamma = 10 over
daily equity splits, and one liquidation pins the score at the -100 floor.
The desk therefore trades a handful of liquid Hyperliquid perpetuals, takes
the side of the 72-hour trend only when it is strong relative to the coin's
own realised volatility, sizes each ticket inversely to that volatility, and
fades exposure as a coin's drawdown deepens.  Everything is computed causally
from hourly closes that were already printed.
"""

from __future__ import annotations

import math

HOURS_PER_YEAR = 24 * 365
VOL_FLOOR = 0.20
MIN_RETURNS = 10


def hourly_log_returns(closes: list[float]) -> list[float]:
    """Log returns of consecutive usable closes (both positive and finite)."""
    out: list[float] = []
    for earlier, later in zip(closes, closes[1:]):
        if earlier > 0.0 and later > 0.0 and math.isfinite(earlier) and math.isfinite(later):
            out.append(math.log(later / earlier))
    return out


def realised_vol(closes: list[float], window: int = 72) -> float | None:
    """Annualised standard deviation of the last ``window`` hourly log returns.

    Returns ``None`` when fewer than ``max(MIN_RETURNS, window // 2)``
    returns are available: a volatility estimated from a handful of prints
    would only add noise.
    """
    if window < 2:
        return None
    returns = hourly_log_returns(closes[-(window + 1):])
    if len(returns) < max(MIN_RETURNS, window // 2):
        return None
    average = math.fsum(returns) / len(returns)
    variance = math.fsum((r - average) ** 2 for r in returns) / (len(returns) - 1)
    return math.sqrt(max(variance, 0.0)) * math.sqrt(HOURS_PER_YEAR)


def ewma(values: list[float], span: int) -> float | None:
    """Exponentially weighted moving average with smoothing ``2 / (span + 1)``."""
    if not values or span <= 0:
        return None
    weight = 2.0 / (span + 1.0)
    level = float(values[0])
    for value in values[1:]:
        level = weight * float(value) + (1.0 - weight) * level
    return level


def risk_adjusted_momentum(closes: list[float], lookback: int = 72, vol_window: int = 72) -> float:
    """Total log return over ``lookback`` hours divided by annualised volatility.

    The volatility denominator is floored at ``VOL_FLOOR`` so a quiet coin
    cannot produce an unbounded score.  Positive means an uptrend, negative a
    downtrend, and 0.0 means there is not enough data to say.
    """
    if lookback < 1 or len(closes) < lookback + 1:
        return 0.0
    first, last = closes[-(lookback + 1)], closes[-1]
    if first <= 0.0 or last <= 0.0 or not math.isfinite(first) or not math.isfinite(last):
        return 0.0
    drift = math.log(last / first)
    vol = realised_vol(closes, vol_window)
    if vol is None:
        return 0.0
    return drift / max(vol, VOL_FLOOR)


def direction_of(score: float, threshold: float = 0.05) -> int:
    """+1 for a long signal, -1 for a short signal, 0 when the score is too weak."""
    if score >= threshold:
        return 1
    if score <= -threshold:
        return -1
    return 0


def worst_drawdown(closes: list[float]) -> float:
    """Deepest peak-to-trough fall as a positive fraction (0.05 = five percent)."""
    top = 0.0
    worst = 0.0
    for price in closes:
        if price > top:
            top = price
        if top > 0.0:
            worst = max(worst, (top - price) / top)
    return worst


def drawdown_damper(closes: list[float], soft: float = 0.06, hard: float = 0.25) -> float:
    """Exposure multiplier in [0, 1]: 1.0 up to ``soft`` drawdown, then linear to 0 at ``hard``."""
    dd = worst_drawdown(closes)
    if dd <= soft:
        return 1.0
    if dd >= hard:
        return 0.0
    return (hard - dd) / (hard - soft)


def size_target(score: float, vol: float | None, equity: float, price: float,
                 max_weight: float = 0.15, target_vol: float = 0.30,
                 min_score: float = 0.02) -> float:
    """Dollar notional target for one coin.

    Returns 0.0 for invalid inputs or a score under ``min_score``.  Otherwise
    the inverse-volatility weight ``target_vol / vol`` capped at ``max_weight``
    is applied to equity and scaled by a confidence factor in [0.5, 1.0] that
    grows with the score.  The default ``min_score`` is below
    ``risk.ENTRY_MIN_SCORE`` so every coin whose direction passed the entry
    gate can be sized; the damped strength still scales the ticket.
    """
    if price <= 0.0 or equity <= 0.0 or vol is None or vol <= 0.0:
        return 0.0
    if abs(score) < min_score:
        return 0.0
    weight = min(max_weight, target_vol / max(vol, 1e-6))
    confidence = min(1.0, 0.5 + 0.5 * min(1.0, (abs(score) - min_score) / 0.5))
    return equity * weight * confidence


def slice_notional(target: float, already_sent: int, first_share: float = 0.5) -> float:
    """Notional of the next entry slice.

    ``already_sent`` is the number of slices already placed for this coin:
    0 gives ``first_share`` of the target, 1 gives the remainder, 2 or more
    gives nothing (a position never exceeds its target through slices).
    """
    if target <= 0.0:
        return 0.0
    if already_sent <= 0:
        return target * first_share
    if already_sent == 1:
        return target * (1.0 - first_share)
    return 0.0
