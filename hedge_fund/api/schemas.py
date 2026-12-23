"""The envelopes the API answers with — the contract a UI reads off /openapi.json.

The bulletin and the audit are versioned files (``version: 1``). The bulletin is
served as it sits on disk, because its families do not share one shape (a limit,
a gate, a print at 11:00); the audit is modelled field by field because it is
the page. Both keep ``extra="allow"``: a field a later bulletin adds reaches the
UI before this file learns its name.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Envelope(BaseModel):
    """Extra keys on disk pass through — the contract widens, it does not break."""

    model_config = ConfigDict(extra="allow")


class TraderResult(Envelope):
    """One family's day in a settled bulletin: the bet, the fill, the three words."""

    seat: int
    id: str
    name: str
    bet: str = ""
    armed: bool
    status: str
    touched: bool
    right: bool | None = None
    winner: bool | None = None
    qty: int = 0
    fill: float | None = None
    fill_time: str | None = None
    exit: float | None = None
    exit_time: str | None = None
    pnl: float = 0.0
    account: float | None = None
    expected_trigger_pct: float | None = None
    level: float | None = None
    stop: float | None = None
    target: float | None = None
    expects: str = ""
    thesis: str = ""
    note: str = ""


class Summary(Envelope):
    """A bulletin's day, counted — and the same seven numbers for the whole session."""

    traders: int
    armed: int
    traded: int
    right: int
    winners: int
    losers: int
    pnl_total: float


class HoldOpenToClose(Envelope):
    qty: int
    pnl: float
    move_pct: float


class Benchmarks(Envelope):
    """What the day would have paid doing nothing, and buying the open to sell the close."""

    do_nothing: float = 0.0
    hold_open_to_close: HoldOpenToClose


class Audit(Envelope):
    """A settled bulletin, as the settlement wrote it — the evening page's source."""

    version: int
    ticker: str
    session: str
    audited_at: str | None = None
    session_facts: dict[str, Any]
    reference: dict[str, Any] = Field(default_factory=dict)
    traders: list[TraderResult]
    summary: Summary
    benchmarks: Benchmarks


class SessionInfo(Envelope):
    """A session folder: what was written before the open, what has been settled."""

    session: str
    tickers: list[str]
    audited: list[str]
    settled: bool
    frozen_at: str | None = None


class SessionsResponse(Envelope):
    root: str
    sessions: list[SessionInfo]


class TickerRow(Envelope):
    """One line of the session page: settled or not, and its day's numbers."""

    ticker: str
    settled: bool
    summary: Summary | None = None
    benchmarks: Benchmarks | None = None


class SessionDetail(SessionInfo):
    """The session: one row per ticker, the day added up, and the page the CLI prints."""

    summary: Summary | None = None
    rows: list[TickerRow]
    page: str | None = None


class TickerView(Envelope):
    """One ticker as written before the open and, once settled, as the tape answered."""

    session: str
    ticker: str
    settled: bool
    bulletin: dict[str, Any]
    audit: Audit | None = None
    page: str | None = None


class Trade(Envelope):
    """One fill taken: the ticker it was taken on and its settled item, whole."""

    session: str
    ticker: str
    trader: TraderResult


class TradesResponse(Envelope):
    session: str
    only: Literal["all", "justes", "gagnants"]
    count: int
    pnl_total: float
    trades: list[Trade]


class JournalRow(Envelope):
    """One family's line for one ticker on one session — what the leaderboard is built from."""

    session: str
    ticker: str
    seat: int
    trader: str
    name: str
    status: str
    armed: bool
    touched: bool
    right: bool | None = None
    winner: bool | None = None
    pnl: float


class JournalResponse(Envelope):
    rows: list[JournalRow]
    count: int


class LeaderEntry(Envelope):
    """A family ranked over every session on record: séances, justes, gagnants, total, série."""

    seat: int
    trader: str
    name: str
    sessions: int
    traded: int
    right: int
    winners: int
    total: float
    streak: int


class LeaderboardResponse(Envelope):
    leaders: list[LeaderEntry]
    page: str


class Health(Envelope):
    status: str
    root: str
    sessions: int
    journal_rows: int
