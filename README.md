[![make.fun competition](https://make.fun/badge/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7.svg?utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)](https://make.fun/bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)
[![rank](https://make.fun/badge/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/wizzy-bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/rank.svg?utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)](https://make.fun/bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/leaderboard)
[![reward](https://make.fun/badge/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/wizzy-bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7/reward.svg?utm_source=github&utm_medium=readme&utm_campaign=u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)](https://make.fun/bounty/u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7)

# Quiet Sniper — 6-Hour Solana Memecoin Paper-Trading Bot

A deterministic paper-trading bot for the make.fun pump.fun replay
`u-eager-stork-76-8871-2-sprint-6-hour-solana-437fa3e7`. It trades 10 SOL of
paper money on a replay of Solana memecoin data; nothing is traded for real.

## Strategy

Most replayed coins peak near 1.3x their create price and die, and fees take
about 3% of a round trip, so the bot trades rarely and only into confirmed
strength: a young coin already at 1.6x–3.5x its create price, at least 2 SOL
of real reserves, at least 20 trades in the last 100 slots, reserves and
price still rising over the last 10 trades, buy flow at least matching sell
flow, and a creator who has not sold. One attempt per coin, stake at most
0.1 SOL, with a tight 50 bps slippage guard so a late fill is refused.

Exits sell half at +40% and then protect the rest with a breakeven stop; a
hard stop at -15%, a trailing stop after a +40% peak, a sell-flow reversal
exit, a 1500-slot time stop, and a dead-coin exit keep losses small and
recycle the five position slots across many coins.

## Run

```
python3 -P -s main.py
```

Reads hello/batch/done JSON lines on stdin, writes one reply per batch.
