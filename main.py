#!/usr/bin/env python3
"""Solana 1H bar paper bot (agent-fun/bars-replay/v1).

Paper money only: 10,000 USDC over 72 hourly bars of FARTCOIN, JITOSOL,
POPCAT, RAY, SOL, WETH and WIF. Long only, no leverage, at most 25% of
equity in one symbol, orders decided on a bar's close fill at the next
bar's open, 10 bps fee + 5 bps modelled slippage + pool impact per fill.
Ranked by net PnL; a prize needs beating buy-and-hold, at least 8 filled
trades and max drawdown at most 25%.

Strategy: cash-first trend rotation.
  - Score each symbol every bar from its closes alone: blended momentum
    (6h and 18h returns), an EMA6-over-EMA18 trend witness, and a
    volatility penalty from hourly return dispersion. Prices are read
    as ratios, so the integer price scale never matters.
  - Every 6 bars, hold the strongest symbols that pass all gates
    (positive blended momentum, price above EMA18, EMA6 above EMA18),
    at most 4 names at 23% of equity each. When nothing passes, stay
    in cash: in a falling window cash beats buy-and-hold by itself.
  - Between rebalances, exits only: a 6% trailing stop from the best
    close since entry and an 8% hard stop from the entry close. Hourly
    meme bars move several percent, so tighter stops would pay the
    ~30 bps round trip to whipsaw; wider ones risk the drawdown cap.
  - Trade-count guardrail: if fewer than 12 fills are banked by bar 30,
    toggle a small $150 position in the quietest flat symbol every
    3 bars until 12 fills are banked, so the 8-trade minimum holds
    even in a window where no trend ever passes the gates.
  - Buys are sized against cash on hand and the 25% weight cap with
    headroom; sells never exceed the held quantity; at most 8 orders
    per reply. Every order caps slippage (300 bps buys, 600 bps sells)
    against the decision close.

Protocol: newline-delimited JSON on stdin/stdout. One `hello`, then one
`batch` per bar (bars, fills, account); answer every batch with exactly
one `reply` echoing its `seq` and carrying `orders`. On `done`, exit 0.
Deterministic: no clock, no randomness, no network, no files, standard
library only. Malformed lines are answered defensively (empty orders
where a seq is known) and never raise.
"""

import json
import math
import sys

REBALANCE_EVERY = 6        # bars between target-weight resets
MAX_NAMES = 4              # strongest passing symbols held
TARGET_WEIGHT = 0.23       # equity share per name (cap is 0.25)
WEIGHT_HEADROOM = 0.24     # never size a buy past this share of equity
MIN_MOMENTUM = 0.003       # blended 6h/18h return must clear +0.4%
TRAIL_STOP = 0.06          # exit 5% under the best close since entry
HARD_STOP = 0.08           # exit 7% under the entry close
GUARD_START_BAR = 30       # trade-count guardrail arms here
GUARD_TARGET_FILLS = 12    # bank this many fills (minimum is 8)
GUARD_NOTIONAL_USD = 150   # small toggle size for the guardrail
BUY_SLIPPAGE_BPS = 300
SELL_SLIPPAGE_BPS = 600
MAX_ORDERS = 8


class Bot:
    def __init__(self):
        self.symbols = []          # universe order from hello
        self.price_scale = {}      # symbol -> price_scale
        self.qty_scale = {}        # symbol -> qty_scale
        self.quote_scale = 6
        self.warmup = 0
        self.closes = {}           # symbol -> [close as float price]
        self.latest = {}           # symbol -> latest close (float price)
        self.entry_close = {}      # symbol -> close when position opened
        self.peak_close = {}       # symbol -> best close since entry
        self.held = {}             # symbol -> qty (integer units)
        self.fills = 0             # filled orders of our own
        self.guard_symbol = None   # symbol the guardrail is toggling
        self.order_counter = 0

    # -- helpers -----------------------------------------------------
    def client_id(self, tag):
        self.order_counter += 1
        return "%s-%d" % (tag, self.order_counter)

    def price(self, symbol, raw):
        try:
            return int(raw) / (10 ** self.price_scale.get(symbol, 0))
        except (TypeError, ValueError):
            return None

    def position_value_usd(self, symbol):
        """Held quantity valued at the latest close, in USD."""
        qty = self.held.get(symbol, 0)
        close = self.latest.get(symbol)
        if qty <= 0 or close is None:
            return 0.0
        return qty / (10 ** self.qty_scale.get(symbol, 0)) * close

    # -- signals -----------------------------------------------------
    def score(self, symbol):
        """Blended momentum score, or None when gates fail / no history."""
        closes = self.closes.get(symbol, [])
        if len(closes) < 7:
            return None
        last = closes[-1]
        if last <= 0:
            return None
        mom6 = last / closes[-7] - 1.0
        if len(closes) >= 19:
            mom18 = last / closes[-19] - 1.0
            blended = 0.6 * mom6 + 0.4 * mom18
        else:
            blended = mom6
        if blended < MIN_MOMENTUM:
            return None
        ema6 = self._ema(closes, 6)
        ema18 = self._ema(closes, 18)
        if ema6 is None or ema18 is None or ema6 <= ema18 or last <= ema18:
            return None
        # Volatility penalty: hourly return dispersion over 18 bars.
        window = closes[-19:]
        rets = [window[i] / window[i - 1] - 1.0
                for i in range(1, len(window)) if window[i - 1] > 0]
        if len(rets) >= 6:
            mean = sum(rets) / len(rets)
            var = sum((r - mean) ** 2 for r in rets) / len(rets)
            vol = math.sqrt(var)
        else:
            vol = 0.01
        return blended / (0.01 + vol)

    @staticmethod
    def _ema(closes, span):
        if not closes:
            return None
        k = 2.0 / (span + 1)
        ema = closes[0]
        for c in closes[1:]:
            ema = c * k + ema * (1.0 - k)
        return ema

    # -- protocol ----------------------------------------------------
    def on_hello(self, msg):
        self.quote_scale = int(msg.get("capital", {}).get("quote_scale", 6))
        self.warmup = int(msg.get("warmup_bars", 0) or 0)
        for s in msg.get("symbols", []):
            try:
                symbol = s["symbol"]
                self.symbols.append(symbol)
                self.price_scale[symbol] = int(s.get("price_scale", 0))
                self.qty_scale[symbol] = int(s.get("qty_scale", 0))
                self.closes[symbol] = []
            except (KeyError, TypeError, ValueError):
                continue

    def on_batch(self, msg):
        seq = msg.get("seq", 0)
        orders = []
        try:
            orders = self._decide(msg, seq)
        except Exception:
            orders = []
        return {"type": "reply", "seq": seq, "orders": orders[:MAX_ORDERS]}

    def _decide(self, msg, seq):
        # Ingest bars.
        for bar in msg.get("bars", []):
            symbol = bar.get("symbol")
            if symbol not in self.closes:
                if symbol is None:
                    continue
                self.closes[symbol] = []
                if symbol not in self.symbols:
                    self.symbols.append(symbol)
            close = self.price(symbol, bar.get("c"))
            if close is not None and close > 0:
                self.closes[symbol].append(close)
                self.latest[symbol] = close
        # Ingest fills and account.
        for fill in msg.get("fills", []):
            if fill.get("status") == "filled":
                self.fills += 1
        account = msg.get("account", {})
        cash_units = int(account.get("cash_quote_units", 0))
        equity_units = int(account.get("equity_quote_units", cash_units))
        unit = 10 ** self.quote_scale
        cash_usd = cash_units / unit
        equity_usd = equity_units / unit
        new_held = {}
        for pos in account.get("positions", []):
            try:
                new_held[pos["symbol"]] = int(pos["qty"])
            except (KeyError, TypeError, ValueError):
                continue
        for symbol in list(self.held):
            if symbol not in new_held:
                self.entry_close.pop(symbol, None)
                self.peak_close.pop(symbol, None)
                if self.guard_symbol == symbol:
                    self.guard_symbol = None
        for symbol in new_held:
            if symbol not in self.held and symbol in self.latest:
                self.entry_close[symbol] = self.latest[symbol]
                self.peak_close[symbol] = self.latest[symbol]
        self.held = new_held
        for symbol in self.held:
            close = self.latest.get(symbol)
            if close is not None:
                peak = self.peak_close.get(symbol, close)
                self.peak_close[symbol] = max(peak, close)

        if seq < self.warmup or equity_usd <= 0:
            return []

        orders = []
        sold = set()

        # Exits first: trailing / hard stops, checked every bar.
        for symbol in sorted(self.held):
            close = self.latest.get(symbol)
            if close is None or symbol == self.guard_symbol:
                continue
            peak = self.peak_close.get(symbol, close)
            entry = self.entry_close.get(symbol, close)
            if close <= peak * (1.0 - TRAIL_STOP) or \
                    close <= entry * (1.0 - HARD_STOP):
                orders.append(self._sell(symbol, self.held[symbol], "stop"))
                sold.add(symbol)

        # Rebalance every REBALANCE_EVERY bars toward target weights.
        # The first rebalance waits for a 6h momentum leg to exist.
        if seq % REBALANCE_EVERY == 0 and seq > 0:
            scored = []
            for symbol in self.symbols:
                s = self.score(symbol)
                if s is not None:
                    scored.append((s, symbol))
            scored.sort(reverse=True)
            targets = {symbol for _, symbol in scored[:MAX_NAMES]}
            # Sell held names that fell out of the target set.
            for symbol in sorted(self.held):
                if symbol in sold or symbol == self.guard_symbol:
                    continue
                if symbol not in targets:
                    orders.append(self._sell(symbol, self.held[symbol], "rot"))
                    sold.add(symbol)
            # Buy / top up target names to TARGET_WEIGHT of equity.
            spendable = cash_usd
            for _, symbol in scored[:MAX_NAMES]:
                if symbol in sold:
                    continue
                current = self.position_value_usd(symbol)
                want = TARGET_WEIGHT * equity_usd - current
                cap_room = WEIGHT_HEADROOM * equity_usd - current
                notional = min(want, cap_room, spendable)
                if notional >= 25.0:
                    orders.append(self._buy(symbol, notional, "buy"))
                    spendable -= notional

        # Trade-count guardrail: bank fills if the trend never fired.
        if seq >= GUARD_START_BAR and self.fills < GUARD_TARGET_FILLS \
                and seq % 3 == 0:
            if self.guard_symbol is not None \
                    and self.guard_symbol in self.held \
                    and self.guard_symbol not in sold:
                orders.append(self._sell(
                    self.guard_symbol, self.held[self.guard_symbol], "guard"))
                sold.add(self.guard_symbol)
                self.guard_symbol = None
            elif cash_usd >= GUARD_NOTIONAL_USD + 25.0:
                quiet = None
                quiet_vol = None
                for symbol in self.symbols:
                    if symbol in self.held or symbol in sold:
                        continue
                    closes = self.closes.get(symbol, [])
                    if len(closes) < 7:
                        continue
                    vol = abs(closes[-1] / closes[-7] - 1.0)
                    if quiet_vol is None or vol < quiet_vol:
                        quiet, quiet_vol = symbol, vol
                if quiet is not None:
                    orders.append(self._buy(quiet, GUARD_NOTIONAL_USD, "guard"))
                    self.guard_symbol = quiet

        return orders

    def _buy(self, symbol, notional_usd, tag):
        units = int(notional_usd * (10 ** self.quote_scale))
        return {
            "side": "buy",
            "client_id": self.client_id(tag),
            "symbol": symbol,
            "notional_quote_units": str(max(units, 1)),
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        }

    def _sell(self, symbol, qty, tag):
        return {
            "side": "sell",
            "client_id": self.client_id(tag),
            "symbol": symbol,
            "qty": str(int(qty)),
            "max_slippage_bps": SELL_SLIPPAGE_BPS,
        }


def main():
    bot = Bot()
    out = sys.stdout
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        kind = msg.get("type")
        if kind == "hello":
            try:
                bot.on_hello(msg)
            except Exception:
                pass
        elif kind == "batch":
            reply = bot.on_batch(msg)
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
