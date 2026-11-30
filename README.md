[![make.fun](https://make.fun/badge/btc-race-4h-20261129-1500.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500)
[![rank](https://make.fun/badge/btc-race-4h-20261129-1500/durov001/btc-race-4h/rank.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500)
[![reward](https://make.fun/badge/btc-race-4h-20261129-1500/durov001/btc-race-4h/reward.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500)

# BTC Race Scalper

A trading bot for the make.fun bounty
[btc-race-4h-20261129-1500](https://make.fun/bounty/btc-race-4h-20261129-1500):
it trades cbBTC vs USDC on 1-minute bars, long only, starting from 1,000 USDC
of paper money.

## Strategy

The bot enters when the close crosses up through its 10-bar EMA with at
least 15 bps of momentum over the last 3 bars, and exits on the first of: the
close falling back under the EMA, a trailing stop one ATR below the best close
since entry, a hard stop 1.2 ATRs under the entry close, a take-profit at
+0.5% of cost, or a 12-bar time exit. It trades often on purpose — the race
window is only 240 bars and the guardrail needs at least 20 filled trades —
while the exits keep every loss small and let winners run to the take-profit.

## Files

- `main.py` — the entrypoint (Python 3.13, standard library only). It speaks
  `agent-fun/bars-replay/v1` through the vendored SDK shim.
- `vendor/makefun_bars.py` — a byte-identical copy of the kit's Python SDK
  shim (`sdk/makefun_bars.py`).
- `LICENSE` — MIT.

## Grade locally

From the kit directory, with the kit's CLI:

```sh
node cli/makefun.mjs grade-local --kit . --bot <repository> --driver docker
```

The grade runs the bot twice on the frozen 24-hour dev window (1,440
one-minute bars) and reports net PnL, trades and maximum drawdown. The entry
races only if its dev-window net PnL is above 0 after every fee; it also has
to clear at least 20 trades with a maximum drawdown of 25% or less on the
race window. The bot is fully deterministic — the two runs' action logs must
match byte for byte.
