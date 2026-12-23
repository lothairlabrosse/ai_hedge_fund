"""Where the API reads the tournament from — the files on disk, nothing else.

Same layout the CLI writes and reads:

    research/tournament/<session>/<TICKER>.json         a frozen bulletin
    research/tournament/<session>/<TICKER>.audit.json   its settled audit
    research/tournament/journal.jsonl                   one line per trader

The root is ``$HEDGE_FUND_TOURNAMENT_ROOT`` when set, else ``research/tournament``
next to the package (the checkout's own folder, so the service answers from any
working directory). Files are read at every call and never cached: settle a
session while the server is up and the page is there on the next request.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from hedge_fund.paper.tournament import JOURNAL_FILE, read_audits, read_journal

ROOT_ENV = "HEDGE_FUND_TOURNAMENT_ROOT"
DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "research" / "tournament"

_SESSION = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TICKER = re.compile(r"^[A-Z0-9.\-]{1,10}$")


class Missing(LookupError):
    """A file the API was asked for that is not on disk — the route turns it into a 404."""


def default_root() -> Path:
    """``$HEDGE_FUND_TOURNAMENT_ROOT``, else the checkout's ``research/tournament``."""
    configured = os.environ.get(ROOT_ENV)
    return Path(configured).expanduser() if configured else DEFAULT_ROOT


def _ticker(ticker: str) -> str:
    """The ticker as the file names it, or a 404 — a path segment never reaches a name unchecked."""
    wanted = ticker.upper()
    if not _TICKER.match(wanted):
        raise Missing(f"{ticker}: not a ticker")
    return wanted


class Store:
    """The tournament root, read fresh on every call."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root) if root is not None else default_root()

    # -- sessions

    def sessions(self) -> list[str]:
        """Every session folder under the root, the newest first."""
        if not self.root.is_dir():
            return []
        folders = (path.name for path in self.root.iterdir() if path.is_dir() and _SESSION.match(path.name))
        return sorted(folders, reverse=True)

    def folder(self, session: str) -> Path:
        """One session's folder — a name that is not a folder under the root is a 404."""
        if session not in self.sessions():
            raise Missing(f"{session}: no such session under {self.root}")
        return self.root / session

    # -- bulletins

    def bulletins(self, session: str) -> list[dict[str, Any]]:
        """Every bulletin of the session, in file order, as frozen."""
        return [json.loads(path.read_text(encoding="utf-8")) for path in self._bulletin_paths(session)]

    def bulletin(self, session: str, ticker: str) -> dict[str, Any]:
        wanted = _ticker(ticker)
        path = self.folder(session) / f"{wanted}.json"
        if not path.exists():
            raise Missing(f"{wanted}: no bulletin in {session}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _bulletin_paths(self, session: str) -> list[Path]:
        folder = self.folder(session)
        return [path for path in sorted(folder.glob("*.json")) if not path.name.endswith(".audit.json")]

    # -- audits

    def audited(self, session: str) -> list[str]:
        """The tickers the session has been settled for — empty before the evening."""
        return sorted(path.name.split(".")[0] for path in self.folder(session).glob("*.audit.json"))

    def audits(self, session: str, ticker: str | None = None) -> list[dict[str, Any]]:
        """The settled session as ``read_audits`` reads it: the audit on disk,
        completed in memory from the bulletin's own levels, never settled again."""
        try:
            return read_audits(self.folder(session), tickers=[ticker] if ticker else None)
        except RuntimeError as exc:
            raise Missing(str(exc)) from exc

    def audit(self, session: str, ticker: str) -> dict[str, Any] | None:
        """One ticker's audit, or None while the session is not settled for it."""
        wanted = _ticker(ticker)
        if wanted not in self.audited(session):
            return None
        return self.audits(session, wanted)[0]

    # -- journal

    def journal(self) -> list[dict[str, Any]]:
        return read_journal(self.root / JOURNAL_FILE)
