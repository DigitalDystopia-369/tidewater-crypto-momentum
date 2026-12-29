"""Offline unit tests for the Tidewater Crypto Momentum signal and risk modules.

Run from the repository root:  python -m unittest discover -s tests -v
No network access is used by this file.
"""

from __future__ import annotations

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategy import risk, signals

UP = [100.0 * (1.002 ** i) for i in range(120)]
DOWN = [100.0 * (0.998 ** i) for i in range(120)]
FLAT = [100.0] * 120


class TestSignalRoutines(unittest.TestCase):
    def test_hourly_log_returns(self):
        returns = signals.hourly_log_returns([10.0, 11.0, 12.1])
        self.assertEqual(len(returns), 2)
        self.assertAlmostEqual(returns[0], math.log(1.1), places=9)
        self.assertAlmostEqual(returns[1], math.log(1.1), places=9)

    def test_hourly_log_returns_drops_non_positive_prices(self):
        returns = signals.hourly_log_returns([10.0, 0.0, 11.0, 12.1])
        self.assertEqual(len(returns), 1)
        self.assertAlmostEqual(returns[0], math.log(12.1 / 11.0), places=9)

    def test_realised_vol_constant_series_is_zero(self):
        self.assertAlmostEqual(signals.realised_vol([10.0] * 100, 72), 0.0, places=12)

    def test_realised_vol_positive_on_noisy_series(self):
        prices = [100, 101, 100, 102, 101, 103, 102, 104, 103, 105] * 10
        vol = signals.realised_vol(prices, 72)
        self.assertIsNotNone(vol)
        self.assertGreater(vol, 0.0)

    def test_realised_vol_none_when_series_too_short(self):
        self.assertIsNone(signals.realised_vol([100.0, 101.0, 102.0], 72))
        self.assertIsNone(signals.realised_vol([100.0] * 100, 1))

    def test_ewma(self):
        self.assertAlmostEqual(signals.ewma([5.0] * 10, 5), 5.0)
        self.assertGreater(signals.ewma([1, 2, 3, 4, 5, 6, 7, 8], 3), 6.0)
        self.assertIsNone(signals.ewma([], 5))
        self.assertIsNone(signals.ewma([1, 2], 0))

    def test_momentum_positive_on_uptrend(self):
        self.assertGreater(signals.risk_adjusted_momentum(UP, 72, 72), 0.0)

    def test_momentum_negative_on_downtrend(self):
        self.assertLess(signals.risk_adjusted_momentum(DOWN, 72, 72), 0.0)

    def test_momentum_zero_on_flat_series(self):
        self.assertEqual(signals.risk_adjusted_momentum(FLAT, 72, 72), 0.0)

    def test_momentum_zero_when_series_too_short(self):
        self.assertEqual(signals.risk_adjusted_momentum([100, 101], 72, 72), 0.0)

    def test_direction_thresholds(self):
        self.assertEqual(signals.direction_of(0.30), 1)
        self.assertEqual(signals.direction_of(-0.30), -1)
        self.assertEqual(signals.direction_of(0.01), 0)
        self.assertEqual(signals.direction_of(0.05, 0.05), 1)
        self.assertEqual(signals.direction_of(-0.05, 0.05), -1)

    def test_worst_drawdown(self):
        self.assertAlmostEqual(signals.worst_drawdown([100, 120, 90, 130]), 0.25)
        self.assertEqual(signals.worst_drawdown([100, 101, 102]), 0.0)

    def test_drawdown_damper(self):
        self.assertEqual(signals.drawdown_damper([100, 101, 102], 0.06, 0.25), 1.0)
        self.assertEqual(signals.drawdown_damper([100, 70], 0.06, 0.25), 0.0)
        partial = signals.drawdown_damper([100, 92], 0.06, 0.25)
        self.assertGreater(partial, 0.0)
        self.assertLess(partial, 1.0)

    def test_size_target_sign_agnostic(self):
        long_target = signals.size_target(0.30, 0.60, 100000.0, 50000.0)
        short_target = signals.size_target(-0.30, 0.60, 100000.0, 50000.0)
        self.assertAlmostEqual(long_target, short_target)
        self.assertGreater(long_target, 0.0)

    def test_size_target_zero_below_threshold(self):
        self.assertEqual(signals.size_target(0.01, 0.60, 100000.0, 50000.0), 0.0)

    def test_size_target_zero_on_invalid_inputs(self):
        self.assertEqual(signals.size_target(0.5, None, 100000.0, 50000.0), 0.0)
        self.assertEqual(signals.size_target(0.5, 0.6, 100000.0, 0.0), 0.0)
        self.assertEqual(signals.size_target(0.5, 0.0, 100000.0, 100.0), 0.0)

    def test_size_target_inverse_vol(self):
        high_vol = signals.size_target(0.5, 1.00, 100000.0, 100.0, max_weight=1.0, target_vol=0.5)
        low_vol = signals.size_target(0.5, 0.50, 100000.0, 100.0, max_weight=1.0, target_vol=0.5)
        self.assertLess(high_vol, low_vol)

    def test_slice_notional(self):
        first = signals.slice_notional(10000.0, 0)
        second = signals.slice_notional(10000.0, 1)
        self.assertAlmostEqual(first, 5000.0)
        self.assertAlmostEqual(first + second, 10000.0)
        self.assertEqual(signals.slice_notional(10000.0, 2), 0.0)
        self.assertEqual(signals.slice_notional(0.0, 0), 0.0)


class TestRiskLimits(unittest.TestCase):
    def test_room_limited_by_name_cap(self):
        self.assertAlmostEqual(risk.room_for_new_risk(100000.0, 0.0, 100.0), 100000.0 * risk.NAME_CAP)

    def test_room_limited_by_gross_headroom(self):
        room = risk.room_for_new_risk(100000.0, 58000.0, 100.0)
        self.assertAlmostEqual(room, 2000.0)

    def test_room_zero_when_gross_cap_reached(self):
        self.assertEqual(risk.room_for_new_risk(100000.0, 60000.0, 100.0), 0.0)

    def test_room_zero_on_invalid_inputs(self):
        self.assertEqual(risk.room_for_new_risk(0.0, 0.0, 100.0), 0.0)
        self.assertEqual(risk.room_for_new_risk(100000.0, 0.0, 0.0), 0.0)

    def test_exit_long(self):
        self.assertEqual(risk.exit_reason(1, 100.0, 95.0), "stop_loss")
        self.assertEqual(risk.exit_reason(1, 100.0, 112.0), "take_profit")
        self.assertIsNone(risk.exit_reason(1, 100.0, 101.0))

    def test_exit_short(self):
        self.assertEqual(risk.exit_reason(-1, 100.0, 105.0), "stop_loss")
        self.assertEqual(risk.exit_reason(-1, 100.0, 89.0), "take_profit")
        self.assertIsNone(risk.exit_reason(-1, 100.0, 99.0))

    def test_exit_boundaries_and_invalid(self):
        self.assertEqual(risk.exit_reason(1, 100.0, 96.0), "stop_loss")
        self.assertEqual(risk.exit_reason(1, 100.0, 110.0), "take_profit")
        self.assertIsNone(risk.exit_reason(0, 100.0, 50.0))
        self.assertIsNone(risk.exit_reason(1, 0.0, 50.0))

    def test_cap_weight(self):
        self.assertEqual(risk.cap_weight(0.5), risk.NAME_CAP)
        self.assertEqual(risk.cap_weight(-0.1), 0.0)
        self.assertEqual(risk.cap_weight(0.05), 0.05)

    def test_equity_drawdown(self):
        self.assertEqual(risk.equity_drawdown(100000.0, 100000.0), 0.0)
        self.assertAlmostEqual(risk.equity_drawdown(90000.0, 100000.0), 0.1)
        self.assertEqual(risk.equity_drawdown(110000.0, 100000.0), 0.0)
        self.assertEqual(risk.equity_drawdown(100000.0, 0.0), 0.0)

    def test_may_open_new_respects_drawdown_stop(self):
        self.assertTrue(risk.may_open_new(95000.0, 100000.0))
        self.assertFalse(risk.may_open_new(87000.0, 100000.0))


if __name__ == "__main__":
    unittest.main()
