"""Risk controls for the Tidewater Crypto Momentum desk.

All functions are pure and unit-tested offline.  The constants are the
portfolio's hard guard rails: they keep gross exposure far below the venue's
margin so that no single adverse move can liquidate a position (a single
liquidation scores the entry at the -100 floor).
"""

from __future__ import annotations

MAX_GROSS_EXPOSURE = 0.60     # keep well inside the venue's margin: never more than 60% of equity
MAX_SINGLE_WEIGHT = 0.15      # at most 15% of equity notional in one coin
MAX_NAMES = 5                  # at most five coins at once
MIN_ORDER_NOTIONAL = 200.0    # skip dust orders (they only add fee/funding noise)
STOP_LOSS_PCT = 0.04          # exit a 4% adverse move from entry
TAKE_PROFIT_PCT = 0.10        # take profit after a 10% favourable move
TREND_THRESHOLD = 0.03        # minimum |risk-adjusted momentum| to take a position
MAX_DRAWDOWN_STOP = 0.12      # portfolio-level halt of new entries at 12% peak-to-trough


def allowed_notional(equity: float, current_gross: float, price: float,
                       max_weight: float = MAX_SINGLE_WEIGHT) -> float:
    """How much new notional may be opened right now (>= 0).

    The smaller of the remaining gross headroom and the single-name cap.
    A non-positive equity or price allows nothing.
    """
    if equity <= 0.0 or price <= 0.0:
        return 0.0
    headroom = equity * MAX_GROSS_EXPOSURE - current_gross
    per_name = equity * max_weight
    return max(0.0, min(headroom, per_name))


def should_exit(direction: int, entry_price: float, last_price: float,
                  stop_pct: float = STOP_LOSS_PCT, profit_pct: float = TAKE_PROFIT_PCT) -> str | None:
    """Return a reason string when an open position should be closed.

    ``direction`` is +1 for a long position and -1 for a short; the move is
    measured in the position's favour, so a short profits when price falls.
    """
    if direction == 0 or entry_price <= 0.0 or last_price <= 0.0:
        return None
    move = (last_price / entry_price - 1.0) * direction
    if move <= -stop_pct:
        return "stop_loss"
    if move >= profit_pct:
        return "take_profit"
    return None


def clamp_weight(weight: float) -> float:
    return max(0.0, min(MAX_SINGLE_WEIGHT, weight))


def portfolio_drawdown(equity: float, peak_equity: float) -> float:
    """Fractional drawdown from the running equity peak (0 when at a high)."""
    if peak_equity <= 0.0 or equity <= 0.0:
        return 0.0
    return max(0.0, 1.0 - equity / peak_equity)


def entries_allowed(equity: float, peak_equity: float) -> bool:
    """False when the portfolio is in a deep drawdown: stop opening positions."""
    return portfolio_drawdown(equity, peak_equity) < MAX_DRAWDOWN_STOP
