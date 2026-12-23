"""The tournament routes — sessions, tickers, trades, journal, leaderboard.

Nothing is recomputed here that the CLI already computes: the pages are
``render``, the tables are ``render_trades`` and ``render_trade_details``, the
ranking is ``leaderboard`` over the journal — the same functions, called from a
request instead of from ``main``.

A session that has bulletins but no audit yet is a 409, not an empty page: the
pre-registration is on disk, the evening's verdict is not written, and settling
stays the CLI's job.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Literal, Mapping

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse

from hedge_fund.api.deps import get_store
from hedge_fund.api.schemas import (
    JournalResponse,
    LeaderboardResponse,
    SessionDetail,
    SessionInfo,
    SessionsResponse,
    Summary,
    TickerRow,
    TickerView,
    Trade,
    TradesResponse,
)
from hedge_fund.api.store import Missing, Store
from hedge_fund.paper.tournament import (
    leaderboard,
    render,
    render_leaderboard,
    render_trade_details,
    render_trades,
    trades_taken,
)

router = APIRouter(prefix="/api/tournament", tags=["tournament"])

Only = Literal["all", "justes", "gagnants"]

_COUNTS = ("traders", "armed", "traded", "right", "winners", "losers")


# --------------------------------------------------------------------------
# reading the session


def _latest_frozen_at(bulletins: Iterable[Mapping[str, Any]]) -> str | None:
    """The stamp of the last bulletin written — the moment the session stopped being editable."""
    stamps = [bulletin["frozen_at"] for bulletin in bulletins if bulletin.get("frozen_at")]
    return max(stamps, key=datetime.fromisoformat) if stamps else None


def _info(store: Store, session: str) -> SessionInfo:
    bulletins = store.bulletins(session)
    tickers = [bulletin["ticker"] for bulletin in bulletins]
    audited = store.audited(session)
    return SessionInfo(
        session=session,
        tickers=tickers,
        audited=audited,
        settled=bool(tickers) and set(audited) == set(tickers),
        frozen_at=_latest_frozen_at(bulletins),
    )


def _added_up(summaries: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """The day in one line: every bulletin's counts summed, its money added."""
    total: dict[str, Any] = {key: 0 for key in _COUNTS}
    total["pnl_total"] = 0.0
    for summary in summaries:
        for key in _COUNTS:
            total[key] += summary[key]
        total["pnl_total"] = round(total["pnl_total"] + summary["pnl_total"], 4)
    return total


def _settled(store: Store, session: str) -> list[dict[str, Any]]:
    """The session's audits — 404 for an unknown session, 409 while the evening page is not written."""
    try:
        store.folder(session)
    except Missing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not store.audited(session):
        raise HTTPException(status_code=409, detail=f"{session}: not settled yet — settle the session first")
    return store.audits(session)


# --------------------------------------------------------------------------
# routes


@router.get("/sessions", response_model=SessionsResponse)
def list_sessions(store: Store = Depends(get_store)) -> SessionsResponse:
    """Every session on record, the newest first — the tickers written, the tickers settled."""
    sessions = [info for info in (_info(store, session) for session in store.sessions()) if info.tickers]
    return SessionsResponse(root=str(store.root), sessions=sessions)


@router.get("/sessions/{session}", response_model=SessionDetail)
def read_session(session: str, store: Store = Depends(get_store)) -> SessionDetail:
    """One session: a row per ticker, the day added up, and the page the CLI prints when settled."""
    try:
        info = _info(store, session)
        audits = store.audits(session) if info.audited else []
    except Missing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    by_ticker = {audit["ticker"]: audit for audit in audits}
    rows = [
        TickerRow(
            ticker=ticker,
            settled=ticker in by_ticker,
            summary=by_ticker[ticker]["summary"] if ticker in by_ticker else None,
            benchmarks=by_ticker[ticker]["benchmarks"] if ticker in by_ticker else None,
        )
        for ticker in info.tickers
    ]
    page = summary = None
    if audits:
        page = "\n\n".join(render(audit) for audit in audits) + "\n\n" + render_leaderboard(leaderboard(store.journal()))
        summary = Summary(**_added_up(audit["summary"] for audit in audits))
    return SessionDetail(**info.model_dump(), rows=rows, summary=summary, page=page)


@router.get("/sessions/{session}/tickers/{ticker}", response_model=TickerView)
def read_ticker(session: str, ticker: str, store: Store = Depends(get_store)) -> TickerView:
    """One ticker's bulletin, and — once the session is settled — its audit and its page."""
    try:
        bulletin = store.bulletin(session, ticker)
        audit = store.audit(session, ticker)
    except Missing as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return TickerView(
        session=session,
        ticker=bulletin["ticker"],
        settled=audit is not None,
        bulletin=bulletin,
        audit=audit,
        page=render(audit) if audit else None,
    )


@router.get(
    "/sessions/{session}/trades",
    response_model=TradesResponse,
    responses={200: {"content": {"text/plain": {}}, "description": "the CLI's trade table; with detail=true, each trade in full"}},
)
def read_trades(
    session: str,
    only: Only = "all",
    detail: bool = Query(False, description="with format=text: each trade in full — the sentence, the plan, the fill — instead of the table"),
    as_format: Literal["json", "text"] = Query("json", alias="format"),
    store: Store = Depends(get_store),
) -> TradesResponse | PlainTextResponse:
    """The fills the session took, the winners first — the JSON rows, or the CLI's own table."""
    audits = _settled(store, session)
    if as_format == "text":
        body = render_trade_details(audits, only=only) if detail else render_trades(audits, only=only)
        return PlainTextResponse(body + "\n")
    taken = trades_taken(audits, only)
    return TradesResponse(
        session=session,
        only=only,
        count=len(taken),
        pnl_total=round(sum(item["pnl"] for _, item in taken), 4),
        trades=[Trade(session=session, ticker=result["ticker"], trader=item) for result, item in taken],
    )


@router.get("/journal", response_model=JournalResponse)
def read_journal_rows(
    session: str | None = None,
    ticker: str | None = None,
    trader: str | None = None,
    store: Store = Depends(get_store),
) -> JournalResponse:
    """The journal, one line per trader per ticker per session — narrowed by session, ticker or family."""
    rows = store.journal()
    if session is not None:
        rows = [row for row in rows if row["session"] == session]
    if ticker is not None:
        wanted = ticker.upper()
        rows = [row for row in rows if row["ticker"] == wanted]
    if trader is not None:
        rows = [row for row in rows if row["trader"] == trader]
    return JournalResponse(rows=rows, count=len(rows))


@router.get("/leaderboard", response_model=LeaderboardResponse)
def read_leaderboard(store: Store = Depends(get_store)) -> LeaderboardResponse:
    """The ten families ranked over every session on record — never the winner of the day."""
    leaders = leaderboard(store.journal())
    return LeaderboardResponse(leaders=leaders, page=render_leaderboard(leaders))
