# api — the tournament over HTTP (and the paper funds, behind a token)

The paper tournament read over HTTP, for a UI to draw. It is a **reader**: a
bulletin is the frozen JSON the morning wrote (`research/tournament/<session>/<TICKER>.json`),
an audit is the evening's settlement (`*.audit.json`), the journal is one line per
trader (`journal.jsonl`). No route settles a session or writes a bulletin —
settling stays `python -m hedge_fund.paper.tournament --session <date>`.

A **paper fund** is the other thing: the user's own desk under
`~/.hedge-fund/paper/<name>/`, the one `aihf paper` deploys and ticks. Started
with `--write` and a token, the server also offers `/api/paper` — deploy a
saved mandate at a universe, advance the fund a session, halt it, resume it,
save a new mandate, and read a fund's chain session by session (the points a
NAV curve and its drawdown are drawn from). The tournament routes stay GET-only
either way.

```bash
python -m hedge_fund.api                            # http://127.0.0.1:8000, docs on /docs
python -m hedge_fund.api --port 8080                # another port
python -m hedge_fund.api --root /path/to/research/tournament
python -m hedge_fund.api --write --token "$HEDGE_FUND_API_TOKEN"   # also /api/paper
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

## Write mode — `/api/paper`

Only mounted with `--write` **and** a token: `--token`, else
`$HEDGE_FUND_API_TOKEN` (the server refuses to start with `--write` and no
token). Every route under `/api/paper` — reads included — demands
`Authorization: Bearer <token>`; missing and wrong both answer `401` with
`WWW-Authenticate: Bearer`. A default server has none of these routes at all.

| Route | What it does | The CLI it is |
|---|---|---|
| `GET /api/paper/funds` | every deployed fund: mandate, universe, cadence, capital, sessions, last session, NAV, halt, runner | `aihf paper list` |
| `GET /api/paper/funds/{name}` | one fund whole: that row + the mandate snapshot (`fund.yaml`), the last record, the pending decision's weights | `aihf paper status <name>` |
| `GET /api/paper/funds/{name}/ledger?since=` | the fund's chain, oldest first — one point per recorded session (`session, nav, cash, benchmark, benchmark_close, rebalance, positions, marks, prev_hash, hash`); `since` keeps the sessions at or after it (inclusive), what an incremental sync asks for. `superseded/` records are off the chain and never listed | `aihf paper`, `s` — a fund's history |
| `GET /api/paper/funds/{name}/ledger/{session}` | one recorded session whole: the `SessionRecord` as the ledger wrote it — `executed`, `decision`, `marks`, `universe`, the hash chain. A session the chain never recorded is a `404` | `aihf paper`, `s` — a fund's history |
| `POST /api/paper/funds` | deploy a saved mandate at a universe — body `{name, mandate, universe}`, `mandate` is a name under the mandates folder, not a path | `aihf paper create <name> --mandate … --universe …` |
| `POST /api/paper/funds/{name}/tick` | advance one session (idempotent); body `{session?, again?}` — `session` backfills the next unrecorded one, `again` re-runs the last (`--again`) | `aihf paper tick <name>` |
| `POST /api/paper/funds/{name}/halt` | set the kill switch — body `{reason}` | `aihf paper halt <name> --reason …` |
| `POST /api/paper/funds/{name}/resume` | clear the kill switch | `aihf paper resume <name>` |
| `GET /api/paper/mandates` | the saved mandates (`~/.hedge-fund/mandates/*.yaml`), invalid ones with their error | `discover_funds` |
| `POST /api/paper/mandates` | save a new mandate — body is the mandate itself (the YAML the wizard writes, as JSON); never overwrites | `save_spec` |
| `GET /api/paper/strategies` | the shipped strategy library (`hedge_fund/strategies/`) | `load_strategy` |
| `GET /api/paper/analysts` | the analyst registry: approach, horizon, whether it is an LLM | `ALPHA_MODEL_REGISTRY` |

The fund's own refusals are `409`: the name is taken, the fund is halted, or no
session is due yet. An unknown fund or mandate is `404`; a bad name, a malformed
mandate or a bad `session` is `422`. Nothing is recomputed: the routes call the
same `deploy`, `tick`, `redo`, `Ledger.halt/resume` and `save_spec` that
`aihf paper` calls, and the fund directory is the whole state — a fund deployed
here is a fund `aihf paper list` shows.

`POST …/tick` fetches prices and, at a rebalance, asks the analysts: it takes as
long as `aihf paper tick` would, and, as the CLI does, a failure inside the tick
**halts the fund** rather than leaving a half-written session. Run it from a UI
with a spinner, not on a page load.

Write mode also lets the CORS origins allowed to `POST` (the default stays `*`);
the token, not CORS, is what guards a write — a browser never sends a bearer
token by itself. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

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

Write mode, end to end — a mandate saved, deployed, halted, resumed:

```bash
T='Authorization: Bearer '"$HEDGE_FUND_API_TOKEN"
curl -s -H "$T" localhost:8000/api/paper/strategies | jq '.strategies[].name'
curl -s -H "$T" localhost:8000/api/paper/analysts | jq '.analysts[] | {name, approach, horizon_days, llm}'
curl -s -H "$T" -H 'Content-Type: application/json' -X POST localhost:8000/api/paper/mandates \
     -d @mandate.json   # the mandate the wizard writes, as JSON: {"schema_version": 2, "name": "my-desk", …}
curl -s -H "$T" localhost:8000/api/paper/mandates | jq '.mandates[] | {name, error}'
curl -s -H "$T" -H 'Content-Type: application/json' -X POST localhost:8000/api/paper/funds \
     -d '{"name": "alpha", "mandate": "my-desk", "universe": ["AAPL", "MSFT"]}' | jq '{name, mandate, cadence}'
curl -s -H "$T" -X POST localhost:8000/api/paper/funds/alpha/tick | jq '.record | {session, nav}'
curl -s -H "$T" localhost:8000/api/paper/funds/alpha/ledger | jq '.points[] | {session, nav, benchmark_close}'
curl -s -H "$T" 'localhost:8000/api/paper/funds/alpha/ledger?since=2026-12-15' | jq '.count'   # only what a sync does not have
curl -s -H "$T" localhost:8000/api/paper/funds/alpha/ledger/2026-12-18 | jq '.record.executed'
curl -s -H "$T" -H 'Content-Type: application/json' -X POST localhost:8000/api/paper/funds/alpha/halt \
     -d '{"reason": "manual stop"}' | jq '{name, halted}'
curl -s -H "$T" -X POST localhost:8000/api/paper/funds/alpha/resume | jq '{name, halted}'
```

## Layout

```
app.py            create_app(root, cors_origins, write, token, paper_root, mandates_root) → FastAPI; /health; CORS
__main__.py       python -m hedge_fund.api / aihf-api — argparse, then uvicorn (--write, --token, …)
deps.py           get_store / get_paper — the dependencies; require_token — the bearer check
store.py          the root, a session folder, its bulletins, its audits, the journal
paper.py          PaperStore — the deployed funds and the mandate library, written through the CLI's calls
schemas.py        the pydantic envelopes — the contract a UI reads off /openapi.json
routers/tournament.py   the seven routes, answering from tournament.read_audits / render* / leaderboard
routers/paper.py        the twelve write-mode routes, behind require_token
```

The bulletin and the audit files are versioned (`version: 1`) and served whole;
`extra="allow"` on every envelope means a field a later bulletin adds reaches the
UI before `schemas.py` learns its name. The paper envelopes are `extra="allow"`
too; the request bodies (`FundRequest`, `TickRequest`, `HaltRequest`) are
`extra="forbid"`, so a typo in a write is a `422`, not a silent default.

Tests: `python -m pytest hedge_fund/api` — `test_api.py` reads the checkout's own
sessions (2026-12-15 settled, 2026-12-23 written before the open) and never
touches the network; `test_paper_api.py` runs against a tmp paper root and a tmp
mandates root (never `~/.hedge-fund`), with the fetch replaced by a stub that
appends to the same ledger.
