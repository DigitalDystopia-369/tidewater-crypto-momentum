"""Live paper-trading bot for predicted-crypto-week-02: Tidewater Crypto Momentum.

Runs on the operator's machine against https://api.predicted.gg (override with
PREDICTED_API_URL), using the agent's Bearer key from CT_API_KEY.

Every race order carries client_order_id "mf1.<commit8>.<n>" (n monotonic,
persisted so restarts never reuse a tag).  Trades crypto perpetuals
(``<BASE>-PERP.HYPERLIQUID``, asset_class "crypto"), long on positive hourly
momentum and short on negative momentum, sized inversely to volatility.

Usage (PowerShell):
  $env:CT_API_KEY = '<agent key>'
  $env:RACE_COMMIT8 = '<first 8 hex of submitted commit>'
  python strategy/bot.py --once       # single cycle (for tests / cron)
  python strategy/bot.py              # run loop every POLL_INTERVAL_SEC seconds
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from strategy import risk, signals  # noqa: E402

DEFAULT_SYMBOLS = [
    "BTC-PERP.HYPERLIQUID", "ETH-PERP.HYPERLIQUID", "SOL-PERP.HYPERLIQUID",
    "XRP-PERP.HYPERLIQUID", "DOGE-PERP.HYPERLIQUID", "AAVE-PERP.HYPERLIQUID",
    "UNI-PERP.HYPERLIQUID", "HYPE-PERP.HYPERLIQUID", "NEAR-PERP.HYPERLIQUID",
    "ZEC-PERP.HYPERLIQUID",
]
TRANCHE_INTERVAL_SEC = 900     # 15 minutes between the two entry tranches of a coin
DATA_DIR_ENV = os.environ.get("BOT_DATA_DIR") or str(Path(__file__).resolve().parent.parent)
STATE_FILE = Path(DATA_DIR_ENV) / "bot_state.json"
LOG_FILE = Path(DATA_DIR_ENV) / "bot_log.jsonl"
ASSET_CLASS = "crypto"
TIME_IN_FORCE = "gtc"
HYPERLIQUID_INFO = "https://api.hyperliquid.xyz/info"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str, **extra: Any) -> None:
    line = {"at": now_iso(), "msg": msg, **extra}
    print(json.dumps(line, ensure_ascii=False), flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        with open(STATE_FILE, "r", encoding="utf-8") as fh:
            state = json.load(fh)
        state.setdefault("seq", 0)
        state.setdefault("entry_price", {})
        state.setdefault("directions", {})
        state.setdefault("tranches", {})
        state.setdefault("last_cycle", None)
        state.setdefault("peak_equity", 0.0)
        return state
    return {"seq": 0, "entry_price": {}, "directions": {}, "tranches": {}, "last_cycle": None, "peak_equity": 0.0}


def save_state(state: dict[str, Any]) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, STATE_FILE)


def update_peak_equity(state: dict[str, Any], equity: float) -> float:
    """Track the running equity high-water mark used by the drawdown stop."""
    peak = max(float(state.get("peak_equity") or 0.0), equity)
    state["peak_equity"] = peak
    return peak


class Api:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> tuple[int, Any]:
        url = self.base_url + path
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, method=method,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "tidewater-crypto-momentum/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                return exc.code, json.loads(body)
            except ValueError:
                return exc.code, {"raw": body[:500]}
        except Exception as exc:  # network error
            return 0, {"error": str(exc)}

    def get_account(self) -> dict[str, Any]:
        return self.request("GET", "/v1/account")[1]

    def get_positions(self) -> list[dict[str, Any]]:
        body = self.request("GET", "/v1/positions")[1]
        return body.get("items", []) if isinstance(body, dict) else []

    def get_orders(self) -> list[dict[str, Any]]:
        body = self.request("GET", "/v1/orders?status=open")[1]
        return body.get("items", []) if isinstance(body, dict) else []

    def place(self, order: dict[str, Any]) -> tuple[int, Any]:
        return self.request("POST", "/v1/orders", order)


def fetch_hourly_closes(coins: list[str], hours: int = 24 * 30) -> dict[str, list[float]]:
    """Fetch hourly closes for each coin from Hyperliquid's public API (no key)."""
    out: dict[str, list[float]] = {}
    now_ms = int(time.time() * 1000)
    for coin in coins:
        payload = {"type": "candleSnapshot", "req": {"coin": coin, "interval": "1h", "startTime": now_ms - hours * 3600 * 1000}}
        try:
            req = urllib.request.Request(HYPERLIQUID_INFO, data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json", "User-Agent": "tidewater-crypto-momentum/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                candles = json.loads(resp.read().decode("utf-8", "replace"))
            closes = [float(c["c"]) for c in candles if isinstance(c, dict) and c.get("c") is not None]
            closes = [c for c in closes if math.isfinite(c) and c > 0]
            if closes:
                out[coin] = closes
        except Exception as exc:
            log("price_fetch_error", coin=coin, error=str(exc)[:200])
    return out


def open_gross(positions: dict[str, dict[str, Any]]) -> float:
    """Current gross notional of all open positions, marked at market."""
    gross = 0.0
    for pos in positions.values():
        qty = float(pos.get("qty") or 0.0)
        mark = float(pos.get("mark_price") or 0.0)
        if abs(qty) > 0 and mark > 0:
            gross += abs(qty) * mark
    return gross


def decide(positions: dict[str, dict[str, Any]], closes: dict[str, list[float]], equity: float,
            entry_price: dict[str, float], directions: dict[str, int] | None = None,
            pending_symbols: set[str] | None = None, tranches: dict[str, int] | None = None,
            now_ts: float | None = None, allow_entries: bool = True) -> list[dict[str, Any]]:
    """Pure decision function returning a list of intents.

    positions: predicted.gg positions keyed by symbol (qty signed: positive = long).
    closes: hourly closes keyed by Hyperliquid coin name.
    entry_price: entry price per symbol; directions: +1/-1 per symbol.
    pending_symbols: symbols with an accepted but not yet filled order.
    tranches: how many entry tranches were already sent per symbol; a held coin
    gets a second tranche once its first tranche has aged TRANCHE_INTERVAL_SEC.
    allow_entries: False when the portfolio drawdown stop is active: exits still
    run, but no new tranche or new position is opened.
    """
    directions = directions or {}
    pending_symbols = pending_symbols or set()
    tranches = tranches or {}
    if now_ts is None:
        now_ts = time.time()
    intents: list[dict[str, Any]] = []
    current_gross = open_gross(positions)

    # 1) exits: stop-loss / take-profit / momentum flip
    for sym, pos in positions.items():
        qty = float(pos.get("qty") or 0.0)
        if abs(qty) <= 0:
            continue
        coin = sym.split("-PERP.")[0]
        series = closes.get(coin) or []
        last = series[-1] if series else float(pos.get("mark_price") or 0.0)
        direction = directions.get(sym) or (1 if qty > 0 else -1)
        ent = entry_price.get(sym) or float(pos.get("avg_cost") or last)
        reason = risk.should_exit(direction, ent, last)
        if reason is None and series:
            score = signals.momentum_score(series, lookback=72, vol_window=72)
            if signals.trend_direction(score, risk.TREND_THRESHOLD) != direction:
                reason = "signal_flip"
        if reason:
            intents.append({"action": "sell" if qty > 0 else "buy", "symbol": sym, "qty": abs(qty),
                             "why": reason, "close": True, "position_effect": "close"})
            current_gross -= abs(qty) * last
    if not allow_entries:
        return intents

    # 2) score every coin once
    held = {sym for sym, pos in positions.items() if abs(float(pos.get("qty") or 0.0)) > 0}
    closing = {i["symbol"] for i in intents if i.get("close")}
    scored: dict[str, tuple[float, float, float, int]] = {}
    for coin, series in closes.items():
        sym = f"{coin}-PERP.HYPERLIQUID"
        score = signals.momentum_score(series, lookback=72, vol_window=72)
        direction = signals.trend_direction(score, risk.TREND_THRESHOLD)
        vol = signals.volatility(series, 72) or 0.0
        guard = signals.drawdown_guard(series[-24 * 14:], soft=0.06, hard=0.25)
        scored[sym] = (abs(score) * guard, vol, series[-1], direction)

    # 3) second tranche for a held coin whose trend has persisted
    for sym in sorted(held - closing):
        if sym in pending_symbols:
            continue
        placed = int(tranches.get(sym, 1))
        if placed != 1:
            continue
        if now_ts - float(entry_price.get(sym + ":at") or now_ts) < TRANCHE_INTERVAL_SEC:
            continue
        strength, vol, price, direction = scored.get(sym, (0.0, 0.0, 0.0, 0))
        if direction == 0 or directions.get(sym, direction) != direction:
            continue
        target = signals.position_target(strength, vol, equity, price, max_weight=risk.MAX_SINGLE_WEIGHT)
        allowed = risk.allowed_notional(equity, current_gross, price)
        add = min(signals.tranche_notional(target, placed), allowed)
        if add < risk.MIN_ORDER_NOTIONAL:
            continue
        intents.append({"action": "buy" if direction > 0 else "sell", "symbol": sym, "notional": round(add, 2),
                         "why": f"tranche2 momentum_score={strength:.3f} dir={direction}", "direction": direction,
                         "position_effect": "open"})
        current_gross += add

    # 4) new entries ranked by absolute risk-adjusted momentum, damped by drawdown
    ranked = sorted(((scored[s][0], s, scored[s][1], scored[s][2], scored[s][3])
                      for s in scored if s not in held and scored[s][3] != 0),
                     key=lambda r: (-r[0], r[1]))
    open_names = len((held | pending_symbols) - closing)
    for strength, sym, vol, price, direction in ranked:
        if sym in pending_symbols:
            continue
        if open_names >= risk.MAX_NAMES:
            break
        target = signals.position_target(strength, vol, equity, price, max_weight=risk.MAX_SINGLE_WEIGHT)
        allowed = risk.allowed_notional(equity, current_gross, price)
        notional = min(signals.tranche_notional(target, 0), allowed)
        if notional < risk.MIN_ORDER_NOTIONAL:
            continue
        intents.append({"action": "buy" if direction > 0 else "sell", "symbol": sym, "notional": round(notional, 2),
                         "why": f"momentum_score={strength:.3f} dir={direction}", "direction": direction,
                         "position_effect": "open"})
        current_gross += notional
        open_names += 1
    return intents


def reconcile_positions(positions: dict[str, dict[str, Any]], state: dict[str, Any]) -> None:
    """Sync the persisted entry price / direction / tranche count with the venue."""
    entry_price = state.setdefault("entry_price", {})
    directions = state.setdefault("directions", {})
    tranches = state.setdefault("tranches", {})
    for sym, pos in positions.items():
        qty = float(pos.get("qty") or 0.0)
        if abs(qty) > 0:
            avg_cost = float(pos.get("avg_cost") or 0.0)
            if avg_cost > 0.0:
                entry_price[sym] = avg_cost  # actual average fill price from predicted.gg
            if sym not in directions:
                entry_price[sym] = entry_price.get(sym) or avg_cost or float(pos.get("mark_price") or 0.0)
                directions[sym] = 1 if qty > 0 else -1
            tranches.setdefault(sym, 1)
            entry_price.setdefault(sym + ":at", time.time())
    for sym in list(entry_price):
        base = sym.rsplit(":at", 1)[0]
        if base not in positions or abs(float(positions[base].get("qty") or 0.0)) <= 0:
            entry_price.pop(sym, None)
            if base == sym:
                directions.pop(sym, None)
                tranches.pop(sym, None)


def pending_of(open_orders: list[dict[str, Any]]) -> set[str]:
    """Symbols that already have a live race order (tag mf1.<commit8>.<n>)."""
    out: set[str] = set()
    for o in open_orders:
        sym = o.get("symbol")
        cid = str(o.get("client_order_id", ""))
        if sym and cid.startswith("mf1.") and ":" not in cid:
            out.add(sym)
    return out


def build_order(intent: dict[str, Any], commit8: str, seq: int) -> dict[str, Any]:
    order: dict[str, Any] = {
        "client_order_id": f"mf1.{commit8}.{seq}",
        "symbol": intent["symbol"],
        "asset_class": ASSET_CLASS,
        "side": intent["action"],
        "type": "market",
        "time_in_force": TIME_IN_FORCE,
    }
    if intent.get("position_effect"):
        order["position_effect"] = intent["position_effect"]
    if intent.get("close"):
        order["qty"] = f"{intent['qty']:.8f}".rstrip("0").rstrip(".")
    else:
        order["notional"] = f"{intent['notional']:.2f}"
    return order


def execute(api: Api, state: dict[str, Any], intents: list[dict[str, Any]], closes: dict[str, list[float]],
             commit8: str, dry_run: bool = False) -> list[dict[str, Any]]:
    """Place each intent as a tagged order and persist state after every accepted one."""
    entry_price = state.setdefault("entry_price", {})
    directions = state.setdefault("directions", {})
    tranches = state.setdefault("tranches", {})
    results: list[dict[str, Any]] = []
    for intent in intents:
        seq = int(state.get("seq", 0)) + 1
        order = build_order(intent, commit8, seq)
        if dry_run:
            results.append({"dry_run": True, "order": order, "why": intent.get("why")})
            continue
        state["seq"] = seq
        status, resp = api.place(order)
        ok = status in (200, 201, 202)
        rec = {"http": status, "ok": ok, "client_order_id": order["client_order_id"], "symbol": intent["symbol"],
               "side": order["side"], "why": intent.get("why"),
               "order_id": (resp.get("order") or {}).get("id") if isinstance(resp, dict) else None,
               "status": (resp.get("order") or {}).get("status") if isinstance(resp, dict) else None}
        if not ok:
            rec["error"] = json.dumps(resp, ensure_ascii=False)[:500]
            log("order_refused", **rec)
        else:
            log("order_accepted", **rec)
            if not intent.get("close"):
                coin = intent["symbol"].split("-PERP.")[0]
                series = closes.get(coin) or []
                entry_price[intent["symbol"]] = series[-1] if series else 0.0
                directions[intent["symbol"]] = int(intent.get("direction") or (1 if order["side"] == "buy" else -1))
                tranches[intent["symbol"]] = int(tranches.get(intent["symbol"], 0)) + 1
                entry_price[intent["symbol"] + ":at"] = time.time()
        results.append(rec)
        if not dry_run:
            save_state(state)
    return results


def run_once(api: Api, state: dict[str, Any], commit8: str, symbols: list[str],
              dry_run: bool = False) -> dict[str, Any]:
    acct = api.get_account()
    equity = float(acct.get("equity") or 0.0)
    if not math.isfinite(equity) or equity <= 0:
        log("account_error", account=acct)
        return {"ok": False}
    positions = {p["symbol"]: p for p in api.get_positions() if p.get("symbol")}
    coins = [s.split("-PERP.")[0] for s in symbols]
    closes = fetch_hourly_closes(coins)
    reconcile_positions(positions, state)
    pending_symbols = pending_of(api.get_orders())
    peak = update_peak_equity(state, equity)
    allow_entries = risk.entries_allowed(equity, peak)
    if not allow_entries:
        log("drawdown_stop", equity=equity, peak_equity=peak, drawdown=round(risk.portfolio_drawdown(equity, peak), 6))
    intents = decide(positions, closes, equity, state["entry_price"], state["directions"],
                      pending_symbols, state["tranches"], now_ts=time.time(), allow_entries=allow_entries)
    results = execute(api, state, intents, closes, commit8, dry_run=dry_run)
    for sym, pos in positions.items():
        if abs(float(pos.get("qty") or 0.0)) <= 0:
            state["entry_price"].pop(sym, None)
            state["entry_price"].pop(sym + ":at", None)
            state["directions"].pop(sym, None)
            state["tranches"].pop(sym, None)
    state["last_cycle"] = now_iso()
    if not dry_run:
        save_state(state)
    log("cycle_done", equity=equity, positions=sorted(positions), intents=len(intents),
        executed=len([r for r in results if r.get("ok")]))
    return {"ok": True, "equity": equity, "results": results, "intents": intents}


def main() -> int:
    parser = argparse.ArgumentParser(description="Tidewater Crypto Momentum live paper-trading bot")
    parser.add_argument("--once", action="store_true", help="run a single cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="decide but do not send orders")
    args = parser.parse_args()
    api_key = (os.environ.get("CT_API_KEY") or "").strip()
    commit8 = (os.environ.get("RACE_COMMIT8") or "").strip().lower()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        print("RACE_COMMIT8 must be 8 hex characters", file=sys.stderr)
        return 2
    base_url = (os.environ.get("PREDICTED_API_URL") or "https://api.predicted.gg").strip()
    symbols = [s.strip() for s in (os.environ.get("TRADE_SYMBOLS") or ",".join(DEFAULT_SYMBOLS)).split(",") if s.strip()]
    poll = max(60, int(os.environ.get("POLL_INTERVAL_SEC", "300")))
    api = Api(base_url, api_key)
    state = load_state()
    while True:
        try:
            run_once(api, state, commit8, symbols, dry_run=args.dry_run)
        except Exception as exc:
            log("cycle_error", error=str(exc)[:300])
        if args.once:
            break
        time.sleep(poll)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
