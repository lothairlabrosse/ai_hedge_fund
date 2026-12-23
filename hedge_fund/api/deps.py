"""The one dependency the routes share: the store the app was built with."""

from __future__ import annotations

from fastapi import Request

from hedge_fund.api.store import Store


def get_store(request: Request) -> Store:
    """The store ``create_app(root=...)`` was given — one per app, so tests read their own root."""
    return request.app.state.store
