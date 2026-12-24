"""The paper funds, driven over HTTP — the write side of the API.

The tournament is read-only because it must be: a bulletin is frozen before the
open. A paper fund is the opposite thing — a desk the user owns and drives, at
``~/.hedge-fund/paper/<name>/``, which the CLI advances with ``aihf paper tick``.
This module wraps the same calls the CLI makes (``deploy``, ``tick``, ``redo``,
``Ledger.halt``, ``save_spec``) and keeps no state of its own: the fund's
directory is the state, exactly as ``aihf paper`` leaves it.

It is mounted only when the server runs with ``--write`` and a bearer token; a
default server has no route in here at all. The paths can be pointed elsewhere
for tests with ``paper_root`` / ``mandates_root`` (or ``$HEDGE_FUND_PAPER_ROOT``
/ ``$HEDGE_FUND_MANDATES_ROOT``), the way the tournament root is.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from hedge_fund.data import CachedDataClient, FDClient
from hedge_fund.fund import discover_funds, FundSpec, load_spec, load_strategy, save_spec
from hedge_fund.paper import (
    deploy,
    FUND_FILE,
    is_running,
    Ledger,
    list_deployed,
    load_deployed,
    NothingDue,
    redo as paper_redo,
    tick as paper_tick,
    validate_fund_name,
)
from hedge_fund.paths import MANDATES_DIR, PAPER_DIR
from hedge_fund.pipeline import FundHalted, SessionRecord
from hedge_fund.signals import ALPHA_MODEL_REGISTRY, get_horizon_days, get_investment_approach, LLMAgent

from hedge_fund.api.store import Missing

PAPER_ROOT_ENV = "HEDGE_FUND_PAPER_ROOT"
MANDATES_ROOT_ENV = "HEDGE_FUND_MANDATES_ROOT"
STRATEGY_DIR = Path(__file__).resolve().parents[1] / "strategies"


class Conflict(RuntimeError):
    """A write the fund's own rules refuse — a 409: already there, halted, nothing due."""


def _root(value: Path | str | None, env: str, default: Path) -> Path:
    if value is not None:
        return Path(value)
    configured = os.environ.get(env)
    return Path(configured).expanduser() if configured else default


# What a curve is drawn from: the book at the close, its mark, its place in the chain.
LEDGER_POINT_FIELDS = (
    "session",
    "nav",
    "cash",
    "benchmark",
    "benchmark_close",
    "rebalance",
    "positions",
    "marks",
    "prev_hash",
    "hash",
)


def _point(record: SessionRecord) -> dict[str, Any]:
    """One record as a curve point — the record whole is ``PaperStore.record``."""
    return record.model_dump(mode="json", include=set(LEDGER_POINT_FIELDS))


class PaperStore:
    """The deployed funds and the mandate library — read fresh, written through the CLI's own calls."""

    def __init__(self, root: Path | str | None = None, mandates: Path | str | None = None) -> None:
        self.root = _root(root, PAPER_ROOT_ENV, PAPER_DIR)
        self.mandates_root = _root(mandates, MANDATES_ROOT_ENV, MANDATES_DIR)

    # -- funds

    def directory(self, name: str) -> Path:
        """One fund's directory — a name that is not a deployed fund is a 404."""
        validate_fund_name(name)
        directory = self.root / name
        if not (directory / FUND_FILE).is_file():
            raise Missing(f"no paper fund named {name!r} under {self.root}")
        return directory

    def summary(self, directory: Path) -> dict[str, Any]:
        """A fund in one row: the same facts ``aihf paper list`` prints."""
        deployed = load_deployed(directory)
        ledger = Ledger(directory)
        latest = ledger.latest()
        return {
            "name": deployed.name,
            "mandate": deployed.spec.name,
            "universe": deployed.universe,
            "cadence": deployed.spec.cadence_label,
            "capital": deployed.spec.capital,
            "created": deployed.created,
            "sessions": len(ledger.sessions()),
            "last_session": latest.session if latest is not None else None,
            "nav": latest.nav if latest is not None else None,
            "halted": ledger.halted(),
            "running": is_running(directory),
        }

    def funds(self) -> list[dict[str, Any]]:
        return [self.summary(directory) for directory in list_deployed(self.root)]

    def fund(self, name: str) -> dict[str, Any]:
        """One fund whole: its row, the mandate snapshot it was deployed with, its last record, its pending decision."""
        directory = self.directory(name)
        detail = self.summary(directory)
        latest = Ledger(directory).latest()
        detail["deployed"] = load_deployed(directory).model_dump(mode="json")
        detail["latest"] = latest.model_dump(mode="json") if latest is not None else None
        detail["pending"] = dict(latest.decision.final_weights) if latest is not None and latest.decision is not None else None
        return detail

    # -- the chain, session by session

    def ledger(self, name: str, *, since: str | None = None) -> list[dict[str, Any]]:
        """The fund's chain, oldest first — one point per recorded session.

        ``since`` keeps the sessions at or after it: an incremental sync asks
        for what it does not have yet and reads nothing it already saw. Each
        point is the record's own numbers; the record whole (the trade
        executed, the decision taken) is :meth:`record`, one session at a time.
        """
        records = Ledger(self.directory(name)).records(since=since)
        return [_point(record) for record in records]

    def record(self, name: str, session: str) -> dict[str, Any]:
        """One recorded session whole — a session the chain never recorded is a 404.

        The session is looked up among the ones the ledger lists, never built
        into a path: a string that is not on the chain reaches no file.
        """
        ledger = Ledger(self.directory(name))
        if session not in ledger.sessions():
            raise Missing(f"{name}: no recorded session {session!r}")
        return ledger.read(session).model_dump(mode="json")

    # -- mandates

    def mandates(self) -> list[dict[str, Any]]:
        """Every saved mandate, invalid ones included with the reason they do not load."""
        return [
            {
                "name": entry.path.stem,
                "path": str(entry.path),
                "spec": entry.spec.model_dump(mode="json") if entry.spec is not None else None,
                "error": entry.error,
            }
            for entry in discover_funds(self.mandates_root)
        ]

    def save_mandate(self, spec: FundSpec) -> Path:
        """Write a new mandate as ``<mandates>/<name>.yaml`` — never over an existing one."""
        validate_fund_name(spec.name)
        try:
            return save_spec(spec, self.mandates_root)
        except FileExistsError as exc:
            raise Conflict(f"a mandate named {spec.name!r} already exists under {self.mandates_root}") from exc

    # -- the write calls the CLI makes

    def deploy(self, name: str, mandate: str, universe: list[str]) -> dict[str, Any]:
        """Point a saved mandate at a universe: the same ``deploy`` that ``aihf paper create`` calls."""
        validate_fund_name(mandate)
        path = self.mandates_root / f"{mandate}.yaml"
        if not path.is_file():
            raise Missing(f"{mandate}: no saved mandate under {self.mandates_root} (see GET /api/paper/mandates)")
        try:
            deploy(name, load_spec(path), universe, root=self.root)
        except FileExistsError as exc:
            raise Conflict(str(exc)) from exc
        return self.fund(name)

    def tick(self, name: str, *, session: str | None = None, again: bool = False) -> SessionRecord:
        """Advance the fund by one session (or run the last one again) — the CLI's ``tick`` / ``redo``.

        Fetches the prices it needs (a daily fund: the closes to the session;
        a minute fund: prints taken now) and, at a rebalance, asks the analysts.
        NothingDue and FundHalted are the fund's own refusals: a 409.
        """
        directory = self.directory(name)
        deployed = load_deployed(directory)
        with FDClient() as raw:
            fd = CachedDataClient(raw, live=deployed.spec.is_intraday)
            try:
                return paper_redo(directory, fd) if again else paper_tick(directory, fd, session=session)
            except (NothingDue, FundHalted) as exc:
                raise Conflict(str(exc)) from exc

    def halt(self, name: str, reason: str) -> dict[str, Any]:
        """Set the kill switch: ticks refuse to trade until ``resume``."""
        Ledger(self.directory(name)).halt(reason)
        return self.fund(name)

    def resume(self, name: str) -> dict[str, Any]:
        """Clear the kill switch."""
        Ledger(self.directory(name)).resume()
        return self.fund(name)


def strategy_library() -> list[dict[str, Any]]:
    """The strategies shipped in ``hedge_fund/strategies/`` — what a UI offers as pods to pick from."""
    return [{"name": spec.name, "title": spec.title, "spec": spec.model_dump(mode="json")} for spec in (load_strategy(path) for path in sorted(STRATEGY_DIR.glob("*.yaml")))]


def analyst_registry() -> list[dict[str, Any]]:
    """The analysts a custom strategy may be staffed with, and what each one is allowed to do."""
    return [
        {
            "name": name,
            "approach": get_investment_approach(name),
            "horizon_days": get_horizon_days(name),
            "llm": issubclass(cls, LLMAgent),
        }
        for name, cls in ALPHA_MODEL_REGISTRY.items()
    ]
