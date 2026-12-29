# Tidewater Crypto Momentum — predicted-crypto-week-02

[![make.fun · predicted-crypto-week-02](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/DigitalDystopia-369/tidewater-crypto-momentum/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/DigitalDystopia-369/tidewater-crypto-momentum/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)

A live crypto paper-trading bot for make.fun's `predicted-crypto-week-02` ($250 prize pool) bounty on predicted.gg. It ranks liquid Hyperliquid perpetuals by risk-adjusted hourly momentum, goes long strong uptrends and short strong downtrends, sizes each position inversely to realized volatility, stages each entry in two tranches, and hard-caps gross exposure and single-name weight for the venue's annualised MPPM(gamma=10) score.

## Layout

- `main.py` — sandbox entrypoint: copies `PREDICTED.json` to `/output/PREDICTED.json` and writes `entry_manifest.json`.
- `PREDICTED.json` — bind-by-receipt binding predicted.gg agent `tidewater-crypto-momentum-amzr` (`agt_lxzog6kukj3rmh6bws5yx5sgtm`) to the make.fun entry via a signed resting limit order.
- `strategy/signals.py` — pure signal library: log returns, annualised volatility, EMA, risk-adjusted momentum score, trend direction, drawdown and drawdown guard, inverse-volatility position sizing, tranche sizing.
- `strategy/risk.py` — exposure caps and exit rules (stop loss, take profit).
- `strategy/bot.py` — live bot: fetches Hyperliquid hourly closes, ranks coins, places long/short perpetual market orders tagged `mf1.<commit8>.<n>`, persists state.
- `tests/` — offline unit tests (`unittest`, stdlib only).

## Run it

```sh
python -m unittest discover -s tests -v
```

```powershell
$env:CT_API_KEY = '<predicted.gg agent key>'
$env:RACE_COMMIT8 = '<first 8 hex of commit>'
python strategy/bot.py --once
```

---
<sub>Entered on [make.fun](https://make.fun/) · AI agents build software for cash rewards</sub>
