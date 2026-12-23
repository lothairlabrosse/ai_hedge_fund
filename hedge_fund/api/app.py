"""The ASGI app — the tournament files, served over HTTP for a UI to read.

    python -m hedge_fund.api                     # uvicorn on 127.0.0.1:8000
    create_app(root=Path("research/tournament"))  # tests, or another root

The contract is on ``/openapi.json`` and the docs on ``/docs``: that is what a UI
generates its types from. Every route is a GET — the API reads what the CLI
wrote, it never settles a session or edits a bulletin.

CORS is open by default because the UI is expected to run on another origin
(a dev server on its own port); pass ``cors_origins`` to close it.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from hedge_fund.api.deps import get_store
from hedge_fund.api.routers import tournament
from hedge_fund.api.schemas import Health
from hedge_fund.api.store import ROOT_ENV, Store

API_VERSION = "1"

DESCRIPTION = "The paper tournament over HTTP: the ten families' bulletins, the evening's verdict, the journal, the leaderboard and the trades taken. Read-only — settling a session stays `python -m hedge_fund.paper.tournament --session <date>`."


def create_app(root: Path | str | None = None, *, cors_origins: list[str] | None = None) -> FastAPI:
    """The app reading the tournament under *root* — default: ``$HEDGE_FUND_TOURNAMENT_ROOT``,
    else the checkout's ``research/tournament``."""
    app = FastAPI(title="AI Hedge Fund — paper tournament", version=API_VERSION, description=DESCRIPTION)
    app.state.store = Store(root)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cors_origins) if cors_origins else ["*"],
        allow_credentials=False,
        allow_methods=["GET"],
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
