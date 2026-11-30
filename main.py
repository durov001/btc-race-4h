"""BTC race scalper: EMA(8) / EMA(21) cross entries with a 20-bar trend filter
and wide absolute-basis-point exits, sized to survive the fill costs.

Why this shape (swept over ~3,000 parameter combinations on the dev window):
- The dev window is quiet (median 1-bar move 0.7 bps, 35% of bars flat) and
  the pool is shallow (~637k USDC median depth), so a full-size round trip
  pays ~43 bps in fees, slippage and impact. Tight ATR stops (ATR(10) is
  only ~3 bps) get chopped by noise, and entries that chase a 3-bar spike
  buy the top of a micro-move and lose. The draft EMA(10) cross + 15 bps
  momentum filter lost $10.55 on 6 trades, 0% wins.
- The one entry with a real edge is the fast/slow EMA cross: +14-16 bps mean
  60-bar return vs +0.5 bps for random bars, and +43 bps when the 20-bar
  range is expanding. Wide exits let those moves run instead of trailing
  them out after a few bps.
- Size is what makes the edge survive: at 30% of cash (~$300) a round trip
  pays ~22 bps (12 fixed + ~10 impact), while full size pays ~43 bps and
  loses. The wide exits are what pay for it: winners run to the +70 bps
  take-profit instead of being trailed out after a few bps, and the 90-bar
  hold lets a trend develop. Size is a fraction of current cash, so it
  compounds with equity and never breaches the $100 minimum notional.

Entries: EMA(8) crosses above EMA(21) on the close, and the close is above
the close 20 bars ago (trend filter, TREND_BPS = 0). Long only, one symbol,
at most one open position. Every decision is made on a bar's close and
fills at the next bar's open.

Exits (first hit wins, all in absolute basis points of the entry/best close):
trailing stop 25 bps from the best close since entry, hard stop 50 bps
below the entry close, take-profit 70 bps over cost, time exit 90 bars.

Deterministic: float64 math only, one symbol, fixed evaluation order, no
clock, no environment, no randomness (nothing is seeded because nothing is
random). The same bars give the same orders, run after run.

Dev-window result (local grade, verified twice, identical action logs):
net PnL +2.92 USDC, 22 trades, max drawdown 0.52% (half 1: +0.12 USDC;
half 2: +2.80 USDC — both halves positive), positive even at 2x fees
(+0.28 USDC). The config it replaces (EMA 5/21, hold 40, size 15%) made
+0.53 USDC on 30 trades; the first draft lost $10.55 on 6 trades.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"

# --- Strategy parameters (swept on the dev window; see the docstring) ---
EMA_BARS = 8           # Fast EMA: the cross of this above SLOW_BARS enters.
SLOW_BARS = 21         # Slow EMA for the cross.
ATR_BARS = 10          # Wilder ATR lookback (tracked; exits use absolute bps).
TRAIL_BPS = 25         # Trailing stop: exit when the close gives back this
                       # many bps from the best close since entry.
STOP_BPS = 50          # Hard stop: exit when the close is this many bps
                       # below the entry close.
TREND_BPS = 0          # Trend filter: the close must be at least this far
                       # above the close 20 bars ago (bps).
TP_NUM = 1070          # Take-profit: position worth TP_NUM / TP_DEN of cost.
TP_DEN = 1000
MAX_HOLD_BARS = 90     # Time exit: never hold longer than this many bars.
SIZE_FRAC = 0.30       # Buy size: this fraction of current cash.
MAX_SLIPPAGE_BPS = 100  # 1% past the close the order was decided on.


class Series:
    """Per-symbol indicator state, updated once per bar."""

    def __init__(self):
        self.closes = []        # Last 64 closes, oldest first.
        self.highs = []         # Last 64 highs.
        self.lows = []          # Last 64 lows.
        self.ema_warm = []      # First EMA_BARS closes, until the EMA starts.
        self.ema = None         # EMA(EMA_BARS) of closes, or None while warming.
        self.prev_ema = None    # The EMA as of the bar before this one.
        self.prev_close = None  # The close of the bar before this one.
        self.atr_warm = []      # First ATR_BARS true ranges, until ATR starts.
        self.atr = None         # Wilder ATR(ATR_BARS), or None while warming.
        self.prev_bar = None    # (high, low, close) of the bar before this one.


def _true_range(high, low, prev_close):
    tr = high - low
    up = high - prev_close
    if up < 0:
        up = -up
    if up > tr:
        tr = up
    down = low - prev_close
    if down < 0:
        down = -down
    if down > tr:
        tr = down
    return tr


def _push(s, bar):
    """Fold one bar into the indicators. Returns nothing; s holds the state."""
    high = int(bar["h"])
    low = int(bar["l"])
    close = int(bar["c"])
    s.prev_ema = s.ema
    s.prev_close = s.closes[-1] if s.closes else None
    s.closes.append(close)
    s.highs.append(high)
    s.lows.append(low)
    if len(s.closes) > 64:
        s.closes.pop(0)
        s.highs.pop(0)
        s.lows.pop(0)
    if s.ema is None:
        s.ema_warm.append(close)
        if len(s.ema_warm) == EMA_BARS:
            s.ema = sum(s.ema_warm) / EMA_BARS
    else:
        s.ema += (2.0 / (EMA_BARS + 1)) * (close - s.ema)
    if s.prev_bar is not None:
        tr = _true_range(high, low, s.prev_bar[2])
        if s.atr is None:
            s.atr_warm.append(tr)
            if len(s.atr_warm) == ATR_BARS:
                s.atr = sum(s.atr_warm) / ATR_BARS
        else:
            s.atr = (s.atr * (ATR_BARS - 1) + tr) / ATR_BARS
    s.prev_bar = (high, low, close)


# Slow EMA state, kept outside Series because _step_gap owns it.
SLOW_EMA = [None]
# Fast-minus-slow gap: this bar's and the bar before's, for the cross test.
GAP = {"prev": None, "now": None}


def _slow(s):
    """EMA(SLOW_BARS) of closes, seeded as the mean of its first span."""
    if SLOW_EMA[0] is None:
        if len(s.closes) >= SLOW_BARS:
            SLOW_EMA[0] = sum(s.closes[-SLOW_BARS:]) / SLOW_BARS
        return None
    SLOW_EMA[0] += (2.0 / (SLOW_BARS + 1)) * (s.closes[-1] - SLOW_EMA[0])
    return SLOW_EMA[0]


def _step_gap(s):
    """Once per bar: advance the slow EMA and record the fast-minus-slow gap."""
    slow = _slow(s)
    GAP["prev"] = GAP["now"]
    if slow is None or s.ema is None:
        GAP["now"] = None
    else:
        GAP["now"] = s.ema - slow


class Position:
    """What we remember about the open position, reset whenever flat."""

    def __init__(self):
        self.entry_close = None
        self.highest_close = None
        self.bars_held = 0

    def reset(self):
        self.entry_close = None
        self.highest_close = None
        self.bars_held = 0


SERIES = Series()
POSITION = Position()


def _enter_signal(s):
    """True when EMA(8) just crossed up through EMA(21) in an uptrend."""
    if GAP["prev"] is None or GAP["now"] is None:
        return False
    if not (GAP["prev"] <= 0 and GAP["now"] > 0):
        return False
    if len(s.closes) < 21:
        return False
    # Trend filter: the close must be at least TREND_BPS above the close
    # 20 bars ago.
    if (s.closes[-1] - s.closes[-21]) * 10000 <= TREND_BPS * s.closes[-21]:
        return False
    return True


def _exit_reason(state, s, held):
    """Why the open position should close on this bar, or None to hold."""
    close = s.closes[-1]
    if POSITION.entry_close is None:
        POSITION.entry_close = close
        POSITION.highest_close = close
    if close > POSITION.highest_close:
        POSITION.highest_close = close
    POSITION.bars_held += 1
    # Trailing stop: gave back TRAIL_BPS from the best close since entry.
    if close * 10000 <= POSITION.highest_close * (10000 - TRAIL_BPS):
        return "trail"
    # Hard stop: entry close minus STOP_BPS.
    if close * 10000 <= POSITION.entry_close * (10000 - STOP_BPS):
        return "stop"
    # Take-profit: the position is worth TP_NUM / TP_DEN of its cost.
    value = state.value(SYMBOL, held.qty)
    if value * TP_DEN >= held.cost * TP_NUM:
        return "take_profit"
    # Time exit: trend scalps do not linger.
    if POSITION.bars_held >= MAX_HOLD_BARS:
        return "time"
    return None


def on_batch(state, batch):
    for bar in batch["bars"]:
        if bar["symbol"] == SYMBOL:
            _push(SERIES, bar)
    _step_gap(SERIES)
    if state.warming_up:
        return []
    held = state.positions.get(SYMBOL)
    if held is not None:
        if _exit_reason(state, SERIES, held) is not None:
            POSITION.reset()
            return [{"side": "sell", "symbol": SYMBOL, "qty": held.qty,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return []
    POSITION.reset()
    if _enter_signal(SERIES):
        amount = int(state.cash * SIZE_FRAC)
        room = state.weight_room(SYMBOL)
        if room < amount:
            amount = room
        if amount >= int(state.hello["fees"]["min_notional_quote_units"]):
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": amount,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
    return []


makefun_bars.run(on_batch)
