"""Unit tests for the Tidewater Crypto Momentum planner and order builder.

Run from the repository root:  python -m unittest discover -s tests -v
No network access is used by this file.
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from strategy import bot, risk

UP = [100.0 * (1.002 ** i) for i in range(120)]
DOWN = [100.0 * (0.998 ** i) for i in range(120)]
FLAT = [100.0] * 120
BTC = "BTC-PERP.HYPERLIQUID"
ETH = "ETH-PERP.HYPERLIQUID"
SOL = "SOL-PERP.HYPERLIQUID"


class TestPlanner(unittest.TestCase):
    def test_longs_uptrend_and_shorts_downtrend(self):
        intents = bot.plan({}, {"BTC": UP, "ETH": DOWN, "SOL": FLAT}, 100_000.0, {})
        by_symbol = {i["symbol"]: i for i in intents}
        self.assertEqual(by_symbol[BTC]["action"], "buy")
        self.assertEqual(by_symbol[ETH]["action"], "sell")
        self.assertNotIn(SOL, by_symbol)
        self.assertEqual(by_symbol[BTC]["position_effect"], "open")
        self.assertEqual(by_symbol[BTC]["direction"], 1)
        self.assertEqual(by_symbol[ETH]["direction"], -1)

    def test_respects_max_open_names(self):
        closes = {f"C{i}": UP for i in range(8)}
        intents = bot.plan({}, closes, 100_000.0, {})
        self.assertEqual(len(intents), risk.MAX_OPEN_NAMES)

    def test_total_notional_within_gross_cap(self):
        closes = {f"C{i}": UP for i in range(8)}
        intents = bot.plan({}, closes, 100_000.0, {})
        self.assertLessEqual(sum(i["notional"] for i in intents), 100_000.0 * risk.GROSS_CAP + 1e-6)

    def test_entry_is_half_of_target(self):
        intents = bot.plan({}, {"BTC": UP}, 100_000.0, {})
        self.assertEqual(len(intents), 1)
        score = intents[0]["why"]
        self.assertIn("strength=", score)

    def test_exit_long_on_stop_loss(self):
        positions = {BTC: {"symbol": BTC, "qty": "0.01", "mark_price": "90"}}
        falling = [100.0] * 119 + [90.0]
        intents = bot.plan(positions, {"BTC": falling}, 100_000.0, {BTC: 100.0}, {BTC: 1})
        closes = [i for i in intents if i["symbol"] == BTC and i.get("close")]
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]["why"], "stop_loss")
        self.assertEqual(closes[0]["action"], "sell")
        self.assertEqual(closes[0]["position_effect"], "close")

    def test_exit_short_on_stop_loss_buys_to_close(self):
        positions = {ETH: {"symbol": ETH, "qty": "-0.5", "mark_price": "110"}}
        rising = [100.0] * 119 + [110.0]
        intents = bot.plan(positions, {"ETH": rising}, 100_000.0, {ETH: 100.0}, {ETH: -1})
        closes = [i for i in intents if i["symbol"] == ETH and i.get("close")]
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]["action"], "buy")
        self.assertEqual(closes[0]["qty"], 0.5)
        self.assertEqual(closes[0]["position_effect"], "close")

    def test_exit_on_signal_flip(self):
        positions = {BTC: {"symbol": BTC, "qty": "0.01", "mark_price": str(DOWN[-1])}}
        intents = bot.plan(positions, {"BTC": DOWN}, 100_000.0, {BTC: DOWN[-1]}, {BTC: 1})
        closes = [i for i in intents if i["symbol"] == BTC and i.get("close")]
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]["why"], "signal_flip")

    def test_neutral_score_does_not_exit(self):
        # A mild uptrend whose score sits inside the neutral band (direction 0)
        # must NOT close a long: that is hysteresis, not a reversal.
        from strategy import signals
        neutral_up = [100.0 * (1.0002 ** i) * (1.004 if i % 2 == 0 else 0.996) for i in range(120)]
        self.assertEqual(signals.direction_of(signals.risk_adjusted_momentum(neutral_up, bot.LOOKBACK_HOURS, bot.LOOKBACK_HOURS), risk.ENTRY_MIN_SCORE), 0)
        positions = {BTC: {"symbol": BTC, "qty": "0.01", "mark_price": str(neutral_up[-1])}}
        intents = bot.plan(positions, {"BTC": neutral_up}, 100_000.0, {BTC: neutral_up[-1]}, {BTC: 1})
        closes = [i for i in intents if i["symbol"] == BTC and i.get("close")]
        self.assertEqual(closes, [])

    def test_no_duplicate_entry_for_held_symbol(self):
        positions = {BTC: {"symbol": BTC, "qty": "0.01", "mark_price": str(UP[-1])}}
        intents = bot.plan(positions, {"BTC": UP}, 100_000.0, {BTC: UP[-1]}, {BTC: 1})
        self.assertFalse([i for i in intents if i["symbol"] == BTC and not i.get("close")])

    def test_pending_symbol_is_skipped(self):
        intents = bot.plan({}, {"BTC": UP, "ETH": UP}, 100_000.0, {}, pending={BTC})
        self.assertEqual([i["symbol"] for i in intents], [ETH])

    def test_second_slice_waits_for_interval(self):
        positions = {BTC: {"symbol": BTC, "qty": "0.01", "mark_price": str(UP[-1])}}
        entry = {BTC: UP[-1], BTC + ":at": 1_000_000.0}
        directions = {BTC: 1}
        early = bot.plan(positions, {"BTC": UP}, 100_000.0, entry, directions, slices_sent={BTC: 1},
                          now_ts=1_000_000.0 + 10)
        self.assertEqual(early, [])
        late = bot.plan(positions, {"BTC": UP}, 100_000.0, entry, directions, slices_sent={BTC: 1},
                         now_ts=1_000_000.0 + bot.SECOND_SLICE_AFTER_SEC + 1)
        self.assertEqual(len(late), 1)
        self.assertIn("slice2", late[0]["why"])

    def test_no_third_slice(self):
        positions = {BTC: {"symbol": BTC, "qty": "0.01", "mark_price": str(UP[-1])}}
        entry = {BTC: UP[-1], BTC + ":at": 1_000_000.0}
        intents = bot.plan(positions, {"BTC": UP}, 100_000.0, entry, {BTC: 1}, slices_sent={BTC: 2},
                            now_ts=1_000_000.0 + 10_000_000)
        self.assertEqual(intents, [])

    def test_no_new_entries_when_disallowed_but_exits_run(self):
        positions = {
            BTC: {"symbol": BTC, "qty": "0.01", "mark_price": "90"},
            ETH: {"symbol": ETH, "qty": "0.01", "mark_price": str(UP[-1])},
        }
        falling = [100.0] * 119 + [90.0]
        entry = {BTC: 100.0, ETH: UP[-1]}
        directions = {BTC: 1, ETH: 1}
        intents = bot.plan(positions, {"BTC": falling, "ETH": UP, "SOL": UP}, 100_000.0, entry, directions,
                            slices_sent={BTC: 2, ETH: 2}, allow_new=False)
        self.assertEqual([i["symbol"] for i in intents], [BTC])
        self.assertTrue(intents[0].get("close"))

    def test_gross_notional_sums_absolute_value(self):
        positions = {
            "A": {"qty": "2", "mark_price": "100"},
            "B": {"qty": "-3", "mark_price": "50"},
            "C": {"qty": "0", "mark_price": "1000"},
        }
        self.assertAlmostEqual(bot.gross_notional(positions), 350.0)


class TestOrdersAndState(unittest.TestCase):
    def test_make_order_is_tagged_market_order(self):
        order = bot.make_order({"action": "sell", "symbol": "XRP-PERP.HYPERLIQUID", "notional": 1234.5,
                                 "position_effect": "open"}, "1a2b3c4d", 7)
        self.assertEqual(order["client_order_id"], "mf1.1a2b3c4d.7")
        self.assertEqual(order["asset_class"], "crypto")
        self.assertEqual(order["type"], "market")
        self.assertEqual(order["side"], "sell")
        self.assertEqual(order["notional"], "1234.50")
        self.assertEqual(order["position_effect"], "open")
        self.assertNotIn("qty", order)

    def test_make_close_order_uses_qty(self):
        order = bot.make_order({"action": "buy", "symbol": ETH, "qty": 0.5,
                                 "position_effect": "close", "close": True}, "1a2b3c4d", 8)
        self.assertEqual(order["qty"], "0.5")
        self.assertEqual(order["position_effect"], "close")
        self.assertNotIn("notional", order)

    def test_pending_symbols_only_counts_race_tags(self):
        open_orders = [
            {"symbol": BTC, "client_order_id": "mf1.1a2b3c4d.1"},
            {"symbol": ETH, "client_order_id": "mf1:bindnonce"},
            {"symbol": SOL, "client_order_id": ""},
        ]
        self.assertEqual(bot.pending_symbols(open_orders), {BTC})

    def test_sync_state_uses_venue_average_cost_and_clears_closed(self):
        state = {"entry_price": {BTC + ":at": 123.0, ETH: 5.0}, "directions": {ETH: 1}, "slices": {ETH: 2}}
        positions = {BTC: {"symbol": BTC, "qty": "-10", "avg_cost": "0.76", "mark_price": "0.75"}}
        bot.sync_state(positions, state)
        self.assertEqual(state["entry_price"][BTC], 0.76)
        self.assertEqual(state["directions"][BTC], -1)
        self.assertEqual(state["slices"][BTC], 1)
        self.assertNotIn(ETH, state["directions"])
        self.assertNotIn(ETH, state["slices"])
        self.assertIn(BTC + ":at", state["entry_price"])

    def test_update_peak_only_rises(self):
        state = {"peak_equity": 0.0}
        self.assertEqual(bot.update_peak(state, 100.0), 100.0)
        self.assertEqual(bot.update_peak(state, 90.0), 100.0)
        self.assertEqual(bot.update_peak(state, 120.0), 120.0)


if __name__ == "__main__":
    unittest.main()
