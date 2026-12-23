# api — the tournament over HTTP

The paper tournament read over HTTP, for a UI to draw. It is a **reader**: a
bulletin is the frozen JSON the morning wrote (`research/tournament/<session>/<TICKER>.json`),
an audit is the evening's settlement (`*.audit.json`), the journal is one line per
trader (`journal.jsonl`). No route settles a session or writes a bulletin —
settling stays `python -m hedge_fund.paper.tournament --session <date>`.

```bash
python -m hedge_fund.api                            # http://127.0.0.1:8000, docs on /docs
python -m hedge_fund.api --port 8080                # another port
python -m hedge_fund.api --root /path/to/research/tournament
aihf-api                                            # the same, as a script
```

The contract is `/openapi.json` (interactive docs on `/docs`, redoc on `/redoc`):
generate the UI's types from it rather than from this page. The root is
`--root`, else `$HEDGE_FUND_TOURNAMENT_ROOT`, else the checkout's
`research/tournament` — so the server answers from any working directory. CORS
is open (`*`, `GET` only) because the UI is expected on another origin; pass
`cors_origins=[...]` to `create_app` to close it. Files are read on every call:
settle a session and the page is there on the next request, no restart.

## Routes

| Route | What it answers |
|---|---|
| `GET /health` | up · the root read · sessions on disk · journal lines |
| `GET /api/tournament/sessions` | every session, newest first: tickers written, tickers settled, the last `frozen_at` |
| `GET /api/tournament/sessions/{session}` | one session: a row per ticker (its day's summary + benchmarks), the session added up, the evening page the CLI prints |
| `GET /api/tournament/sessions/{session}/tickers/{ticker}` | the bulletin as frozen, and once settled its audit (ten traders, three words, the thesis) and its page |
| `GET /api/tournament/sessions/{session}/trades?only=all\|justes\|gagnants` | the fills taken, winners first — `format=text` for the CLI table, `+detail=true` for each trade in full |
| `GET /api/tournament/journal?session=&ticker=&trader=` | the journal, narrowed by session, ticker or family |
| `GET /api/tournament/leaderboard` | the ten families ranked over every session on record, plus the table as text |

`404` for an unknown session or ticker. `409` for a session whose bulletins are
on disk but which is not settled yet — the pre-registration is there, the
evening's verdict is not written.

## Examples

```bash
curl -s localhost:8000/api/tournament/sessions | jq '.sessions[] | {session, settled, frozen_at}'
curl -s localhost:8000/api/tournament/sessions/2026-12-15 | jq '.summary'
curl -s localhost:8000/api/tournament/sessions/2026-12-15/tickers/NVDA | jq '.audit.traders[] | {name, status, pnl}'
curl -s 'localhost:8000/api/tournament/sessions/2026-12-15/trades?only=gagnants' | jq '.trades[] | {ticker, name: .trader.name, thesis: .trader.thesis}'
curl -s 'localhost:8000/api/tournament/sessions/2026-12-15/trades?format=text&detail=true&only=gagnants'
curl -s localhost:8000/api/tournament/leaderboard | jq '.leaders[] | {name, total, streak}'
```

A ticker before the open, then after the close — the two states of the same route:

```json
// GET /api/tournament/sessions/2026-12-23/tickers/NVDA   → 200, no audit yet
{"session": "2026-12-23", "ticker": "NVDA", "settled": false,
 "bulletin": {"frozen_at": "2026-12-22T18:48:15-05:00", "reference": {"prior_close": 134.93, "atr14": 5.7}, "traders": [{"id": "creux", "entry": 132.08, "stop": 129.23, "target": 134.93, "thesis": "…"}]},
 "audit": null, "page": null}
```

## Layout

```
app.py            create_app(root, cors_origins) → FastAPI; /health; CORS
__main__.py       python -m hedge_fund.api / aihf-api — argparse, then uvicorn
deps.py           get_store(request) — the one dependency the routes share
store.py          the root, a session folder, its bulletins, its audits, the journal
schemas.py        the pydantic envelopes — the contract a UI reads off /openapi.json
routers/tournament.py   the seven routes, answering from tournament.read_audits / render* / leaderboard
```

The bulletin and the audit files are versioned (`version: 1`) and served whole;
`extra="allow"` on every envelope means a field a later bulletin adds reaches the
UI before `schemas.py` learns its name.

Tests: `python -m pytest hedge_fund/api` — they read the checkout's own sessions
(2026-12-15 settled, 2026-12-23 written before the open) and never touch the network.
