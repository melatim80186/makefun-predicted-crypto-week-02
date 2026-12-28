"""Trio Trend Bank — one concentrated trend basket per UTC day, banked daily.

Strategy (chosen by walk-forward backtest, see README):
  * Each UTC day, rank 16 liquid Hyperliquid perps by 12h momentum divided by
    hourly volatility (vol-normalized trend strength).
  * Take the top 3, direction = trend sign (long or short perp), total gross
    3.5x equity split evenly across the three legs.
  * Profit-lock: flatten everything at +3.0% day PnL and stay flat — the day
    is banked before it can give back.
  * Daily stop: flatten at -1.2% day PnL and stay flat — under MPPM(gamma=10)
    one deep red day costs far more than a capped green day earns.
  * Flatten before UTC midnight so each calendar-day split is a clean,
    controlled return. One entry per day, no re-entry, no revenge trades.

Single-tick design: each invocation reads account/positions, advances the
state machine once, places any needed orders (chunked to <=24% of equity,
tagged mf1.<commit8>.<n>), persists state outside the repo, and exits.
Env: CT_API_KEY (required), RACE_COMMIT8, STATE_FILE, DRY_RUN=1.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
HL = "https://api.hyperliquid.xyz/info"
UNIVERSE = ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK",
            "LTC", "BCH", "NEAR", "SUI", "ZEC", "HYPE", "XMR", "TAO"]
GROSS = 3.5
TOPK = 3
LOCK = 0.030
STOP = 0.012
CHUNK_FRAC = 0.24
UA = "trio-trend-bank/1.0"


def http_json(url, payload=None, api_key=None):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json", "User-Agent": UA}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if payload is not None else "GET")
    attempts = 1 if payload is not None else 4  # never blind-retry an order POST
    for i in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503) or i == attempts - 1:
                raise
            time.sleep(3 * (i + 1))
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            if i == attempts - 1:
                raise
            time.sleep(2 * (i + 1))


def hl_candles(coin, hours=30):
    end = int(time.time() * 1000)
    body = {"type": "candleSnapshot",
            "req": {"coin": coin, "interval": "1h",
                    "startTime": end - hours * 3600 * 1000, "endTime": end}}
    rows = http_json(HL, body)
    return [float(r["c"]) for r in rows]


def rank_coins():
    """Return [(score, coin, direction, price)] sorted by trend strength."""
    out = []
    for coin in UNIVERSE:
        time.sleep(0.35)  # pace public candle calls; HL rate-limits bursts
        try:
            closes = hl_candles(coin)
        except Exception as exc:
            print(f"{coin}: candle fetch failed {exc}", file=sys.stderr)
            continue
        if len(closes) < 25:
            continue
        mom = closes[-1] / closes[-13] - 1.0
        rets = [math.log(closes[i] / closes[i - 1]) for i in range(len(closes) - 24, len(closes))]
        sd = math.sqrt(sum(r * r for r in rets) / len(rets))
        if sd <= 0:
            continue
        score = abs(mom) / (sd * math.sqrt(12))
        out.append((score, coin, 1 if mom > 0 else -1, closes[-1]))
    return sorted(out, reverse=True)


class Bot:
    def __init__(self):
        self.key = os.environ["CT_API_KEY"]
        self.commit8 = os.environ.get("RACE_COMMIT8", "00000000")[:8]
        self.dry = os.environ.get("DRY_RUN") == "1"
        self.state_path = Path(os.environ.get(
            "STATE_FILE", str(Path.home() / ".trio-trend-bank-state.json")))
        self.state = self._load_state()
        self.orders_sent = 0

    def _load_state(self):
        try:
            return json.loads(self.state_path.read_text())
        except Exception:
            return {"counter": 0, "date": None, "phase": "idle",
                    "day_start_equity": None, "legs": []}

    def save_state(self):
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2))
        tmp.replace(self.state_path)

    def account(self):
        return http_json(f"{API}/v1/account", api_key=self.key)

    def positions(self):
        doc = http_json(f"{API}/v1/positions", api_key=self.key)
        rows = (doc.get("items") or doc.get("positions") or []) if isinstance(doc, dict) else doc
        out = []
        for row in rows or []:
            qty = float(row.get("qty") or 0)
            if qty != 0:
                out.append({"symbol": row["symbol"], "qty": qty})
        return out

    def place(self, symbol, side, notional=None, qty=None, price=None):
        self.state["counter"] += 1
        order = {"client_order_id": f"mf1.{self.commit8}.{self.state['counter']}",
                 "symbol": symbol, "asset_class": "crypto", "side": side,
                 "type": "market", "time_in_force": "gtc"}
        if notional is not None:
            order["notional"] = f"{notional:.2f}"
        else:
            order["qty"] = f"{abs(qty):.8f}".rstrip("0").rstrip(".")
        if self.dry:
            print(f"DRY {side} {symbol} {order.get('notional') or order.get('qty')}")
            return True
        try:
            http_json(f"{API}/v1/orders", order, api_key=self.key)
            self.orders_sent += 1
            print(f"ORDER {side} {symbol} {order.get('notional') or order.get('qty')} "
                  f"id={order['client_order_id']}")
            return True
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")[:300]
            print(f"order refused {side} {symbol}: HTTP {exc.code} {body}", file=sys.stderr)
            # A short opened by notional may need qty instead; retry once.
            if notional is not None and price:
                return self.place(symbol, side, qty=notional / price)
            return False

    def open_leg(self, coin, direction, price, equity):
        symbol = f"{coin}-PERP.HYPERLIQUID"
        target = GROSS / TOPK * equity
        side = "buy" if direction > 0 else "sell"
        remaining = target
        while remaining > equity * 0.01:
            chunk = min(remaining, CHUNK_FRAC * equity)
            if not self.place(symbol, side, notional=chunk, price=price):
                break
            remaining -= chunk
        return {"coin": coin, "direction": direction, "notional": target - remaining}

    def flatten(self, positions, equity):
        prices = {}
        for pos in positions:
            coin = pos["symbol"].split("-")[0]
            if coin not in prices:
                try:
                    prices[coin] = hl_candles(coin, hours=2)[-1]
                except Exception:
                    prices[coin] = None
            qty = pos["qty"]
            side = "sell" if qty > 0 else "buy"
            remaining = abs(qty)
            price = prices[coin]
            while remaining > 0:
                if price:
                    chunk_qty = min(remaining, CHUNK_FRAC * equity / price)
                else:
                    chunk_qty = remaining
                if not self.place(pos["symbol"], side, qty=chunk_qty):
                    break
                remaining -= chunk_qty
                if chunk_qty <= 0:
                    break

    def tick(self):
        now = datetime.now(timezone.utc)
        deadline = datetime(2027, 1, 4, 21, 54, tzinfo=timezone.utc)
        if now >= deadline:
            positions = self.positions()
            if positions:
                self.flatten(positions, float(self.account()["equity"]))
            print("past deadline; flat, no new entries")
            self.save_state()
            return
        today = now.strftime("%Y-%m-%d")
        equity = float(self.account()["equity"])
        positions = self.positions()
        st = self.state
        if st["date"] != today:
            if positions:
                print("new UTC day with open positions: flattening first")
                self.flatten(positions, equity)
                positions = self.positions()
                equity = float(self.account()["equity"])
            st.update(date=today, phase="idle", day_start_equity=equity, legs=[])
        day_start = st["day_start_equity"] or equity
        day_pnl = equity / day_start - 1.0
        print(f"[{now.isoformat()}] equity={equity:.2f} day_pnl={day_pnl:+.4%} "
              f"phase={st['phase']} positions={len(positions)}")
        if positions:
            if day_pnl >= LOCK or day_pnl <= -STOP or now.hour >= 23:
                reason = "lock" if day_pnl >= LOCK else "stop" if day_pnl <= -STOP else "eod"
                print(f"flatten ({reason}) day_pnl={day_pnl:+.4%}")
                self.flatten(positions, equity)
                st["phase"] = "done"
                st["legs"] = []
            self.save_state()
            return
        if st["phase"] == "in":
            st["phase"] = "done"  # position vanished (closed/liquidated): no re-entry
        if st["phase"] != "idle" or now.hour > 20:
            self.save_state()
            return
        ranked = rank_coins()
        if len(ranked) < TOPK:
            print("not enough price data; staying flat", file=sys.stderr)
            self.save_state()
            return
        picks = ranked[:TOPK]
        print("picks:", [(c, d, round(s, 2)) for s, c, d, _ in picks])
        st["legs"] = [self.open_leg(coin, direction, price, equity)
                      for _, coin, direction, price in picks]
        st["phase"] = "in"
        self.save_state()
        print(f"orders_sent={self.orders_sent}")


if __name__ == "__main__":
    Bot().tick()
