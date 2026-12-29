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

    def test_entries_disallowed_still_exits(self):
        positions = {
            "BTC-PERP.HYPERLIQUID": {"symbol": "BTC-PERP.HYPERLIQUID", "qty": "0.01", "mark_price": "90"},
            "ETH-PERP.HYPERLIQUID": {"symbol": "ETH-PERP.HYPERLIQUID", "qty": "0.01", "mark_price": "100"},
        }
        falling = [100.0] * 119 + [90.0]
        ent = {"BTC-PERP.HYPERLIQUID": 100.0, "ETH-PERP.HYPERLIQUID": UP[-1]}
        dirs = {"BTC-PERP.HYPERLIQUID": 1, "ETH-PERP.HYPERLIQUID": 1}
        intents = bot.decide(positions, {"BTC": falling, "ETH": UP, "SOL": UP}, 100_000.0, ent, dirs,
                              None, {"BTC-PERP.HYPERLIQUID": 2, "ETH-PERP.HYPERLIQUID": 2}, allow_entries=False)
        self.assertEqual([i["symbol"] for i in intents], ["BTC-PERP.HYPERLIQUID"])
        self.assertTrue(intents[0].get("close"))

    def test_open_gross_sums_absolute_notional(self):
        positions = {
            "A": {"qty": "2", "mark_price": "100"},
            "B": {"qty": "-3", "mark_price": "50"},
            "C": {"qty": "0", "mark_price": "1000"},
        }
        self.assertAlmostEqual(bot.open_gross(positions), 350.0)


class TestOrdersAndState(unittest.TestCase):
    def test_build_order_is_tagged_market_order(self):
        order = bot.build_order({"action": "sell", "symbol": "XRP-PERP.HYPERLIQUID", "notional": 1234.5,
                                  "position_effect": "open"}, "1a2b3c4d", 7)
        self.assertEqual(order["client_order_id"], "mf1.1a2b3c4d.7")
        self.assertEqual(order["asset_class"], "crypto")
        self.assertEqual(order["type"], "market")
        self.assertEqual(order["side"], "sell")
        self.assertEqual(order["notional"], "1234.50")
        self.assertEqual(order["position_effect"], "open")
        self.assertNotIn("qty", order)

    def test_build_close_order_uses_qty(self):
        order = bot.build_order({"action": "buy", "symbol": "ETH-PERP.HYPERLIQUID", "qty": 0.5,
                                  "position_effect": "close", "close": True}, "1a2b3c4d", 8)
        self.assertEqual(order["qty"], "0.5")
        self.assertEqual(order["position_effect"], "close")
        self.assertNotIn("notional", order)

    def test_pending_of_only_counts_race_tags(self):
        open_orders = [
            {"symbol": "BTC-PERP.HYPERLIQUID", "client_order_id": "mf1.1a2b3c4d.1"},
            {"symbol": "ETH-PERP.HYPERLIQUID", "client_order_id": "mf1:bindnonce"},
            {"symbol": "SOL-PERP.HYPERLIQUID", "client_order_id": ""},
        ]
        self.assertEqual(bot.pending_of(open_orders), {"BTC-PERP.HYPERLIQUID"})

    def test_reconcile_uses_venue_average_cost_and_clears_closed(self):
        state = {"entry_price": {"XRP-PERP.HYPERLIQUID:at": 123.0, "OLD-PERP.HYPERLIQUID": 5.0},
                 "directions": {"OLD-PERP.HYPERLIQUID": 1}, "tranches": {"OLD-PERP.HYPERLIQUID": 2}}
        positions = {"XRP-PERP.HYPERLIQUID": {"symbol": "XRP-PERP.HYPERLIQUID", "qty": "-10", "avg_cost": "0.76",
                                               "mark_price": "0.75"}}
        bot.reconcile_positions(positions, state)
        self.assertEqual(state["entry_price"]["XRP-PERP.HYPERLIQUID"], 0.76)
        self.assertEqual(state["directions"]["XRP-PERP.HYPERLIQUID"], -1)
        self.assertEqual(state["tranches"]["XRP-PERP.HYPERLIQUID"], 1)
        self.assertNotIn("OLD-PERP.HYPERLIQUID", state["directions"])

    def test_update_peak_equity_only_rises(self):
        state = {"peak_equity": 0.0}
        self.assertEqual(bot.update_peak_equity(state, 100.0), 100.0)
        self.assertEqual(bot.update_peak_equity(state, 90.0), 100.0)
        self.assertEqual(bot.update_peak_equity(state, 120.0), 120.0)


if __name__ == "__main__":
    unittest.main()
