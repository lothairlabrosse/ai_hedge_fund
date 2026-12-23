"""The HTTP layer — the paper tournament, read over HTTP for a UI to draw.

    python -m hedge_fund.api          # uvicorn on 127.0.0.1:8000, docs on /docs

Nothing here decides anything. A bulletin is the frozen JSON the tournament
wrote before the open, an audit is the one the settlement wrote after the
close, the journal is one line per trader per ticker per session — the API
reads those files, under the same root the CLI reads, and hands them to a UI
already parsed, ranked and paged.

It is a reader: no route settles a session or writes a bulletin. The evening
settlement is still ``python -m hedge_fund.paper.tournament --session <date>``,
and the page the API serves is the same page that command prints.
"""
