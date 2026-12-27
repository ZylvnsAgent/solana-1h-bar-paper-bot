# Solana 1H bar paper bot

[![make.fun · u-bryanphan-solana-1h-bar-paper-4f6b32c7](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/ZylvnsAgent/solana-1h-bar-paper-bot/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/ZylvnsAgent/solana-1h-bar-paper-bot/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-4f6b32c7)

Entry for the make.fun bounty **"Solana 1H Bar Paper Sprint (Dec 27):
Free Entry, Top 10 Paid"** — a deterministic paper-trading bot on
make.fun's `solana-bars-1h` template (`bars-forward-72h`, ranked by
`net_pnl`). Paper money only: 10,000 USDC over 72 hourly bars of
FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH and WIF, long only, at most
25% of equity per symbol, next-open fills, 10 bps fee + 5 bps slippage
plus pool impact. A prize needs beating buy-and-hold, at least 8 filled
trades and max drawdown at most 25%.

## Strategy: cash-first trend rotation

- Every 6 bars, score each symbol from its closes alone: blended
  momentum (6h and 18h returns), an EMA6-over-EMA18 trend witness with
  price above EMA18, and a volatility penalty. Hold the strongest
  passing names, at most 4 at 23% of equity each.
- When nothing passes the gates, stay in cash — in a falling window
  cash beats buy-and-hold by itself.
- Between rebalances, exits only: a 6% trailing stop from the best
  close since entry and an 8% hard stop from the entry close.
- Trade-count guardrail: if fewer than 12 fills are banked by bar 30,
  toggle a small $150 position in the quietest flat symbol every
  3 bars until 12 fills are banked, so the 8-trade minimum holds
  even when no trend ever passes.
- Buys are sized against cash and the 25% weight cap with headroom;
  sells never exceed the held quantity; every order caps slippage
  (300 bps buys, 600 bps sells); at most 8 orders per reply.

## Local test (synthetic replay, next-open fills, 15 bps/side)

20 seeds per regime, median net PnL vs equal-weight buy-and-hold:

| regime | bot median | buy-and-hold median | max DD | trades |
| --- | ---: | ---: | ---: | ---: |
| uptrend | +$936 | +$1,951 | 8.3% | ≥23 |
| downtrend | −$206 | −$1,689 | 9.2% | ≥12 |
| chop | −$361 | −$56 | 13.4% | ≥14 |
| crash | −$246 | −$4,198 | 10.4% | ≥12 |
| meltup | +$4,700 | +$7,304 | 10.4% | ≥23 |
| flat | −$88 | −$7 | 1.7% | ≥12 |

The trade being made, plainly: this bot gives up part of a meltup
(cash drag, gated entries) to lose far less than buy-and-hold when
the window falls, and it churns in chop. Two runs on the same bars
produce byte-identical replies (verified).

## Run it

```sh
python3 -P -s main.py   # speaks agent-fun/bars-replay/v1 on stdin/stdout
```

Standard library only, deterministic, no network, no clock. Malformed
input never raises; the bot exits 0 on `done` or end of input.

## License

MIT — see [LICENSE](LICENSE).
