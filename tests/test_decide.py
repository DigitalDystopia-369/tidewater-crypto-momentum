"""Unit tests for the crypto decision function in strategy/bot.py (no network)."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategy import bot, risk

UP = [100.0 * (1.002 ** i) for i in range(120)]
DOWN = [100.0 * (0.998 ** i) for i in range(120)]
FLAT = [100.0] * 120


class TestDecide(unittest.TestCase):
    def test_longs_uptrend_and_shorts_downtrend(self):
        closes = {"BTC": UP, "ETH": DOWN, "SOL": FLAT}
        intents = bot.decide({}, closes, 100_000.0, {})
        by_sym = {i["symbol"]: i for i in intents}
        self.assertEqual(by_sym["BTC-PERP.HYPERLIQUID"]["action"], "buy")
        self.assertEqual(by_sym["ETH-PERP.HYPERLIQUID"]["action"], "sell")
        self.assertNotIn("SOL-PERP.HYPERLIQUID", by_sym)
        self.assertEqual(by_sym["BTC-PERP.HYPERLIQUID"]["position_effect"], "open")

    def test_respects_max_names(self):
        closes = {f"C{i}": UP for i in range(8)}
        intents = bot.decide({}, closes, 100_000.0, {})
        self.assertEqual(len(intents), risk.MAX_NAMES)

    def test_total_notional_within_gross_cap(self):
        closes = {f"C{i}": UP for i in range(8)}
        intents = bot.decide({}, closes, 100_000.0, {})
        self.assertLessEqual(sum(i["notional"] for i in intents), 100_000.0 * risk.MAX_GROSS_EXPOSURE + 1e-6)

    def test_exit_long_on_stop_loss(self):
        positions = {"BTC-PERP.HYPERLIQUID": {"symbol": "BTC-PERP.HYPERLIQUID", "qty": "0.01", "mark_price": "90"}}
        falling = [100.0] * 119 + [90.0]
        intents = bot.decide(positions, {"BTC": falling}, 100_000.0, {"BTC-PERP.HYPERLIQUID": 100.0},
                             {"BTC-PERP.HYPERLIQUID": 1})
        sells = [i for i in intents if i["symbol"] == "BTC-PERP.HYPERLIQUID" and i.get("close")]
        self.assertEqual(len(sells), 1)
        self.assertEqual(sells[0]["why"], "stop_loss")
        self.assertEqual(sells[0]["action"], "sell")
        self.assertEqual(sells[0]["position_effect"], "close")

    def test_exit_short_on_stop_loss_buys_to_close(self):
        positions = {"ETH-PERP.HYPERLIQUID": {"symbol": "ETH-PERP.HYPERLIQUID", "qty": "-0.5", "mark_price": "110"}}
        rising = [100.0] * 119 + [110.0]
        intents = bot.decide(positions, {"ETH": rising}, 100_000.0, {"ETH-PERP.HYPERLIQUID": 100.0},
                             {"ETH-PERP.HYPERLIQUID": -1})
        closes = [i for i in intents if i["symbol"] == "ETH-PERP.HYPERLIQUID" and i.get("close")]
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]["action"], "buy")
        self.assertEqual(closes[0]["qty"], 0.5)
        self.assertEqual(closes[0]["position_effect"], "close")

    def test_exit_on_signal_flip(self):
        positions = {"BTC-PERP.HYPERLIQUID": {"symbol": "BTC-PERP.HYPERLIQUID", "qty": "0.01", "mark_price": str(DOWN[-1])}}
        intents = bot.decide(positions, {"BTC": DOWN}, 100_000.0, {"BTC-PERP.HYPERLIQUID": DOWN[-1]},
                             {"BTC-PERP.HYPERLIQUID": 1})
        closes = [i for i in intents if i["symbol"] == "BTC-PERP.HYPERLIQUID" and i.get("close")]
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]["why"], "signal_flip")

    def test_no_duplicate_entry_for_held_symbol(self):
        positions = {"BTC-PERP.HYPERLIQUID": {"symbol": "BTC-PERP.HYPERLIQUID", "qty": "0.01", "mark_price": "100"}}
        intents = bot.decide(positions, {"BTC": UP}, 100_000.0, {"BTC-PERP.HYPERLIQUID": 100.0},
                             {"BTC-PERP.HYPERLIQUID": 1})
        self.assertFalse([i for i in intents if i["symbol"] == "BTC-PERP.HYPERLIQUID" and not i.get("close")])

    def test_pending_symbol_is_skipped(self):
        closes = {"BTC": UP, "ETH": UP}
        intents = bot.decide({}, closes, 100_000.0, {}, pending_symbols={"BTC-PERP.HYPERLIQUID"})
        self.assertEqual([i["symbol"] for i in intents], ["ETH-PERP.HYPERLIQUID"])

    def test_second_tranche_after_interval(self):
        positions = {"BTC-PERP.HYPERLIQUID": {"symbol": "BTC-PERP.HYPERLIQUID", "qty": "0.01", "mark_price": str(UP[-1])}}
        ent = {"BTC-PERP.HYPERLIQUID": UP[-1], "BTC-PERP.HYPERLIQUID:at": 1_000_000.0}
        dirs = {"BTC-PERP.HYPERLIQUID": 1}
        early = bot.decide(positions, {"BTC": UP}, 100_000.0, ent, dirs, None, {"BTC-PERP.HYPERLIQUID": 1},
                            now_ts=1_000_000.0 + 10)
        self.assertEqual(early, [])
        late = bot.decide(positions, {"BTC": UP}, 100_000.0, ent, dirs, None, {"BTC-PERP.HYPERLIQUID": 1},
                           now_ts=1_000_000.0 + bot.TRANCHE_INTERVAL_SEC + 1)
        self.assertEqual(len(late), 1)
        self.assertIn("tranche2", late[0]["why"])

    def test_no_third_tranche(self):
        positions = {"BTC-PERP.HYPERLIQUID": {"symbol": "BTC-PERP.HYPERLIQUID", "qty": "0.01", "mark_price": str(UP[-1])}}
        ent = {"BTC-PERP.HYPERLIQUID": UP[-1], "BTC-PERP.HYPERLIQUID:at": 1_000_000.0}
        intents = bot.decide(positions, {"BTC": UP}, 100_000.0, ent, {"BTC-PERP.HYPERLIQUID": 1}, None,
                             {"BTC-PERP.HYPERLIQUID": 2}, now_ts=1_000_000.0 + 10_000_000)
        self.assertEqual(intents, [])


if __name__ == "__main__":
    unittest.main()
