# QuadTrend — tokenized-stocks race bot

A long-only trend bot for the make.fun stocks race
(`stocks-race-24h-20261202-0400`): it trades the four tokenized US
stocks/ETFs NVDAX, QQQX, SPYX and TSLAX on 1-minute on-chain bars,
starting from $1,000 of paper USDC.

## Strategy

Per asset, from closes only (no clock, no network, no randomness):

- **Trend filter:** EMA(60) above EMA(120) above EMA(240) with at
  least 10 bps of separation between them, a 240-bar return above
  +0.80%, the whole basket's 240-bar return above +0.40%, and the
  last 60 bars up too. A first slice is bought when all of that
  holds; in a flat market the EMAs coincide and the returns stay
  inside noise, so the bot stays in cash instead of churning.
- **Pyramid:** up to two slices per asset (half of the asset's
  target weight each); a second slice is added on a fresh 240-bar high
  while the trend holds, at least 60 bars after the first.
- **Exits:** a 300 bps trailing stop off the peak close since entry, a
  250 bps hard stop off average cost, or EMA(60) crossing back below
  EMA(120). No partial sales: each exit is one order, so a ride pays
  the round-trip cost once.
- **Risk brakes:** no new entries once equity is 4% below its peak;
  flatten everything at 8% below peak. Position sizing respects the
  harness caps (`max_open_positions`, `max_weight_bps`) and cash on
  hand, so the same code runs whether the harness allows one open
  position or four.
- **Pace sleeve:** the race needs at least 20 trades, so if fewer
  than 8 fills have been seen by bar 600, entries loosen (EMA(60)
  above EMA(120), asset and basket flat-to-up, last 60 bars up); if
  fewer than 20 fills have been seen by bar 1200, a second stage
  drops the basket requirement and trades at half size on a rising
  60-bar window — still never into a 60-bar fall. In a trending
  window neither stage arms.

Orders decided on bar *k* fill at bar *k+1*'s open (10 bps fee,
5 bps slippage per the competition description, plus pool impact),
which the bot never tries to predict — it only ever acts on closes
already seen.

## Files

- `main.py` — the bot (Python 3.13, standard library only).
- `vendor/makefun_bars.py` — the kit's `agent-fun/bars-replay/v1`
  shim, vendored unchanged from the kit's `sdk/`.

## Run

The harness speaks `agent-fun/bars-replay/v1` over stdin/stdout:

```sh
python3 -P -s main.py < bars.ndjson > replies.ndjson
```

Local check (mechanics only) against the bars-replay/v1 kit's dev
dataset:

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . \
  --driver process --worktree --save <dir>
```

## License

MIT — see `LICENSE`.
