# Frozen portfolio allocations

One JSON per allocation, written before the open and priced on the previous
close. The file is the record: what was bought, in how many whole shares, at
what reference price, and the rules it was built under. Same discipline as
`research/plans/` — editing it after the open destroys what it is for.

This is **not** the tournament. The tournament (`research/tournament/`) is a
lab: ten rules, one name, $1,000 each as a measuring device. This is one
$10,000 account with six lines, built to be held.

## The 2026-12-15 allocation — $10,000, six lines

| ticker | sector | shares | ref price | amount | weight |
|---|---|---|---|---|---|
| NVDA | semiconductors | 12 | 123.62 | 1 483.44 | 14.83 % |
| MSFT | software and cloud | 4 | 428.19 | 1 712.76 | 17.13 % |
| AMZN | consumer and cloud | 7 | 253.28 | 1 772.96 | 17.73 % |
| JPM | banks | 5 | 294.09 | 1 470.45 | 14.70 % |
| XOM | energy | 13 | 151.23 | 1 965.99 | 19.66 % |
| WMT | consumer staples | 13 | 122.60 | 1 593.80 | 15.94 % |
| cash | | | | 0.60 | 0.01 % |

Invested 9 999.40 $ (99.99 %). One sector per line, six sectors. Measured
1-year portfolio volatility with these weights: 15.7 % a year, against 33.0 %
for the weighted average of the lines alone (NVDA alone: 53.5 %).

## Marks — at the 2026-12-22 closes

Read off the frozen file, which is never edited (`frozen.value`):

```bash
../.venv/bin/python -m hedge_fund.portfolio.frozen research/portfolio/2026-12-15.json \
  NVDA=134.93 MSFT=458.91 AMZN=272.83 JPM=307.50 XOM=158.67 WMT=122.94
```

```
  NVDA    12 x   134.93 =   1619.16   +9.15 %
  MSFT     4 x   458.91 =   1835.64   +7.17 %
  AMZN     7 x   272.83 =   1909.81   +7.72 %
  JPM      5 x   307.50 =   1537.50   +4.56 %
  XOM     13 x   158.67 =   2062.71   +4.92 %
  WMT     13 x   122.94 =   1598.22   +0.28 %
  total 10563.64 $  (+5.64 %)
```

| ticker | value | weight of the marked account |
|---|---:|---:|
| NVDA | 1 619.16 | 15.33 % |
| MSFT | 1 835.64 | 17.38 % |
| AMZN | 1 909.81 | 18.08 % |
| JPM | 1 537.50 | 14.55 % |
| XOM | 2 062.71 | 19.53 % |
| WMT | 1 598.22 | 15.13 % |

The weights above are on the marked total (10 563.64 $), not on the 10 000 $
the file carries. Every one is still inside the 10–20 % band — low JPM
14.55 %, high XOM 19.53 % — so the `rebalance` rule is not triggered and the
allocation holds through the 2026-12-23 session: nothing new is written for
that day. The next scheduled review is the first trading day of January 2027,
Monday 4 January (the 1st falls on a Friday). XOM is the line with the least
room: +3.0 % on XOM alone, the other lines standing still, takes it through
20 % — and that breach is what would open a review.

## Why six lines and not ten

Ten lines at $1,000 each, in whole shares, only invests $8,578 of the $10,000:
14.2 % stays in cash because of rounding (UNH 2 shares = $679.64, 32 % idle;
TSLA 27.5 %; AMZN 24.0 %; GOOGL 20.0 %). And the tenth line adds almost
nothing: measured over one year on the ten candidates (mean pairwise
correlation 0.10, mean single-name vol 34.5 %), an equal-weighted basket's
annual volatility runs 34.5 % (1 line), 21.9 % (3), 18.3 % (5), 17.4 % (6),
16.0 % (8), 15.2 % (10). Going 6 → 10 buys 2.2 points of volatility for 14.2
points of dead cash. So: 5 to 7 lines, about $1 400–2 000 each, and prefer
crossing sectors to adding names.

## Rules (`rules` block in the file)

- `lines`: 5 to 7
- `max_weight_pct`: 20.0 — no line above one fifth of the account
- `min_weight_pct`: 10.0 — a smaller line is noise
- `min_sectors`: 4 — six here, one per line
- `min_invested_pct`: 99.0 — whole-share rounding must not leave the money idle
- `rebalance`: no intraday change. Review on the first trading day of Jan,
  Apr, Jul or Oct, or when any weight leaves the 10–20 % band. Rebalancing
  sells winners and buys losers: it is a rule, not an opinion, and it costs
  a spread (5 bps a side in the paper model).

## Check it, value it

```bash
../.venv/bin/python -m hedge_fund.portfolio.frozen research/portfolio/2026-12-15.json
```

prints every invariant with its verdict and exits non-zero if any fails. With
prices (`TICKER=price` pairs) it also marks the lines:

```bash
../.venv/bin/python -m hedge_fund.portfolio.frozen research/portfolio/2026-12-15.json \
  NVDA=126.10 MSFT=431.00 AMZN=256.40 JPM=295.80 XOM=150.10 WMT=123.50
```

The checks are in `hedge_fund/portfolio/frozen.py` (`check`, `value`), tests in
`hedge_fund/portfolio/test_frozen.py`.

## Rejected alternatives (kept for the record)

- **Ten lines at $1,000** — see the arithmetic above: 14.2 % idle cash for
  2.2 points of volatility.
- **An ETF core** — 7 000 $ in a broad index fund plus 3 × 1 000 $ single
  names remains the more robust answer for a real account and costs nothing
  to hold. It was not kept because this file records a stock-picking
  portfolio the user asked for; the line count and the sector spread are the
  substitute for it.
