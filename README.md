# BTC Ledger Bot

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/emasgoreng6-lab/btc-ledger-bot/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/emasgoreng6-lab/btc-ledger-bot/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A paper-trading bot for the make.fun bounty
**[BTC Ledger: Trade 3 Assets, Keep the Most BTC](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)** —
$50 USDC, 3 places ($30 / $14 / $6), free entry, ends 11 Dec 2026 19:00 WIB.

Trade ETH, SOL and RAY quoted in BTC over 288 fifteen-minute candles,
starting from 1.000000 BTC. Score = final BTC × (1 − worst drawdown).

## Strategy (one paragraph)

Strict trend-following with hard drawdown control. The bot only buys when
an asset's momentum is over +1% on both a 4-candle and a 16-candle horizon,
its fast EMA sits at least 0.30% above its slow EMA, and the signal
confirms on two consecutive candles. Buys are 20% of total holdings (the
minimum), one scale-in per asset up to 40%, exits on trend flip or a 3.5%
trailing stop, and a portfolio guard sells everything if equity falls 2%
under its peak. All integer math, no randomness, no lookahead, no network.
See [STRATEGY.md](STRATEGY.md) for the full write-up and the backtest.

## Results on the practice window (1–4 Dec 2026)

| bot | score | final BTC | worst drawdown | trades |
|---|---|---|---|---|
| hold | 1.000000 | 1.000000 | 0.00% | 0 |
| momentum baseline | 0.620892 | 0.787967 | 21.20% | 440 |
| **this bot** | **1.032381** | **1.052383** | **1.90%** | **8** |

## Run it

```sh
python3 -P -s main.py < candles.ndjson
```

One JSON candle line per asset on stdin, one JSON decision per line on
stdout, in lockstep, until stdin closes. Python 3.13, standard library
only, no dependencies.

## Test it locally

The test harness lives in `tests/` (not part of the submission): a local
simulator replicating the kit's replay engine, validated against both kit
baselines, plus the parameter grid used for tuning.

## License

MIT — see [LICENSE](LICENSE).
