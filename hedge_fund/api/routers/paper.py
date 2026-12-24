"""The paper-fund routes — the write side, mounted only when the server runs with --write.

What the CLI does with ``aihf paper``, asked over HTTP by a UI: list the funds,
read one, read a fund's chain session by session, deploy a saved mandate at a
universe, advance a fund by a session, set the kill switch, clear it, save a
new mandate, and read the strategy library the mandate is composed from.

Every route needs ``Authorization: Bearer <token>`` (the server's ``--token`` /
``$HEDGE_FUND_API_TOKEN``). Nothing is recomputed: the routes call the same
``deploy``, ``tick``, ``redo``, ``Ledger`` and ``save_spec`` the CLI calls, and
the fund's directory under ``~/.hedge-fund/paper/`` is the whole state.

A fund's own refusals are 409 (already deployed, halted, nothing due yet); a
name that is not a fund or a mandate is 404; a malformed request is 422.
``POST …/tick`` fetches prices and, at a rebalance, asks the analysts: it takes
as long as ``aihf paper tick`` would, and it halts the fund on failure, exactly
as the CLI does.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from hedge_fund.api.deps import get_paper, require_token
from hedge_fund.api.paper import analyst_registry, Conflict, PaperStore, strategy_library
from hedge_fund.api.schemas import (
    AnalystsResponse,
    FundDetail,
    FundRequest,
    FundSummary,
    FundsResponse,
    HaltRequest,
    LedgerPoint,
    LedgerResponse,
    LedgerSessionView,
    MandateSaved,
    MandatesResponse,
    StrategiesResponse,
    TickRequest,
    TickResponse,
)
from hedge_fund.api.store import Missing
from hedge_fund.fund import FundSpec

router = APIRouter(prefix="/api/paper", tags=["paper"], dependencies=[Depends(require_token)])


def _http(exc: Exception) -> HTTPException:
    """The status a refusal deserves: 404 not there, 409 the fund refuses, 422 a bad request."""
    if isinstance(exc, Missing):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, Conflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=422, detail=str(exc))


# --------------------------------------------------------------------------
# funds


@router.get("/funds", response_model=FundsResponse)
def funds(store: PaperStore = Depends(get_paper)) -> FundsResponse:
    """Every deployed paper fund, in name order — ``aihf paper list``, per fund."""
    return FundsResponse(root=str(store.root), funds=[FundSummary(**row) for row in store.funds()])


@router.get("/funds/{name}", response_model=FundDetail)
def fund(name: str, store: PaperStore = Depends(get_paper)) -> FundDetail:
    """One fund: its row, the mandate it was deployed with, its last record, its pending decision."""
    try:
        return FundDetail(**store.fund(name))
    except (Missing, Conflict, ValueError) as exc:
        raise _http(exc) from exc


@router.get("/funds/{name}/ledger", response_model=LedgerResponse)
def ledger(name: str, since: str | None = None, store: PaperStore = Depends(get_paper)) -> LedgerResponse:
    """The fund's chain, oldest first — every recorded session, as a curve's points.

    ``since`` keeps the sessions at or after it: what an incremental sync asks
    for. Each point carries the record's own numbers; the record whole — the
    trade executed, the decision taken, the marks behind it — is
    ``GET /api/paper/funds/{name}/ledger/{session}``.
    """
    try:
        points = store.ledger(name, since=since)
    except (Missing, Conflict, ValueError) as exc:
        raise _http(exc) from exc
    return LedgerResponse(name=name, count=len(points), points=[LedgerPoint(**point) for point in points])


@router.get("/funds/{name}/ledger/{session}", response_model=LedgerSessionView)
def ledger_session(name: str, session: str, store: PaperStore = Depends(get_paper)) -> LedgerSessionView:
    """One recorded session whole: the book after the close, the decision, the fills.

    A session the chain never recorded is a 404 — the ledger on disk is the
    only list this route reads, so a name that is not on it reaches no file.
    """
    try:
        record = store.record(name, session)
    except (Missing, Conflict, ValueError) as exc:
        raise _http(exc) from exc
    return LedgerSessionView(name=name, session=session, record=record)


@router.post("/funds", status_code=201, response_model=FundDetail)
def deploy(body: FundRequest, store: PaperStore = Depends(get_paper)) -> FundDetail:
    """Deploy a saved mandate at a universe — ``aihf paper create <name> --mandate <mandate> --universe …``.

    ``mandate`` is the name of a YAML under the mandates folder (``GET /api/paper/mandates``),
    not a path: the server never reads a file the caller chose by path.
    """
    try:
        return FundDetail(**store.deploy(body.name, body.mandate, body.universe))
    except (Missing, Conflict, ValueError) as exc:
        raise _http(exc) from exc


@router.post("/funds/{name}/tick", response_model=TickResponse)
def tick(name: str, body: TickRequest | None = None, store: PaperStore = Depends(get_paper)) -> TickResponse:
    """Advance the fund by one session — ``aihf paper tick <name>``.

    Idempotent like the CLI: called twice for the same session, the second call
    finds nothing due (409) rather than double-trading. ``session`` names the
    next unrecorded session explicitly; ``again`` runs the last recorded one
    again and replaces its record (``aihf paper tick --again``).
    """
    body = body or TickRequest()
    try:
        record = store.tick(name, session=body.session, again=body.again)
    except (Missing, Conflict, ValueError) as exc:
        raise _http(exc) from exc
    summary = FundSummary(**store.summary(store.directory(name)))
    return TickResponse(fund=summary, record=record.model_dump(mode="json"))


@router.post("/funds/{name}/halt", response_model=FundSummary)
def halt(name: str, body: HaltRequest, store: PaperStore = Depends(get_paper)) -> FundSummary:
    """Set the kill switch — ``aihf paper halt <name> --reason "…"``: ticks refuse to trade."""
    try:
        return FundSummary(**store.halt(name, body.reason))
    except (Missing, Conflict, ValueError) as exc:
        raise _http(exc) from exc


@router.post("/funds/{name}/resume", response_model=FundSummary)
def resume(name: str, store: PaperStore = Depends(get_paper)) -> FundSummary:
    """Clear the kill switch — ``aihf paper resume <name>``."""
    try:
        return FundSummary(**store.resume(name))
    except (Missing, Conflict, ValueError) as exc:
        raise _http(exc) from exc


# --------------------------------------------------------------------------
# mandates and the palette they are composed from


@router.get("/mandates", response_model=MandatesResponse)
def mandates(store: PaperStore = Depends(get_paper)) -> MandatesResponse:
    """Every saved mandate — the definitions a fund can be deployed from."""
    return MandatesResponse(root=str(store.mandates_root), mandates=store.mandates())


@router.post("/mandates", status_code=201, response_model=MandateSaved)
def save_mandate(spec: FundSpec, store: PaperStore = Depends(get_paper)) -> MandateSaved:
    """Save a new mandate as ``<mandates>/<name>.yaml`` — the fund wizard's last step, over HTTP.

    The body is the mandate itself (the same YAML the TUI writes, as JSON): a
    name, the strategies that staff the desk, the risk limits and the capital.
    Never overwrites an existing mandate: a name already taken is a 409.
    """
    try:
        path = store.save_mandate(spec)
    except (Missing, Conflict, ValueError) as exc:
        raise _http(exc) from exc
    return MandateSaved(name=spec.name, path=str(path))


@router.get("/strategies", response_model=StrategiesResponse)
def strategies() -> StrategiesResponse:
    """The strategies shipped in ``hedge_fund/strategies/`` — the pods a mandate picks from."""
    return StrategiesResponse(strategies=strategy_library())


@router.get("/analysts", response_model=AnalystsResponse)
def analysts() -> AnalystsResponse:
    """The analysts a custom strategy may be staffed with, and what each one is allowed to do."""
    return AnalystsResponse(analysts=analyst_registry())


__all__: list[str] = ["router"]
