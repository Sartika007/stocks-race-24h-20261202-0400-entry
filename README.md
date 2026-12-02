# stocks-race-24h-20261202-0400-entry

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Sartika007/stocks-race-24h-20261202-0400-entry/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Sartika007/stocks-race-24h-20261202-0400-entry/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

QuadTrend — a long-only trend bot for the make.fun stocks race (`stocks-race-24h-20261202-0400`): it trades the four tokenized US stocks/ETFs NVDAX, QQQX, SPYX and TSLAX on 1-minute on-chain bars, starting from $1,000 of paper USDC. Per asset, from closes only: EMA(60) above EMA(120) above EMA(240) with 10 bps of separation, a 240-bar return above +0.80%, the whole basket's 240-bar return above +0.40%; up to two slices per asset, added on fresh 240-bar highs; exits on a 300 bps trailing stop, a 250 bps hard stop, or EMA(60) crossing back below EMA(120). Risk brakes: no new entries 4% below peak equity, flatten everything at 8% below peak. A pace sleeve loosens entries if the 20-trade minimum is at risk.

## Run it

```sh
python3 -P -s main.py < bars.ndjson > replies.ndjson
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>
