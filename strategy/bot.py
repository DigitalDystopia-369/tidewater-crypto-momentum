"""Live paper-trading desk for predicted-crypto-week-02: Tidewater Crypto Momentum.

Runs on the operator's machine against https://api.predicted.gg (override with
PREDICTED_API_URL) with the agent's Bearer key in CT_API_KEY.

Every race order carries ``client_order_id = "mf1.<commit8>.<n>"``: the
sequence number is persisted before each order is sent so a restart never
reuses a tag.  The desk trades crypto perpetuals (``<BASE>-PERP.HYPERLIQUID``,
asset_class ``crypto``): long when hourly momentum is clearly positive, short
when it is clearly negative, sized inversely to realised volatility, entered
in two slices and protected by a stop, a profit target, a momentum-flip exit
and a portfolio drawdown stop.

Command line:
  python strategy/bot.py --once --dry-run   # decide once, send nothing
  python strategy/bot.py --once             # one live cycle
  python strategy/bot.py                    # loop every POLL_INTERVAL_SEC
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

UNIVERSE = [
    "BTC-PERP.HYPERLIQUID", "ETH-PERP.HYPERLIQUID", "SOL-PERP.HYPERLIQUID",
    "XRP-PERP.HYPERLIQUID", "DOGE-PERP.HYPERLIQUID", "AAVE-PERP.HYPERLIQUID",
    "UNI-PERP.HYPERLIQUID", "HYPE-PERP.HYPERLIQUID", "NEAR-PERP.HYPERLIQUID",
    "ZEC-PERP.HYPERLIQUID",
]
SECOND_SLICE_AFTER_SEC = 900   # wait 15 minutes before topping up a winner
LOOKBACK_HOURS = 72
CANDLE_HOURS = 24 * 30
DATA_DIR = os.environ.get("BOT_DATA_DIR") or str(Path(__file__).resolve().parent.parent)
STATE_PATH = Path(DATA_DIR) / "bot_state.json"
LOG_PATH = Path(DATA_DIR) / "bot_log.jsonl"
ASSET_CLASS = "crypto"
TIME_IN_FORCE = "gtc"
HYPERLIQUID_INFO = "https://api.hyperliquid.xyz/info"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str, **extra: Any) -> None:
    record = {"at": utc_now(), "msg": msg, **extra}
    print(json.dumps(record, ensure_ascii=False), flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def blank_state() -> dict[str, Any]:
    return {"seq": 0, "entry_price": {}, "directions": {}, "slices": {}, "last_cycle": None, "peak_equity": 0.0}


def load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return blank_state()
    with open(STATE_PATH, "r", encoding="utf-8") as fh:
        state = json.load(fh)
    for key, default in blank_state().items():
        state.setdefault(key, default)
    if "tranches" in state and "slices" not in state:
        state["slices"] = state.pop("tranches")
    state.setdefault("slices", {})
    return state


def save_state(state: dict[str, Any]) -> None:
    """Atomic write: a crash mid-write leaves the previous state intact."""
    tmp = STATE_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, STATE_PATH)


def update_peak(state: dict[str, Any], equity: float) -> float:
    """Raise the persisted equity high-water mark and return it."""
    peak = max(float(state.get("peak_equity") or 0.0), equity)
    state["peak_equity"] = peak
    return peak


class Venue:
    """Minimal predicted.gg REST client: account, positions, orders, placement."""

    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def call(self, method: str, path: str, payload: dict[str, Any] | None = None,
             retries: int = 4) -> tuple[int, Any]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "tidewater-crypto-momentum/1.0",
            },
        )
        last: tuple[int, Any] = (0, {"error": "no attempt"})
        for attempt in range(retries):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                try:
                    parsed: Any = json.loads(body)
                except ValueError:
                    parsed = {"raw": body[:500]}
                last = (exc.code, parsed)
                # Retry only transient failures.  Order POSTs are idempotent by
                # client_order_id, so retrying POST on 5xx/429 is safe.
                if exc.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    wait = min(float(retry_after), 30.0) if retry_after else min(2.0 * (2 ** attempt), 30.0)
                    time.sleep(wait)
                    continue
                return last
            except Exception as exc:  # network failure: status 0, retry then give up
                last = (0, {"error": str(exc)})
                if attempt < retries - 1:
                    time.sleep(min(2.0 * (2 ** attempt), 30.0))
                    continue
                return last
        return last

    def account(self) -> dict[str, Any]:
        body = self.call("GET", "/v1/account")[1]
        return body if isinstance(body, dict) else {}

    def positions(self) -> list[dict[str, Any]]:
        body = self.call("GET", "/v1/positions")[1]
        return body.get("items", []) if isinstance(body, dict) else []

    def open_orders(self) -> list[dict[str, Any]]:
        body = self.call("GET", "/v1/orders?status=open")[1]
        return body.get("items", []) if isinstance(body, dict) else []

    def place(self, order: dict[str, Any]) -> tuple[int, Any]:
        return self.call("POST", "/v1/orders", order)


def hourly_closes(coins: list[str], hours: int = CANDLE_HOURS) -> dict[str, list[float]]:
    """Hourly closes per coin from Hyperliquid's public candle API (no key)."""
    closes_by_coin: dict[str, list[float]] = {}
    start_ms = int(time.time() * 1000) - hours * 3600 * 1000
    for coin in coins:
        query = {"type": "candleSnapshot", "req": {"coin": coin, "interval": "1h", "startTime": start_ms}}
        try:
            req = urllib.request.Request(
                HYPERLIQUID_INFO, data=json.dumps(query).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "tidewater-crypto-momentum/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                candles = json.loads(resp.read().decode("utf-8", "replace"))
            series = [float(c["c"]) for c in candles if isinstance(c, dict) and c.get("c") is not None]
            series = [p for p in series if math.isfinite(p) and p > 0]
            if series:
                closes_by_coin[coin] = series
        except Exception as exc:
            log("price_fetch_error", coin=coin, error=str(exc)[:200])
    return closes_by_coin


def gross_notional(positions: dict[str, dict[str, Any]]) -> float:
    """Mark-to-market gross notional across all open positions."""
    total = 0.0
    for pos in positions.values():
        qty = float(pos.get("qty") or 0.0)
        mark = float(pos.get("mark_price") or 0.0)
        if abs(qty) > 0 and mark > 0:
            total += abs(qty) * mark
    return total


def plan(positions: dict[str, dict[str, Any]], closes: dict[str, list[float]], equity: float,
         entry_price: dict[str, float], directions: dict[str, int] | None = None,
         pending: set[str] | None = None, slices_sent: dict[str, int] | None = None,
         now_ts: float | None = None, allow_new: bool = True) -> list[dict[str, Any]]:
    """Pure decision function: returns the list of order intents for one cycle.

    positions     predicted.gg positions keyed by symbol (qty signed, + = long)
    closes        hourly closes keyed by Hyperliquid coin name (e.g. "BTC")
    entry_price   entry price per symbol, plus "<symbol>:at" epoch of last slice
    directions    +1 / -1 per symbol
    pending        symbols that already have a live race order
    slices_sent   how many entry slices were already placed per symbol
    allow_new      False while the portfolio drawdown stop is active: exits
                   still run but no slice or new position is opened
    """
    directions = directions or {}
    pending = pending or set()
    slices_sent = slices_sent or {}
    if now_ts is None:
        now_ts = time.time()
    intents: list[dict[str, Any]] = []
    open_gross = gross_notional(positions)

    # 1) exits first: stop-loss, take-profit, or a momentum flip against the position
    for sym, pos in positions.items():
        qty = float(pos.get("qty") or 0.0)
        if abs(qty) <= 0:
            continue
        coin = sym.split("-PERP.")[0]
        series = closes.get(coin) or []
        last = series[-1] if series else float(pos.get("mark_price") or 0.0)
        direction = directions.get(sym) or (1 if qty > 0 else -1)
        entry = entry_price.get(sym) or float(pos.get("avg_cost") or last)
        reason = risk.exit_reason(direction, entry, last)
        if reason is None and series:
            score = signals.risk_adjusted_momentum(series, lookback=LOOKBACK_HOURS, vol_window=LOOKBACK_HOURS)
            # Exit only on an actual reversal (opposite sign past the threshold).
            # A dip into the neutral band (direction 0) is hysteresis, not a flip:
            # exiting there churns the position and pays fees for nothing.
            if signals.direction_of(score, risk.ENTRY_MIN_SCORE) == -direction:
                reason = "signal_flip"
        if reason:
            intents.append({"action": "sell" if qty > 0 else "buy", "symbol": sym, "qty": abs(qty),
                             "why": reason, "close": True, "position_effect": "close"})
            open_gross -= abs(qty) * last
    if not allow_new:
        return intents

    # 2) score every coin once: |momentum| damped by the coin's own recent drawdown
    held = {sym for sym, pos in positions.items() if abs(float(pos.get("qty") or 0.0)) > 0}
    closing = {i["symbol"] for i in intents if i.get("close")}
    scored: dict[str, tuple[float, float, float, int]] = {}
    for coin, series in closes.items():
        sym = f"{coin}-PERP.HYPERLIQUID"
        score = signals.risk_adjusted_momentum(series, LOOKBACK_HOURS, LOOKBACK_HOURS)
        vol = signals.realised_vol(series, LOOKBACK_HOURS) or 0.0
        damper = signals.drawdown_damper(series[-24 * 14:], soft=0.06, hard=0.25)
        scored[sym] = (abs(score) * damper, vol, series[-1], signals.direction_of(score, risk.ENTRY_MIN_SCORE))

    # 3) second slice for a position whose trend has persisted for the interval
    for sym in sorted(held - closing):
        if sym in pending:
            continue
        sent = int(slices_sent.get(sym, 1))
        if sent != 1:
            continue
        opened_at = float(entry_price.get(sym + ":at") or now_ts)
        if now_ts - opened_at < SECOND_SLICE_AFTER_SEC:
            continue
        strength, vol, price, direction = scored.get(sym, (0.0, 0.0, 0.0, 0))
        if direction == 0 or directions.get(sym, direction) != direction:
            continue
        target = signals.size_target(strength, vol, equity, price, max_weight=risk.NAME_CAP)
        room = risk.room_for_new_risk(equity, open_gross, price)
        add = min(signals.slice_notional(target, sent), room)
        if add < risk.MIN_TICKET:
            continue
        intents.append({"action": "buy" if direction > 0 else "sell", "symbol": sym, "notional": round(add, 2),
                         "why": f"slice2 strength={strength:.3f} dir={direction}", "direction": direction,
                         "position_effect": "open"})
        open_gross += add

    # 4) fresh entries, strongest risk-adjusted momentum first
    ranked = sorted(
        ((scored[s][0], s, scored[s][1], scored[s][2], scored[s][3]) for s in scored if s not in held and scored[s][3] != 0),
        key=lambda row: (-row[0], row[1]))
    names_after = len((held | pending) - closing)
    for strength, sym, vol, price, direction in ranked:
        if sym in pending:
            continue
        if names_after >= risk.MAX_OPEN_NAMES:
            break
        target = signals.size_target(strength, vol, equity, price, max_weight=risk.NAME_CAP)
        room = risk.room_for_new_risk(equity, open_gross, price)
        ticket = min(signals.slice_notional(target, 0), room)
        if ticket < risk.MIN_TICKET:
            continue
        intents.append({"action": "buy" if direction > 0 else "sell", "symbol": sym, "notional": round(ticket, 2),
                         "why": f"entry strength={strength:.3f} dir={direction}", "direction": direction,
                         "position_effect": "open"})
        open_gross += ticket
        names_after += 1
    return intents


def sync_state(positions: dict[str, dict[str, Any]], state: dict[str, Any]) -> None:
    """Reconcile persisted entry data with what the venue reports.

    The entry price is the venue's average fill cost, never the last signal
    close, so stop-loss and take-profit are measured from what was paid.
    """
    entry_price = state.setdefault("entry_price", {})
    directions = state.setdefault("directions", {})
    slices_sent = state.setdefault("slices", {})
    for sym, pos in positions.items():
        qty = float(pos.get("qty") or 0.0)
        if abs(qty) <= 0:
            continue
        average_cost = float(pos.get("avg_cost") or 0.0)
        if average_cost > 0.0:
            entry_price[sym] = average_cost
        elif sym not in entry_price:
            entry_price[sym] = float(pos.get("mark_price") or 0.0)
        if sym not in directions:
            directions[sym] = 1 if qty > 0 else -1
        slices_sent.setdefault(sym, 1)
        entry_price.setdefault(sym + ":at", time.time())
    open_now = {sym for sym, pos in positions.items() if abs(float(pos.get("qty") or 0.0)) > 0}
    for sym in list(entry_price):
        base = sym[:-3] if sym.endswith(":at") else sym
        if base not in open_now:
            entry_price.pop(sym, None)
            if base == sym:
                directions.pop(sym, None)
                slices_sent.pop(sym, None)


def pending_symbols(open_orders: list[dict[str, Any]]) -> set[str]:
    """Symbols that already have a live race order (tag ``mf1.<commit8>.<n>``)."""
    return {o["symbol"] for o in open_orders
            if o.get("symbol") and str(o.get("client_order_id", "")).startswith("mf1.")
            and ":" not in str(o.get("client_order_id", ""))}


def make_order(intent: dict[str, Any], commit8: str, seq: int) -> dict[str, Any]:
    """Build the predicted.gg order body for one intent, tagged with the race id."""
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


def send_orders(venue: Venue, state: dict[str, Any], intents: list[dict[str, Any]],
                 closes: dict[str, list[float]], commit8: str, dry_run: bool = False) -> list[dict[str, Any]]:
    """Place every intent as a tagged order; state is saved after each accepted order."""
    entry_price = state.setdefault("entry_price", {})
    directions = state.setdefault("directions", {})
    slices_sent = state.setdefault("slices", {})
    results: list[dict[str, Any]] = []
    for intent in intents:
        seq = int(state.get("seq", 0)) + 1
        order = make_order(intent, commit8, seq)
        if dry_run:
            results.append({"dry_run": True, "order": order, "why": intent.get("why")})
            continue
        state["seq"] = seq
        save_state(state)
        status, resp = venue.place(order)
        accepted = status in (200, 201, 202)
        order_obj = resp.get("order") if isinstance(resp, dict) else None
        outcome = {"http": status, "ok": accepted, "client_order_id": order["client_order_id"],
                   "symbol": intent["symbol"], "side": order["side"], "why": intent.get("why"),
                   "order_id": (order_obj or {}).get("id"), "status": (order_obj or {}).get("status")}
        if not accepted:
            outcome["error"] = json.dumps(resp, ensure_ascii=False)[:500]
            log("order_refused", **outcome)
        else:
            log("order_accepted", **outcome)
            if not intent.get("close"):
                coin = intent["symbol"].split("-PERP.")[0]
                series = closes.get(coin) or []
                entry_price[intent["symbol"]] = series[-1] if series else 0.0
                directions[intent["symbol"]] = int(intent.get("direction") or (1 if order["side"] == "buy" else -1))
                slices_sent[intent["symbol"]] = int(slices_sent.get(intent["symbol"], 0)) + 1
                entry_price[intent["symbol"] + ":at"] = time.time()
                save_state(state)
        results.append(outcome)
    return results


def run_cycle(venue: Venue, state: dict[str, Any], commit8: str, symbols: list[str],
               dry_run: bool = False) -> dict[str, Any]:
    """One full cycle: read venue, plan, send, persist."""
    account = venue.account()
    equity = float(account.get("equity") or 0.0)
    if not math.isfinite(equity) or equity <= 0:
        log("account_error", equity=equity)
        return {"ok": False}
    positions = {p["symbol"]: p for p in venue.positions() if p.get("symbol")}
    closes = hourly_closes([s.split("-PERP.")[0] for s in symbols])
    sync_state(positions, state)
    peak = update_peak(state, equity)
    allow_new = risk.may_open_new(equity, peak)
    if not allow_new:
        log("drawdown_stop", equity=equity, peak_equity=peak, drawdown=round(risk.equity_drawdown(equity, peak), 6))
    intents = plan(positions, closes, equity, state["entry_price"], state["directions"],
                    pending_symbols(venue.open_orders()), state["slices"], now_ts=time.time(), allow_new=allow_new)
    results = send_orders(venue, state, intents, closes, commit8, dry_run=dry_run)
    sync_state(positions, state)
    state["last_cycle"] = utc_now()
    if not dry_run:
        save_state(state)
    log("cycle_done", equity=equity, positions=sorted(positions), intents=len(intents),
        executed=len([r for r in results if r.get("ok")]))
    return {"ok": True, "equity": equity, "intents": intents, "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description="Tidewater Crypto Momentum paper-trading desk")
    parser.add_argument("--once", action="store_true", help="run one cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="plan orders but send nothing")
    args = parser.parse_args()
    api_key = (os.environ.get("CT_API_KEY") or "").strip()
    commit8 = (os.environ.get("RACE_COMMIT8") or "").strip().lower()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if len(commit8) != 8 or any(ch not in "0123456789abcdef" for ch in commit8):
        print("RACE_COMMIT8 must be 8 hex characters", file=sys.stderr)
        return 2
    base_url = (os.environ.get("PREDICTED_API_URL") or "https://api.predicted.gg").strip()
    symbols = [s.strip() for s in (os.environ.get("TRADE_SYMBOLS") or ",".join(UNIVERSE)).split(",") if s.strip()]
    interval = max(60, int(os.environ.get("POLL_INTERVAL_SEC", "300")))
    venue = Venue(base_url, api_key)
    state = load_state()
    while True:
        try:
            run_cycle(venue, state, commit8, symbols, dry_run=args.dry_run)
        except Exception as exc:
            log("cycle_error", error=str(exc)[:300])
        if args.once:
            break
        time.sleep(interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
