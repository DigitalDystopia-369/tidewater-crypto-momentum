"""Offline unit tests for the Tidewater Crypto Momentum signal library.

Run: python -m unittest discover -s tests -v   (from the repository root)
"""

from __future__ import annotations

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategy import signals, risk

UP = [100.0 * (1.002 ** i) for i in range(120)]
DOWN = [100.0 * (0.998 ** i) for i in range(120)]
FLAT = [100.0] * 120


class TestSignals(unittest.TestCase):
    def test_log_returns(self):
        r = signals.log_returns([10.0, 11.0, 12.1])
        self.assertEqual(len(r), 2)
        self.assertAlmostEqual(r[0], math.log(1.1), places=9)

    def test_log_returns_skips_non_positive_prices(self):
        r = signals.log_returns([10.0, 0.0, 11.0, 12.1])
        self.assertEqual(len(r), 1)
        self.assertAlmostEqual(r[0], math.log(1.1), places=9)

    def test_volatility_constant_is_zero(self):
        self.assertAlmostEqual(signals.volatility([10.0] * 100, 72), 0.0, places=12)

    def test_volatility_positive_on_noisy_series(self):
        prices = [100, 101, 100, 102, 101, 103, 102, 104, 103, 105] * 10
        v = signals.volatility(prices, 72)
        self.assertIsNotNone(v)
        self.assertGreater(v, 0.0)

    def test_volatility_none_when_too_short(self):
        self.assertIsNone(signals.volatility([100.0, 101.0, 102.0], 72))

    def test_momentum_positive_on_uptrend(self):
        self.assertGreater(signals.momentum_score(UP, 72, 72), 0.0)

    def test_momentum_negative_on_downtrend(self):
        self.assertLess(signals.momentum_score(DOWN, 72, 72), 0.0)

    def test_momentum_zero_when_short(self):
        self.assertEqual(signals.momentum_score([100, 101], 72, 72), 0.0)

    def test_momentum_zero_on_flat_series(self):
        self.assertEqual(signals.momentum_score(FLAT, 72, 72), 0.0)

    def test_trend_direction(self):
        self.assertEqual(signals.trend_direction(0.30), 1)
        self.assertEqual(signals.trend_direction(-0.30), -1)
        self.assertEqual(signals.trend_direction(0.01), 0)

    def test_ema(self):
        self.assertAlmostEqual(signals.ema([5.0] * 10, 5), 5.0)
        self.assertGreater(signals.ema([1, 2, 3, 4, 5, 6, 7, 8], 3), 6.0)
        self.assertIsNone(signals.ema([], 5))

    def test_drawdown(self):
        self.assertAlmostEqual(signals.max_drawdown([100, 120, 90, 130]), 0.25)

    def test_drawdown_guard(self):
        self.assertEqual(signals.drawdown_guard([100, 101, 102], 0.06, 0.25), 1.0)
        self.assertEqual(signals.drawdown_guard([100, 70], 0.06, 0.25), 0.0)
        g = signals.drawdown_guard([100, 92], 0.06, 0.25)
        self.assertGreater(g, 0.0)
        self.assertLess(g, 1.0)

    def test_position_target_sign_agnostic(self):
        a = signals.position_target(0.30, 0.60, 100000.0, 50000.0)
        b = signals.position_target(-0.30, 0.60, 100000.0, 50000.0)
        self.assertAlmostEqual(a, b)
        self.assertGreater(a, 0.0)

    def test_position_target_zero_below_threshold(self):
        self.assertEqual(signals.position_target(0.01, 0.60, 100000.0, 50000.0), 0.0)

    def test_position_target_zero_on_bad_inputs(self):
        self.assertEqual(signals.position_target(0.5, None, 100000.0, 50000.0), 0.0)
        self.assertEqual(signals.position_target(0.5, 0.6, 100000.0, 0.0), 0.0)

    def test_position_target_inverse_vol(self):
        hi = signals.position_target(0.5, 1.00, 100000.0, 100.0, max_weight=1.0, target_vol=0.5)
        lo = signals.position_target(0.5, 0.50, 100000.0, 100.0, max_weight=1.0, target_vol=0.5)
        self.assertLess(hi, lo)

    def test_tranche_notional(self):
        first = signals.tranche_notional(10000.0, 0)
        second = signals.tranche_notional(10000.0, 1)
        self.assertAlmostEqual(first + second, 10000.0)
        self.assertEqual(signals.tranche_notional(10000.0, 2), 0.0)
        self.assertEqual(signals.tranche_notional(0.0, 0), 0.0)


class TestRisk(unittest.TestCase):
    def test_allowed_notional_respects_gross_cap(self):
        a = risk.allowed_notional(100000.0, 0.0, 100.0)
        self.assertAlmostEqual(a, 100000.0 * risk.MAX_SINGLE_WEIGHT)
        b = risk.allowed_notional(100000.0, 58000.0, 100.0)
        self.assertAlmostEqual(b, 2000.0)
        c = risk.allowed_notional(100000.0, 60000.0, 100.0)
        self.assertEqual(c, 0.0)

    def test_allowed_notional_zero_on_bad_inputs(self):
        self.assertEqual(risk.allowed_notional(0.0, 0.0, 100.0), 0.0)
        self.assertEqual(risk.allowed_notional(100000.0, 0.0, 0.0), 0.0)

    def test_should_exit_long(self):
        self.assertEqual(risk.should_exit(1, 100.0, 95.0), "stop_loss")
        self.assertEqual(risk.should_exit(1, 100.0, 112.0), "take_profit")
        self.assertIsNone(risk.should_exit(1, 100.0, 101.0))

    def test_should_exit_short(self):
        self.assertEqual(risk.should_exit(-1, 100.0, 105.0), "stop_loss")
        self.assertEqual(risk.should_exit(-1, 100.0, 89.0), "take_profit")
        self.assertIsNone(risk.should_exit(-1, 100.0, 99.0))

    def test_should_exit_threshold_boundaries(self):
        self.assertEqual(risk.should_exit(1, 100.0, 96.0), "stop_loss")
        self.assertEqual(risk.should_exit(1, 100.0, 110.0), "take_profit")
        self.assertIsNone(risk.should_exit(0, 100.0, 50.0))

    def test_clamp_weight(self):
        self.assertEqual(risk.clamp_weight(0.5), risk.MAX_SINGLE_WEIGHT)
        self.assertEqual(risk.clamp_weight(-0.1), 0.0)

    def test_portfolio_drawdown(self):
        self.assertEqual(risk.portfolio_drawdown(100000.0, 100000.0), 0.0)
        self.assertAlmostEqual(risk.portfolio_drawdown(90000.0, 100000.0), 0.1)
        self.assertEqual(risk.portfolio_drawdown(110000.0, 100000.0), 0.0)

    def test_entries_allowed_drawdown_stop(self):
        self.assertTrue(risk.entries_allowed(95000.0, 100000.0))
        self.assertFalse(risk.entries_allowed(87000.0, 100000.0))


if __name__ == "__main__":
    unittest.main()
