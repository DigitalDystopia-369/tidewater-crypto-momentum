"""Risk controls for the Tidewater Crypto Momentum desk.

All functions are pure and unit-tested offline.
"""

from __future__ import annotations

MAX_GROSS_EXPOSURE = 0.60     # keep well inside the venue's margin: never more than 60% of equity
MAX_SINGLE_WEIGHT = 0.15      # at most 15% of equity notional in one coin
MAX_NAMES = 5                  # at most five coins at once
MIN_ORDER_NOTIONAL = 200.0    # skip dust orders (they only add fee/funding noise)
STOP_LOSS_PCT = 0.04          # exit a 4% adverse move from entry
TAKE_PROFIT_PCT = 0.10        # take profit after a 10% favourable move
TREND_THRESHOLD = 0.03        # minimum |risk-adjusted momentum| to take a position


def allowed_notional(equity: float, current_gross: float, price: float,
                       max_weight: float = MAX_SINGLE_WEIGHT) -> float:
    """How much new notional may be opened right now (>= 0)."""
    if equity <= 0.0 or price <= 0.0:
        return 0.0
    headroom = equity * MAX_GROSS_EXPOSURE - current_gross
    per_name = equity * max_weight
    return max(0.0, min(headroom, per_name))


def should_exit(direction: int, entry_price: float, last_price: float) -> str | None:
    """Return a reason string when an open position should be closed.

    ``direction`` is +1 for a long position and -1 for a short.
    """
    if direction == 0 or entry_price <= 0.0 or last_price <= 0.0:
        return None
    move = (last_price / entry_price - 1.0) * direction
    if move <= -STOP_LOSS_PCT:
        return "stop_loss"
    if move >= TAKE_PROFIT_PCT:
        return "take_profit"
    return None


def clamp_weight(weight: float) -> float:
    return max(0.0, min(MAX_SINGLE_WEIGHT, weight))
