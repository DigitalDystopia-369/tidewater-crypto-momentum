"""Risk limits for the Tidewater Crypto Momentum desk (predicted-crypto-week-02).

Pure, offline-testable functions plus the desk's hard limits.  The limits sit
well inside predicted.gg's margin rules: at most 60% of equity in gross
notional, at most 15% in one coin and at most five coins at once, so a single
adverse move cannot liquidate a position (a liquidation pins MPPM at -100).
"""

from __future__ import annotations

GROSS_CAP = 0.60          # never more than 60% of equity in gross notional
NAME_CAP = 0.15           # never more than 15% of equity in one coin
MAX_OPEN_NAMES = 5        # never more than five coins at once
MIN_TICKET = 200.0        # skip dust orders: they only add fees and funding noise
HARD_STOP = 0.04          # close a position after a 4% adverse move from entry
PROFIT_TARGET = 0.10      # close a position after a 10% favourable move
ENTRY_MIN_SCORE = 0.03    # minimum |risk-adjusted momentum| for a new position
EQUITY_STOP_DD = 0.12     # stop opening new positions at 12% peak-to-trough drawdown


def room_for_new_risk(equity: float, open_gross: float, price: float,
                        name_cap: float = NAME_CAP) -> float:
    """Dollar notional that may be opened right now (never negative).

    The smaller of the remaining gross headroom and the single-name cap.
    Non-positive equity or price allows nothing.
    """
    if equity <= 0.0 or price <= 0.0:
        return 0.0
    headroom = equity * GROSS_CAP - open_gross
    single = equity * name_cap
    return max(0.0, min(headroom, single))


def exit_reason(direction: int, entry_price: float, last_price: float,
                  stop: float = HARD_STOP, target: float = PROFIT_TARGET) -> str | None:
    """``"stop_loss"`` / ``"take_profit"`` / ``None`` for an open position.

    ``direction`` is +1 for long and -1 for short; the move is measured in
    the position's favour, so a short profits when the price falls.
    """
    if direction == 0 or entry_price <= 0.0 or last_price <= 0.0:
        return None
    move = (last_price / entry_price - 1.0) * direction
    if move <= -stop:
        return "stop_loss"
    if move >= target:
        return "take_profit"
    return None


def cap_weight(weight: float) -> float:
    """Clamp a single-name weight into [0, NAME_CAP]."""
    return max(0.0, min(NAME_CAP, weight))


def equity_drawdown(equity: float, peak: float) -> float:
    """Fractional fall from the running equity high-water mark (0 at a high)."""
    if peak <= 0.0 or equity <= 0.0:
        return 0.0
    return max(0.0, 1.0 - equity / peak)


def may_open_new(equity: float, peak: float) -> bool:
    """False while the portfolio is in a deep drawdown: no new risk is added."""
    return equity_drawdown(equity, peak) < EQUITY_STOP_DD
