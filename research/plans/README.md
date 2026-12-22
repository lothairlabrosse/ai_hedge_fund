# Pre-registered plans

One JSON per session, frozen before the open, settled after the close by
`hedge_fund.paper.plan_audit`. The file is the record: levels, size, the
measured expectancy it rests on, and the rules that would kill it. Editing it
after 09:30 ET on its session date destroys the only thing it is for.

## Settle a session

From the repository root, after 16:05 ET:

```bash
../.venv/bin/python -m hedge_fund.paper.plan_audit \
  --ticker NVDA --plan research/plans/NVDA-2026-12-14.json
```

It writes `NVDA-2026-12-14.audit.json` next to the plan, appends one line to
`journal.jsonl`, and prints the session:

```
NVDA 2026-12-14 — audit
  O 125.35  H 128.92  L 123.88  C 127.53   range 4.02 %   gap -0.18 %   390 bars
  leg  role      status        entry           exit               pnl $    pnl %
  A    executed  target        124.16 @ 09:48  127.53 @ 11:33     +6.47    +2.60
  V2   idle      not_triggered —               —                      —        —
  B    control   closed        127.90 @ 13:09  127.53 @ 15:59     -1.02    -0.40
  decision : A (target)   P&L +6.47 $ (+0.65 % of account)
  bench    : hold open→close +4.08 $ (+1.63 %)   cash 0.00   vs hold +2.38 $
  trigger  : pre-registered 45.8 % → 1   Brier 0.294
```

`role` is what the desk would have done: `executed` (the one position of the
session), `shadowed` (a live leg that filled after the position was already
open), `control` (a non-live leg — measured, never traded), `idle` (no fill).

## Re-derive a plan for any session

```bash
../.venv/bin/python -m hedge_fund.paper.plan_audit \
  --ticker NVDA --session 2026-12-11 --auto \
  --journal research/plans/journal.jsonl
```

`--auto` rebuilds the ladder from the close and ATR14 before that session, so
it is hindsight-free. It differs from a frozen plan by at most a cent: the
published ladder rounds some offsets and some levels.

## Score the journal

```bash
../.venv/bin/python -m hedge_fund.paper.plan_audit \
  --journal research/plans/journal.jsonl --stats
```

Two numbers decide whether the plan lives: the Brier score of the trigger
probability against the always-cash baseline (0.21), and the mean P&L per
traded session against hold open-to-close on the same sessions.
