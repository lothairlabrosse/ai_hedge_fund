"""The ASGI app — the tournament files, served over HTTP for a UI to read (and,
with ``--write``, the paper funds a UI may drive).

    python -m hedge_fund.api                      # uvicorn on 127.0.0.1:8000, read-only
    python -m hedge_fund.api --write --token …    # also /api/paper: deploy, tick, halt, resume
    create_app(root=Path("research/tournament"))  # tests, or another root

The contract is on ``/openapi.json`` and the docs on ``/docs``: that is what a UI
generates its types from. The tournament routes are GET-only whatever the flags
say — the API reads what the CLI wrote, it never settles a session or edits a
bulletin. The paper routes exist only with ``write=True`` and a bearer token:
they deploy a mandate, advance a fund a session, halt it, resume it, and save a
new mandate.

CORS is open to GETs by default because the UI is expected to run on another
origin (a dev server on its own port); pass ``cors_origins`` to close it. Write
mode adds POST to the origins it allows; the token, not CORS, is what guards a
write, since a browser never sends a bearer token on its own.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from hedge_fund.api.deps import get_store
from hedge_fund.api.routers import tournament
from hedge_fund.api.schemas import Health
from hedge_fund.api.store import ROOT_ENV, Store

API_VERSION = "1"
WRITE_ENV = "HEDGE_FUND_API_WRITE"
TOKEN_ENV = "HEDGE_FUND_API_TOKEN"

DESCRIPTION = "The paper tournament over HTTP: the ten families' bulletins, the evening's verdict, the journal, the leaderboard and the trades taken. Read-only: settling a session stays `python -m hedge_fund.paper.tournament --session <date>`. Started with `--write`, it also serves `/api/paper` — the paper funds, behind a bearer token."


def _flag(value: str | None) -> bool:
    """An env var read as a boolean: ``1``, ``true``, ``yes`` or ``on``."""
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def create_app(
    root: Path | str | None = None,
    *,
    cors_origins: list[str] | None = None,
    write: bool | None = None,
    token: str | None = None,
    paper_root: Path | str | None = None,
    mandates_root: Path | str | None = None,
) -> FastAPI:
    """The app reading the tournament under *root* — default: ``$HEDGE_FUND_TOURNAMENT_ROOT``,
    else the checkout's ``research/tournament``.

    ``write=True`` (or ``$HEDGE_FUND_API_WRITE``) mounts ``/api/paper``: the
    paper funds, deployed and advanced. Those routes demand
    ``Authorization: Bearer <token>`` — *token*, else ``$HEDGE_FUND_API_TOKEN``
    — and read ``$HEDGE_FUND_PAPER_ROOT`` / ``$HEDGE_FUND_MANDATES_ROOT`` unless
    *paper_root* / *mandates_root* say otherwise.
    """
    write = _flag(os.environ.get(WRITE_ENV)) if write is None else write
    token = token if token is not None else os.environ.get(TOKEN_ENV)
    if write and not token:
        raise ValueError(f"write mode needs a token: pass token=... or set ${TOKEN_ENV}")

    app = FastAPI(title="AI Hedge Fund — paper tournament", version=API_VERSION, description=DESCRIPTION)
    app.state.store = Store(root)
    app.state.token = token
    app.state.paper = None
    if write:
        # Imported here: a read-only server never pays to load the paper stack.
        from hedge_fund.api.paper import PaperStore
        from hedge_fund.api.routers import paper

        app.state.paper = PaperStore(paper_root, mandates_root)
        app.include_router(paper.router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cors_origins) if cors_origins else ["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST"] if write else ["GET"],
        allow_headers=["*"],
    )
    app.include_router(tournament.router)

    @app.get("/health", tags=["meta"], response_model=Health)
    def health(store: Store = Depends(get_store)) -> Health:
        """The server is up, and the root it reads is there."""
        return Health(
            status="ok",
            root=str(store.root),
            sessions=len(store.sessions()),
            journal_rows=len(store.journal()),
        )

    return app


app = create_app()

__all__ = ["API_VERSION", "app", "create_app", "ROOT_ENV"]
