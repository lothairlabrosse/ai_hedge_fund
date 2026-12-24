"""api — the tournament over HTTP is the page the CLI prints, read as JSON.

The tests read the checkout's own research/tournament: the 2026-12-15 session
is settled. The other state the API has to tell apart — a session written
before the open, bulletin and no verdict yet — is rebuilt here from the
2026-12-23 bulletins, because that session too is settled on disk now. No
network: the API never fetches a bar, it reads the files the settlement wrote.
"""

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from hedge_fund.api.app import create_app
from hedge_fund.api.store import DEFAULT_ROOT
from hedge_fund.paper.tournament import (
    JOURNAL_FILE,
    leaderboard,
    read_audits,
    read_journal,
    render,
    render_leaderboard,
    render_trade_details,
    render_trades,
    trades_taken,
)

SETTLED = "2026-12-15"
PENDING = "2026-12-23"
ROUTES = {
    "/health",
    "/api/tournament/sessions",
    "/api/tournament/sessions/{session}",
    "/api/tournament/sessions/{session}/tickers/{ticker}",
    "/api/tournament/sessions/{session}/trades",
    "/api/tournament/journal",
    "/api/tournament/leaderboard",
}


@pytest.fixture
def client():
    return TestClient(create_app(root=DEFAULT_ROOT))


@pytest.fixture(scope="module")
def pre_open_root(tmp_path_factory):
    """The checkout's tournament with the 2026-12-23 session back before its open.

    Both sessions on disk are settled today; the routes still have to tell a
    bulletin-only session apart from a settled one. So the root is rebuilt:
    the 2026-12-15 session whole, the 2026-12-23 bulletins without their
    audits, and the journal as it stood before that evening.
    """
    root = tmp_path_factory.mktemp("tournament")
    shutil.copytree(DEFAULT_ROOT / SETTLED, root / SETTLED)
    session = root / PENDING
    session.mkdir()
    for path in (DEFAULT_ROOT / PENDING).glob("*.json"):
        if not path.name.endswith(".audit.json"):
            shutil.copy(path, session / path.name)
    lines = (DEFAULT_ROOT / JOURNAL_FILE).read_text(encoding="utf-8").splitlines()
    before = [line for line in lines if line.strip() and json.loads(line)["session"] < PENDING]
    (root / JOURNAL_FILE).write_text("\n".join(before) + "\n", encoding="utf-8")
    return root


@pytest.fixture
def pre_open(pre_open_root):
    """A client whose newest session is still only written before the open."""
    return TestClient(create_app(root=pre_open_root))


@pytest.fixture
def audits():
    return read_audits(DEFAULT_ROOT / SETTLED)


@pytest.fixture
def journal():
    return read_journal(DEFAULT_ROOT / JOURNAL_FILE)


def test_health_reads_the_checkouts_tournament(client, journal):
    sessions = sum(1 for path in DEFAULT_ROOT.iterdir() if path.is_dir())
    body = client.get("/health").json()
    assert body == {"status": "ok", "root": str(DEFAULT_ROOT), "sessions": sessions, "journal_rows": len(journal)}


def test_sessions_are_listed_newest_first_and_say_which_one_is_settled(pre_open):
    sessions = pre_open.get("/api/tournament/sessions").json()["sessions"]
    assert [session["session"] for session in sessions] == [PENDING, SETTLED]
    pending, settled = sessions
    assert pending["settled"] is False and pending["audited"] == [] and len(pending["tickers"]) == 20
    assert pending["frozen_at"] == "2026-12-22T18:48:19-05:00"
    assert settled["settled"] is True and settled["audited"] == settled["tickers"]


def test_a_settled_session_is_the_evening_page_the_cli_prints(client, audits, journal):
    body = client.get(f"/api/tournament/sessions/{SETTLED}").json()
    assert body["settled"] is True
    assert [row["ticker"] for row in body["rows"]] == [audit["ticker"] for audit in audits]
    assert all(row["settled"] for row in body["rows"])
    assert body["summary"] == {
        "traders": sum(audit["summary"]["traders"] for audit in audits),
        "armed": sum(audit["summary"]["armed"] for audit in audits),
        "traded": sum(audit["summary"]["traded"] for audit in audits),
        "right": sum(audit["summary"]["right"] for audit in audits),
        "winners": sum(audit["summary"]["winners"] for audit in audits),
        "losers": sum(audit["summary"]["losers"] for audit in audits),
        "pnl_total": round(sum(audit["summary"]["pnl_total"] for audit in audits), 4),
    }
    page = "\n\n".join(render(audit) for audit in audits) + "\n\n" + render_leaderboard(leaderboard(journal))
    assert body["page"] == page


def test_a_session_written_before_the_open_has_rows_but_no_page(pre_open):
    body = pre_open.get(f"/api/tournament/sessions/{PENDING}").json()
    assert body["settled"] is False and body["audited"] == []
    assert body["summary"] is None and body["page"] is None
    assert body["rows"] and all(row["settled"] is False and row["summary"] is None for row in body["rows"])


def test_a_settled_ticker_carries_both_the_bulletin_and_the_audit(client, audits):
    bulletin = json.loads((DEFAULT_ROOT / SETTLED / "NVDA.json").read_text(encoding="utf-8"))
    audit = next(audit for audit in audits if audit["ticker"] == "NVDA")
    body = client.get(f"/api/tournament/sessions/{SETTLED}/tickers/NVDA").json()
    assert body["settled"] is True
    assert body["bulletin"] == bulletin
    assert body["audit"]["ticker"] == "NVDA" and len(body["audit"]["traders"]) == 10
    assert body["audit"]["summary"] == audit["summary"]
    assert body["page"] == render(audit)


def test_the_twenty_third_carries_its_pre_registration_and_no_verdict_yet(pre_open):
    body = pre_open.get(f"/api/tournament/sessions/{PENDING}/tickers/nvda").json()
    assert body["ticker"] == "NVDA" and body["settled"] is False
    assert body["audit"] is None and body["page"] is None
    note = body["bulletin"]["frozen_note"]
    assert "before the 09:30 ET open on 2026-12-23" in note
    assert body["bulletin"]["frozen_at"] == "2026-12-22T18:48:15-05:00"
    assert len(body["bulletin"]["traders"]) == 10


def test_an_unknown_session_or_ticker_is_a_404(client):
    assert client.get("/api/tournament/sessions/1999-01-01").status_code == 404
    assert client.get(f"/api/tournament/sessions/{SETTLED}/tickers/ZZZZ").status_code == 404


def test_the_trades_are_the_fills_the_cli_prints(client, audits):
    for only in ("all", "justes", "gagnants"):
        taken = trades_taken(audits, only)
        body = client.get(f"/api/tournament/sessions/{SETTLED}/trades", params={"only": only}).json()
        assert body["only"] == only and body["count"] == len(taken)
        assert [trade["trader"]["id"] for trade in body["trades"]] == [item["id"] for _, item in taken]
        assert [trade["ticker"] for trade in body["trades"]] == [result["ticker"] for result, _ in taken]
        assert body["pnl_total"] == round(sum(item["pnl"] for _, item in taken), 4)
    assert client.get(f"/api/tournament/sessions/{SETTLED}/trades", params={"only": "gagnants"}).json()["count"] == 11


def test_the_trades_can_be_read_as_the_clis_own_table(client, audits):
    table = client.get(f"/api/tournament/sessions/{SETTLED}/trades", params={"format": "text"})
    assert table.status_code == 200 and table.headers["content-type"].startswith("text/plain")
    assert table.text == render_trades(audits) + "\n"
    blocks = client.get(
        f"/api/tournament/sessions/{SETTLED}/trades",
        params={"format": "text", "detail": "true", "only": "gagnants"},
    )
    assert blocks.text == render_trade_details(audits, only="gagnants") + "\n"


def test_trades_on_a_session_not_settled_yet_are_a_409(pre_open):
    response = pre_open.get(f"/api/tournament/sessions/{PENDING}/trades")
    assert response.status_code == 409
    assert "not settled yet" in response.json()["detail"]


def test_the_journal_narrows_by_session_ticker_and_family(client, journal):
    assert client.get("/api/tournament/journal").json()["count"] == len(journal)
    week = client.get("/api/tournament/journal", params={"session": SETTLED}).json()["rows"]
    assert len(week) == 200 and {row["session"] for row in week} == {SETTLED}
    nvda = client.get("/api/tournament/journal", params={"session": SETTLED, "ticker": "nvda"}).json()["rows"]
    assert len(nvda) == 10 and {row["ticker"] for row in nvda} == {"NVDA"}
    creux = client.get("/api/tournament/journal", params={"trader": "creux"}).json()["rows"]
    assert {row["trader"] for row in creux} == {"creux"}
    assert len(creux) == sum(1 for row in journal if row["trader"] == "creux")


def test_the_leaderboard_is_the_journals_ranking(client, journal):
    leaders = leaderboard(journal)
    body = client.get("/api/tournament/leaderboard").json()
    assert [entry["trader"] for entry in body["leaders"]] == [entry["trader"] for entry in leaders]
    assert [entry["total"] for entry in body["leaders"]] == [entry["total"] for entry in leaders]
    assert body["page"] == render_leaderboard(leaders)


def test_openapi_documents_every_route(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert ROUTES <= set(paths)
    assert all(set(operations) == {"get"} for operations in paths.values())


def test_an_empty_or_missing_root_answers_with_no_sessions(tmp_path):
    for root in (tmp_path, tmp_path / "nope"):
        client = TestClient(create_app(root=root))
        body = client.get("/api/tournament/sessions").json()
        assert body == {"root": str(root), "sessions": []}
        assert client.get("/health").json()["sessions"] == 0
        assert client.get(f"/api/tournament/sessions/{PENDING}").status_code == 404

    assert client.get(f"/api/tournament/sessions/{SETTLED}/tickers/no%20such").status_code == 404
