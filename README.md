# Steady Equity Drift

[![make.fun](https://img.shields.io/badge/make.fun-predicted--stocks--race--01-blue)](https://make.fun/c/predicted-stocks-race-01?ref=v0wjehd6)

Built for make.fun — join with referral v0wjehd6: https://make.fun/?ref=v0wjehd6

A low-variance US equities paper-trading bot for the make.fun
**predicted-stocks-race-01** on [predicted.gg](https://predicted.gg).
Paper money only; no real funds move. Nothing here is financial advice
and no profit is promised — the point is a calm, measurable track
record, not a lottery ticket.

## Why boring wins here

Entries are ranked by annualized MPPM with gamma = 10 over NYSE
trading-day splits. That measure subtracts a steep variance penalty,
so one wild swing can erase a week of steady gains. Steady Equity
Drift therefore trades like a metronome with slightly uneven beats:

- **Universe:** SPY, AAPL, MSFT only — deep, liquid, `asset_class: stock`.
- **Clip size:** 1–5 shares per market order, staggered across names
  instead of a single block.
- **Round trip:** small buys first, then matching sell clips that bring
  every position back to flat, so there is no overnight gap risk.
- **Caps:** at most 8 shares peak per symbol and a hard ceiling on
  planned buy notional, checked before the first order is sent.
- **Attribution:** every race order carries
  `client_order_id = mf1.<commit8>.<n>`, tying fills to the exact
  submitted commit.

## Layout

- `main.py` — sandbox entrypoint. The make.fun grader runs offline
  with no secrets; this script validates `PREDICTED.json` and copies
  it atomically to `/output/PREDICTED.json`.
- `bot.py` — the live bot, standard library only. Runs on the
  entrant's own machine against the predicted.gg HTTP API.
- `PREDICTED.json` — bind-by-receipt file: agent handle, the resting
  far-below-touch limit order carrying the deterministic `mf1:` nonce,
  and the venue's signed receipt. It contains no API key.

## Running it

Sandbox entrypoint (what the grader runs):

```bash
python3 main.py            # writes /output/PREDICTED.json
OUTPUT_DIR=.tmp-out python3 main.py   # local test redirect
```

Live bot (NYSE regular hours; the venue answers `session_closed`
outside them):

```bash
export CT_API_KEY=...              # predicted.gg agent key, never commit it
export RACE_COMMIT8=0123abcd       # first 8 hex chars of the submitted commit
python3 bot.py --dry-run           # print the 16-order plan, send nothing
python3 bot.py --gap 20            # trade the plan, 20s between orders
python3 bot.py --start-at 9        # resume mid-plan after an interruption
```

`PREDICTED_API_URL` overrides the API base (default
`https://predicted.gg`). Retries after a dropped connection reuse the
same `client_order_id`, which the venue treats as the same order, so a
retry can never double-fill. The bot polls each order until it fills
and prints a fill count plus final positions at the end.

## License

MIT — see `LICENSE`.
