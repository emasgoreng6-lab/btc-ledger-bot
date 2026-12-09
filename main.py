# BTC Ledger bot — trend-following with drawdown control.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line per asset on stdin,
# one JSON decision per line on stdout, in lockstep, until stdin closes.
#   in:  {"asset":"ETH","t":<close ms>,"open":"…","high":"…","low":"…","close":"…","volume":"0"}
#        prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit.
#   out: {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}, N whole 20..100.
#
# Strategy (see STRATEGY.md for the full write-up):
#   * Per asset, track fast/slow EMAs of the close (fixed-point integers, no
#     floats anywhere) plus 16-candle and 4-candle momentum. Enter long only
#     when momentum is > +1% on both horizons, the fast EMA is >= 0.30%
#     above the slow, and the signal confirms on two consecutive lines;
#     scale in once more if it keeps working (cap 40% of equity per asset).
#   * Exit on trend flip, on a close under the fast EMA, or on a 3.5%
#     trailing stop from the peak since entry.
#   * A portfolio drawdown guard sells everything if equity falls 2% under
#     its peak, and blocks new buys until it recovers — the score is
#     final BTC x (1 - worst drawdown), so capping the drawdown is as
#     valuable as chasing gains.
#   * The bot mirrors the replay's own books exactly (cash, quantities,
#     pending orders filling at the next candle's open, 0.3% fee) so its
#     sizing and its guard are computed on the same numbers the grader uses.
#   * Fully deterministic: integer math only, no randomness, no clock, no
#     network, no state beyond the candles it has seen.
#
# Laid out like the kit baselines: the grader runs `python3 -P -s /bot/main.py`
# with this directory mounted at /bot. Standard library only.

import json
import sys

STEP_MS = 15 * 60_000
SCALE = 1 << 20  # fixed-point scale for EMAs (2**20)

# --- tuned parameters (see tests/tune.py for the grid and the split) ---
EMA_FAST_SPAN = 8
EMA_SLOW_SPAN = 32
WARMUP_STEPS = 32          # candles per asset before any trade
ENTRY_MOM16_BPS = 100      # 16-candle return must exceed +1.00%
ENTRY_MOM4_BPS = 100       # 4-candle return must exceed +1.00%
SCALE_IN_GAIN_BPS = 100    # second buy needs +1.00% from first entry
MAX_PCT_PER_ASSET = 40     # at most 40% of holdings in one asset
BUY_PCT = 20               # each buy is 20% of total holdings
SELL_PCT = 100             # exits always close the whole position
TRAIL_BPS = 350            # trailing stop: 3.50% under peak since entry
DD_GUARD_BPS = 200         # portfolio guard: sell all at 2.00% under peak
DD_RECOVER_BPS = 50        # re-arm when equity is back within 0.50% of peak
EMA_GAP_BPS = 30           # entry needs fast EMA above slow by 0.30%
CONFIRM_LINES = 2          # consecutive uptrend lines needed before a buy
COOLDOWN_STEPS = 24        # minimum flat steps after a guard exit
FEE_BPS = 30
PBTC = 10 ** 12
HOLD = {"action": "hold"}

ASSETS = ("ETH", "SOL", "RAY")


def ema_alpha(span):
    """Fixed-point alpha = 2/(span+1), scaled by SCALE."""
    return (2 * SCALE) // (span + 1)


ALPHA_FAST = ema_alpha(EMA_FAST_SPAN)
ALPHA_SLOW = ema_alpha(EMA_SLOW_SPAN)


class AssetView:
    __slots__ = ("closes", "ema_fast", "ema_slow", "qty", "pending",
                 "entry_close", "peak_close", "buys", "last_t", "confirm")

    def __init__(self):
        self.closes = []          # closes, newest last (pBTC ints)
        self.ema_fast = 0         # fixed-point, scaled by SCALE
        self.ema_slow = 0
        self.qty = 0              # units held, in 10^-12 units
        self.pending = None       # ("buy", spend_pbtc, t) | ("sell", qty, t)
        self.entry_close = 0      # close at first entry of current position
        self.peak_close = 0       # highest close since entry
        self.buys = 0             # scale-in buys taken for current position
        self.last_t = 0
        self.confirm = 0          # consecutive uptrend lines seen


class Bot:
    def __init__(self):
        self.btc = 10 ** 12            # pBTC cash
        self.views = {a: AssetView() for a in ASSETS}
        self.latest = {}               # asset -> latest close (pBTC int)
        self.equity_peak = 10 ** 12    # peak total holdings (pBTC int)
        self.cooldown_until = -1       # step index; no buys before this
        self.step = 0                  # steps seen (one step = one pass of lines)
        self._last_step_t = 0

    # -- books, mirroring the replay exactly -------------------------------
    def equity(self):
        e = self.btc
        for a, v in self.views.items():
            if v.qty > 0:
                e += (v.qty * self.latest[a]) // PBTC
        return e

    def _apply_pending(self, asset, candle):
        """A pending order fills at this candle's open iff this is the very
        next step after it was decided; otherwise it was rejected."""
        v = self.views[asset]
        p = v.pending
        v.pending = None
        if p is None:
            return
        side, amount, t = p
        if candle["t"] != t + STEP_MS:
            return  # rejected (no_candle): nothing changed
        op = candle["open"]
        if side == "buy":
            q = ((amount * (10000 - FEE_BPS)) // 10000 * PBTC) // op
            if q == 0:
                return  # rejected (zero_qty)
            self.btc -= amount
            v.qty += q
        else:
            gross = (amount * op) // PBTC
            self.btc += (gross * (10000 - FEE_BPS)) // 10000
            v.qty -= amount

    # -- signals ------------------------------------------------------------
    def _trend_up(self, v):
        if len(v.closes) < WARMUP_STEPS:
            return False
        if v.ema_fast <= v.ema_slow:
            return False
        c = v.closes[-1]
        # close above the fast EMA
        if c * SCALE <= v.ema_fast:
            return False
        mom16 = (c - v.closes[-17]) * 10000 // v.closes[-17] if len(v.closes) >= 17 else 0
        mom4 = (c - v.closes[-5]) * 10000 // v.closes[-5] if len(v.closes) >= 5 else 0
        if mom16 <= ENTRY_MOM16_BPS or mom4 <= ENTRY_MOM4_BPS:
            return False
        gap = (v.ema_fast - v.ema_slow) * 10000 // (c * SCALE)
        return gap > EMA_GAP_BPS

    def _trend_down(self, v):
        if len(v.closes) < WARMUP_STEPS:
            return False
        c = v.closes[-1]
        if v.ema_fast >= v.ema_slow:
            return False
        if c * SCALE >= v.ema_fast:
            return False
        return True

    def decide(self, line):
        try:
            c = json.loads(line)
        except ValueError:
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset = c.get("asset")
        t = c.get("t")
        o = c.get("open")
        k = c.get("close")
        if asset not in self.views or type(t) is not int:
            return HOLD
        if not (isinstance(o, str) and o.isascii() and o.isdigit()
                and isinstance(k, str) and k.isascii() and k.isdigit()):
            return HOLD
        if len(o) > 20 or len(k) > 20:
            return HOLD
        open_i, close_i = int(o), int(k)
        v = self.views[asset]

        # Step counting: a new step starts when t advances past the last one.
        if t > self._last_step_t:
            self._last_step_t = t
            self.step += 1

        # 1) Settle any pending order for this asset at this candle's open.
        self._apply_pending(asset, {"t": t, "open": open_i})
        self.latest[asset] = close_i

        # 2) Update indicators with this close.
        v.closes.append(close_i)
        if len(v.closes) > 64:
            del v.closes[0]
        if v.ema_fast == 0:
            v.ema_fast = close_i * SCALE
            v.ema_slow = close_i * SCALE
        else:
            v.ema_fast += (ALPHA_FAST * (close_i * SCALE - v.ema_fast)) // SCALE
            v.ema_slow += (ALPHA_SLOW * (close_i * SCALE - v.ema_slow)) // SCALE
        if v.qty > 0 and close_i > v.peak_close:
            v.peak_close = close_i

        # 3) Portfolio drawdown guard, marked at this line's closes.
        eq = self.equity()
        if eq > self.equity_peak:
            self.equity_peak = eq
        guard = eq * 10000 < self.equity_peak * (10000 - DD_GUARD_BPS)
        if guard and v.qty > 0:
            v.pending = ("sell", v.qty, t)
            v.buys = 0
            self.cooldown_until = self.step + COOLDOWN_STEPS
            return {"action": "sell", "pct": SELL_PCT}
        if guard:
            return HOLD
        if self.step < self.cooldown_until:
            # Still cooling down after a guard exit: no new buys, but if we
            # somehow still hold (e.g. a sell was rejected), keep holding.
            if v.qty > 0 and self._trend_down(v):
                v.pending = ("sell", v.qty, t)
                v.buys = 0
                return {"action": "sell", "pct": SELL_PCT}
            return HOLD
        # Re-arm: cooldown over once equity is back near its peak.
        if eq * 10000 >= self.equity_peak * (10000 - DD_RECOVER_BPS):
            self.cooldown_until = -1

        # 4) Exits for a held position.
        if v.qty > 0:
            trail_hit = close_i * 10000 < v.peak_close * (10000 - TRAIL_BPS)
            if self._trend_down(v) or trail_hit:
                v.pending = ("sell", v.qty, t)
                v.buys = 0
                return {"action": "sell", "pct": SELL_PCT}
            # Scale in once: trend still up, +1% from entry, under the cap.
            if (v.buys == 1 and self._trend_up(v)
                    and close_i * 10000 >= v.entry_close * (10000 + SCALE_IN_GAIN_BPS)):
                # position value must stay under the per-asset cap
                pos_val = (v.qty * close_i) // PBTC
                if pos_val * 100 < eq * MAX_PCT_PER_ASSET:
                    waiting = sum(p[1] for w in self.views.values()
                                  for p in [w.pending] if p and p[0] == "buy")
                    spend = eq * BUY_PCT // 100
                    if spend <= self.btc - waiting:
                        v.pending = ("buy", spend, t)
                        v.buys = 2
                        return {"action": "buy", "pct": BUY_PCT}
            return HOLD

        # 5) Entries.
        if v.pending is not None:
            return HOLD  # a sell is still waiting to fill; do not re-buy
        if self._trend_up(v):
            v.confirm += 1
        else:
            v.confirm = 0
        if v.confirm >= CONFIRM_LINES:
            waiting = sum(p[1] for w in self.views.values()
                          for p in [w.pending] if p and p[0] == "buy")
            spend = eq * BUY_PCT // 100
            if spend <= self.btc - waiting:
                v.pending = ("buy", spend, t)
                v.buys = 1
                v.entry_close = close_i
                v.peak_close = close_i
                return {"action": "buy", "pct": BUY_PCT}
        return HOLD


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()



if __name__ == "__main__":
    main()
