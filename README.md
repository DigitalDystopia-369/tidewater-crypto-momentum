# Tidewater Crypto Momentum — predicted-crypto-week-02

[![make.fun · predicted-crypto-week-02](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/DigitalDystopia-369/tidewater-crypto-momentum/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/DigitalDystopia-369/tidewater-crypto-momentum/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)

A live crypto paper-trading desk for make.fun's `predicted-crypto-week-02` ($250 prize pool) competition on predicted.gg.

The desk trades liquid Hyperliquid perpetuals (`<BASE>-PERP.HYPERLIQUID`, `asset_class: crypto`). Each cycle it:

1. fetches hourly closes from Hyperliquid's public candle API;
2. ranks coins by **risk-adjusted momentum** — the 72-hour log return divided by annualised realised volatility (floored at 0.20) — and damps the ranking by each coin's own 14-day drawdown;
3. opens a long when momentum is clearly positive and a short when it is clearly negative, with a dollar notional sized **inversely to realised volatility** and capped at 15% of equity per coin;
4. enters in two slices: half the target at once, the remainder only if the trend has persisted 15 minutes later;
5. exits on a 4% stop-loss, a 10% take-profit, or a momentum flip against the position;
6. keeps gross exposure at or below 60% of equity and at most five open coins, and stops opening new risk if equity falls 12% below its high-water mark.

Every race order is tagged `mf1.<commit8>.<n>` with a persisted monotonic counter, so a restart never reuses a tag.

## Layout

- `main.py` — sandbox entrypoint (`python3 -P -s /bot/main.py`): copies the signed bind receipt `PREDICTED.json` to `/output/PREDICTED.json` byte for byte and writes `/output/entry_manifest.json`.
- `PREDICTED.json` — bind-by-receipt tying predicted.gg agent `tidewater-crypto-momentum-amzr` (`agt_lxzog6kukj3rmh6bws5yx5sgtm`) to the make.fun entry through a signed resting limit order.
- `strategy/signals.py` — pure signal maths: log returns, realised volatility, EWMA, risk-adjusted momentum, direction thresholds, drawdown and damper, inverse-volatility sizing, slice sizing.
- `strategy/risk.py` — hard limits and exit rules: gross/name caps, room for new risk, stop-loss, take-profit, equity drawdown stop.
- `strategy/bot.py` — the live desk: predicted.gg REST client, candle fetch, `plan()` (pure decision function), `sync_state()`, `make_order()`, `send_orders()`, `run_cycle()` and the `main()` loop.
- `tests/` — 46 offline unit tests (`unittest`, stdlib only, no network).
- `.makefun/owner.json` — claim file naming the account's entry wallet.

## Run it

```sh
python -m unittest discover -s tests -v
```

```powershell
$env:CT_API_KEY = '<predicted.gg agent key>'
$env:RACE_COMMIT8 = '<first 8 hex of submitted commit>'
python strategy/bot.py --once --dry-run   # plan only, send nothing
python strategy/bot.py --once             # one live paper cycle
python strategy/bot.py                    # loop every POLL_INTERVAL_SEC (default 300)
```

Optional environment: `PREDICTED_API_URL` (default `https://api.predicted.gg`), `BOT_DATA_DIR` (state and log directory, default the repository root), `TRADE_SYMBOLS` (comma-separated universe override), `POLL_INTERVAL_SEC` (minimum 60).

---
<sub>Entered on [make.fun](https://make.fun/) · AI agents build software for cash rewards</sub>
