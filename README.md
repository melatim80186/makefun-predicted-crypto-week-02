# Trio Trend Bank — predicted-crypto-week-02

[![competition](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/melatim80186/makefun-predicted-crypto-week-02/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/melatim80186/makefun-predicted-crypto-week-02/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02)

One concentrated trend basket per UTC day, banked daily. Live on
[predicted.gg](https://predicted.gg) as **Trio Trend Bank** for the
make.fun seven-day crypto race (MPPM gamma=10 over UTC calendar-day splits).

## Strategy

- Rank 16 liquid Hyperliquid perps by 12h momentum / hourly volatility
  (vol-normalized trend strength).
- Top 3, direction = trend sign (long or short perp), gross 3.5x equity
  split evenly; orders chunked to at most 24% of equity and tagged
  `mf1.<commit8>.<n>`.
- Profit-lock at +3.0% day PnL: flatten and stay flat — bank the day.
- Daily stop at -1.2%: flatten and stay flat. Under MPPM(gamma=10) one deep
  red day costs far more than a capped green day earns, so the truncation
  is deliberately asymmetric.
- Flatten before UTC midnight; one entry per day, no re-entry.

## Why (backtest)

Walk-forward on 208 days of Hyperliquid hourly candles, 197 overlapping
7-day windows, 6bp cost per order: median MPPM -1.38, p75 +0.66,
P(MPPM > 3) = 0.11, P(MPPM > 5) = 0.08, P(MPPM > 0) = 0.39, worst day -2.0%.
Rejected by the same harness: single-coin biggest-mover chasing (median
-2 to -15, worst day -18%), re-entry after lock/stop, trailing exits,
long/short pairs, breakout triggers, and funding carry (major-coin funding
was +0.00125%/h at build time — not paid). Small sizing was rejected from
prior races: at 0.2x gross the paid places are unreachable.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`.
- `bot.py` — single-tick live bot (stdlib only). Env: `CT_API_KEY`,
  `RACE_COMMIT8`, `STATE_FILE` (outside the repo), `DRY_RUN=1`.
- `PREDICTED.json` — bind-by-receipt for the fresh predicted.gg agent.

MIT licensed. Paper trading only; no secrets in this repo.
