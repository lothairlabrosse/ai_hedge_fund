"""Entry point: ``python -m hedge_fund.api`` (or ``aihf-api``) — the tournament over HTTP.

Read-only by default. ``--write`` mounts ``/api/paper`` as well: the paper funds
a UI may deploy, tick, halt and resume. Those routes need a token — ``--token``
or ``$HEDGE_FUND_API_TOKEN`` — and the server refuses to start with one and not
the other.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import uvicorn

from hedge_fund.api.store import ROOT_ENV, default_root
from hedge_fund.paths import MANDATES_DIR, PAPER_DIR

APP = "hedge_fund.api.app:app"
WRITE_ENV = "HEDGE_FUND_API_WRITE"
TOKEN_ENV = "HEDGE_FUND_API_TOKEN"
PAPER_ENV = "HEDGE_FUND_PAPER_ROOT"
MANDATES_ENV = "HEDGE_FUND_MANDATES_ROOT"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="aihf-api", description="serve the paper tournament over HTTP for a UI to read")
    parser.add_argument("--root", type=Path, help=f"folder of bulletins (default: ${ROOT_ENV}, else {default_root()})")
    parser.add_argument("--host", default="127.0.0.1", help="interface to bind (default: 127.0.0.1 — local only)")
    parser.add_argument("--port", type=int, default=8000, help="port to bind (default: 8000)")
    parser.add_argument("--reload", action="store_true", help="restart the server when the code under hedge_fund/ changes")
    parser.add_argument(
        "--write",
        action="store_true",
        help="also serve /api/paper: deploy, tick, halt and resume paper funds (needs a token)",
    )
    parser.add_argument(
        "--token",
        help=f"bearer token the write routes require (default: ${TOKEN_ENV})",
    )
    parser.add_argument(
        "--paper-root",
        type=Path,
        help=f"folder of deployed paper funds (default: ${PAPER_ENV}, else {PAPER_DIR})",
    )
    parser.add_argument(
        "--mandates-root",
        type=Path,
        help=f"folder of saved mandates (default: ${MANDATES_ENV}, else {MANDATES_DIR})",
    )
    args = parser.parse_args(argv)

    token = args.token or os.environ.get(TOKEN_ENV)
    if args.write and not token:
        parser.error(f"--write needs a token: pass --token or set {TOKEN_ENV}")
    if args.write:
        # A tick asks the analysts: their API keys live in .env, as they do for `aihf`.
        from hedge_fund.tui.keys import apply_credentials

        apply_credentials()
        os.environ[WRITE_ENV] = "1"
        os.environ[TOKEN_ENV] = token
    if args.root is not None:
        os.environ[ROOT_ENV] = str(args.root.expanduser().resolve())
    if args.paper_root is not None:
        os.environ[PAPER_ENV] = str(args.paper_root.expanduser().resolve())
    if args.mandates_root is not None:
        os.environ[MANDATES_ENV] = str(args.mandates_root.expanduser().resolve())
    uvicorn.run(APP, host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
