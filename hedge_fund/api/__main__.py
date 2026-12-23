"""Entry point: ``python -m hedge_fund.api`` (or ``aihf-api``) — the tournament over HTTP."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import uvicorn

from hedge_fund.api.store import ROOT_ENV, default_root

APP = "hedge_fund.api.app:app"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="aihf-api", description="serve the paper tournament over HTTP for a UI to read")
    parser.add_argument("--root", type=Path, help=f"folder of bulletins (default: ${ROOT_ENV}, else {default_root()})")
    parser.add_argument("--host", default="127.0.0.1", help="interface to bind (default: 127.0.0.1 — local only)")
    parser.add_argument("--port", type=int, default=8000, help="port to bind (default: 8000)")
    parser.add_argument("--reload", action="store_true", help="restart the server when the code under hedge_fund/ changes")
    args = parser.parse_args(argv)

    if args.root is not None:
        os.environ[ROOT_ENV] = str(args.root.expanduser().resolve())
    uvicorn.run(APP, host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
