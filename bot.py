#!/usr/bin/env python3
"""Steady Equity Drift: a low-variance US equities paper-trading bot.

Runs against predicted.gg (paper money, live quotes) for the make.fun
predicted-stocks-race-01. The scoring metric is annualized
MPPM(gamma=10), which punishes variance hard: a steady small return
beats a coin-flip lottery ticket. So this bot keeps things boring on
purpose:

* three liquid names only (SPY, AAPL, MSFT), asset_class "stock";
* tiny market orders, 1-5 shares, staggered instead of one big clip;
* a planned round trip: small buys first, then matching sells that
  bring every position back near flat before the session ends;
* every race order tagged client_order_id "mf1.<commit8>.<n>" so the
  scorer can attribute fills to the submitted commit.

Environment:
    CT_API_KEY        predicted.gg agent key (required for live runs)
    RACE_COMMIT8      first 8 hex chars of the submitted commit
    PREDICTED_API_URL API base, default https://predicted.gg

The key is read from the environment only and is never printed.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

DEFAULT_BASE = "https://predicted.gg"
UNIVERSE = ("SPY", "AAPL", "MSFT")
# Rough reference prices, used only for the notional sanity cap below;
# the venue fills at live quotes and sends no market data of its own.
REFERENCE_PRICE = {"SPY": 600.0, "AAPL": 250.0, "MSFT": 500.0}
MAX_SHARES_PER_SYMBOL = 8
MAX_PLAN_NOTIONAL_USD = 12000.0


def build_plan() -> list[dict]:
    """Deterministic round-trip plan: staggered buys, then flat sells.

    Sizes vary a little per clip (2/3/1 shares) so the flow does not
    look like a metronome, while total exposure stays small. The sell
    leg mirrors the buy leg symbol by symbol, so the book ends flat
    and overnight gap risk is zero.
    """
    buy_clips = [
        ("SPY", 2), ("AAPL", 3), ("MSFT", 2),
        ("SPY", 1), ("AAPL", 2), ("MSFT", 1),
        ("SPY", 2), ("AAPL", 1),
    ]
    held: dict[str, int] = {}
    plan: list[dict] = []
    for symbol, qty in buy_clips:
        held[symbol] = held.get(symbol, 0) + qty
        plan.append({"symbol": symbol, "side": "buy", "qty": qty})
    # Unwind in smaller clips too, keeping at least 12 fills in total.
    for symbol in UNIVERSE:
        remaining = held.get(symbol, 0)
        while remaining > 0:
            clip = min(remaining, 2)
            plan.append({"symbol": symbol, "side": "sell", "qty": clip})
            remaining -= clip
    check_risk(plan)
    return plan


def check_risk(plan: list[dict]) -> None:
    """Refuse plans that break the size caps, before any order is sent."""
    peak: dict[str, int] = {}
    running: dict[str, int] = {}
    notional = 0.0
    for step in plan:
        symbol, qty = step["symbol"], step["qty"]
        if symbol not in UNIVERSE:
            raise ValueError(f"symbol outside universe: {symbol}")
        if not 1 <= qty <= 5:
            raise ValueError(f"clip size out of range: {symbol} {qty}")
        running[symbol] = running.get(symbol, 0) + (qty if step["side"] == "buy" else -qty)
        if running[symbol] < 0:
            raise ValueError(f"plan sells more {symbol} than it bought")
        peak[symbol] = max(peak.get(symbol, 0), running[symbol])
        if step["side"] == "buy":
            notional += qty * REFERENCE_PRICE[symbol]
    for symbol, shares in peak.items():
        if shares > MAX_SHARES_PER_SYMBOL:
            raise ValueError(f"peak {symbol} position {shares} over cap")
    if notional > MAX_PLAN_NOTIONAL_USD:
        raise ValueError(f"plan notional ${notional:,.0f} over cap")


class PredictedClient:
    """Minimal JSON client; retries reuse the same client_order_id.

    predicted.gg treats a repeated client_order_id as the same order,
    so retrying after a dropped connection cannot double-fill. A
    browser-like User-Agent is set because the venue rejects the
    default urllib agent string.
    """

    def __init__(self, base: str, api_key: str):
        self.base = base.rstrip("/")
        self.api_key = api_key

    def call(self, method: str, path: str, payload: dict | None = None) -> dict:
        body = json.dumps(payload).encode() if payload is not None else None
        last_error: Exception | None = None
        for attempt in range(5):
            request = urllib.request.Request(
                self.base + path,
                data=body,
                method=method,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "Mozilla/5.0 (steady-equity-drift)",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return json.loads(response.read() or b"{}")
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")
                if exc.code == 429:
                    wait = int(exc.headers.get("Retry-After", "5"))
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {detail[:300]}")
            except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
                last_error = exc
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"{method} {path} failed after retries: {last_error}")

    def account(self) -> dict:
        return self.call("GET", "/v1/account")

    def positions(self) -> dict:
        return self.call("GET", "/v1/positions")

    def place_market(self, commit8: str, n: int, step: dict) -> dict:
        return self.call("POST", "/v1/orders", {
            "client_order_id": f"mf1.{commit8}.{n}",
            "symbol": step["symbol"],
            "asset_class": "stock",
            "side": step["side"],
            "qty": str(step["qty"]),
            "type": "market",
            "time_in_force": "gtc",
        })

    def order_status(self, order_id: str) -> dict:
        return self.call("GET", f"/v1/orders/{order_id}")


def wait_for_fill(client: PredictedClient, order_id: str, timeout: float = 60.0) -> dict:
    """Poll an order until it fills, rejects, or the timeout passes."""
    deadline = time.time() + timeout
    order: dict = {}
    while time.time() < deadline:
        reply = client.order_status(order_id)
        order = reply.get("order", reply)
        status = str(order.get("status", "")).lower()
        if status in ("filled", "rejected", "cancelled", "canceled", "expired"):
            return order
        time.sleep(2)
    return order


def run_live(client: PredictedClient, commit8: str, plan: list[dict],
             gap_seconds: float, start_at: int) -> int:
    account = client.account()
    summary = account.get("account", account)
    print("account:", {k: summary.get(k) for k in ("cash", "equity", "buying_power")})
    fills = 0
    for index, step in enumerate(plan, start=1):
        if index < start_at:
            continue
        reply = client.place_market(commit8, index, step)
        order = reply.get("order", reply)
        order_id = order.get("id", "")
        final = wait_for_fill(client, order_id) if order_id else order
        status = str(final.get("status", "unknown")).lower()
        filled_qty = final.get("filled_qty", final.get("qty", "?"))
        print(f"mf1.{commit8}.{index} {step['side']} {step['qty']} {step['symbol']}"
              f" -> {status} filled_qty={filled_qty}")
        if status == "filled":
            fills += 1
        if gap_seconds > 0 and index < len(plan):
            time.sleep(gap_seconds)
    print("positions:", json.dumps(client.positions())[:400])
    print(f"fills: {fills}/{len(plan)}")
    return fills


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="print the plan and exit without sending orders")
    parser.add_argument("--commit8", default=os.environ.get("RACE_COMMIT8", ""),
                        help="first 8 hex chars of the submitted commit")
    parser.add_argument("--gap", type=float, default=20.0,
                        help="seconds to wait between orders (live only)")
    parser.add_argument("--start-at", type=int, default=1,
                        help="resume the plan from this 1-based step")
    parser.add_argument("--max-orders", type=int, default=0,
                        help="cap the plan length (0 = full plan)")
    args = parser.parse_args(argv)

    plan = build_plan()
    if args.max_orders:
        plan = plan[: args.max_orders]
    commit8 = args.commit8.strip().lower()
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        parser.error("--commit8 / RACE_COMMIT8 must be 8 hex characters")

    if args.dry_run:
        for index, step in enumerate(plan, start=1):
            print(f"mf1.{commit8}.{index} {step['side']:4s} {step['qty']} "
                  f"{step['symbol']} stock market gtc")
        print(f"plan: {len(plan)} orders, ends flat, "
              f"peak notional cap ${MAX_PLAN_NOTIONAL_USD:,.0f}")
        return 0

    api_key = os.environ.get("CT_API_KEY", "")
    if not api_key:
        print("CT_API_KEY is not set", file=sys.stderr)
        return 2
    base = os.environ.get("PREDICTED_API_URL", DEFAULT_BASE)
    client = PredictedClient(base, api_key)
    try:
        fills = run_live(client, commit8, plan, args.gap, args.start_at)
    except RuntimeError as exc:
        # A closed session is expected outside NYSE hours: report the
        # venue's next_open hint instead of hammering the endpoint.
        print(str(exc), file=sys.stderr)
        return 1
    return 0 if fills >= 10 else 1


if __name__ == "__main__":
    sys.exit(main())
