"""The dependencies the routes share: the stores the app was built with, and the write token."""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

from hedge_fund.api.store import Store

if TYPE_CHECKING:  # the paper stack is imported only by a write-mode server
    from hedge_fund.api.paper import PaperStore


def get_store(request: Request) -> Store:
    """The store ``create_app(root=...)`` was given — one per app, so tests read their own root."""
    return request.app.state.store


def get_paper(request: Request) -> PaperStore:
    """The paper store ``create_app(write=True)`` built — there is none otherwise."""
    return request.app.state.paper


def require_token(request: Request) -> None:
    """Refuse a write route without the bearer token the server was started with.

    ``Authorization: Bearer <token>``, compared in constant time. Missing and
    wrong answer the same 401, so one cannot be told from the other.
    """
    expected = request.app.state.token or ""
    scheme, _, given = request.headers.get("authorization", "").partition(" ")
    if not expected or scheme.lower() != "bearer" or not secrets.compare_digest(given.strip(), expected):
        raise HTTPException(
            status_code=401,
            detail="the write routes need `Authorization: Bearer <token>`: the server's --token / $HEDGE_FUND_API_TOKEN",
            headers={"WWW-Authenticate": "Bearer"},
        )
