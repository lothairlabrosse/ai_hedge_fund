"""api — the paper funds over HTTP: the write routes, and the token that guards them.

Every test runs against a tmp paper root and a tmp mandates root — never the
real ``~/.hedge-fund`` — so a test can deploy, tick and halt at will. The tick
itself is the CLI's ``tick``/``redo``, which fetches prices: the tests replace
it with a stub that appends a record to the same ledger, and check that what
the API answers is what the CLI would have left on disk.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hedge_fund.api.app import create_app, TOKEN_ENV, WRITE_ENV
from hedge_fund.api.paper import analyst_registry, STRATEGY_DIR
from hedge_fund.api.store import DEFAULT_ROOT
from hedge_fund.fund import load_spec
from hedge_fund.paper import Ledger, load_deployed, NothingDue
from hedge_fund.paths import EXAMPLE_MANDATE
from hedge_fund.pipeline import FundHalted, SessionRecord
from hedge_fund.signals import ALPHA_MODEL_REGISTRY, LLMAgent, get_horizon_days, get_investment_approach

TOKEN = "s3cret-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MANDATE = "example-fund"
SESSION = "2026-12-18"


def _spec() -> dict:
    """The example mandate as the request body a UI would post."""
    return load_spec(EXAMPLE_MANDATE).model_dump(mode="json")


@pytest.fixture
def roots(tmp_path):
    return tmp_path / "paper", tmp_path / "mandates"


@pytest.fixture
def client(roots):
    paper_root, mandates_root = roots
    app = create_app(root=DEFAULT_ROOT, write=True, token=TOKEN, paper_root=paper_root, mandates_root=mandates_root)
    return TestClient(app)


@pytest.fixture
def deployed(client):
    """A mandate saved through the API and one fund deployed from it, the way a UI would do both."""
    saved = client.post("/api/paper/mandates", json=_spec(), headers=AUTH)
    assert saved.status_code == 201
    response = client.post(
        "/api/paper/funds",
        json={"name": "alpha", "mandate": MANDATE, "universe": ["AAPL", "MSFT"]},
        headers=AUTH,
    )
    assert response.status_code == 201
    return client


# ---------------------------------------------------------------------------
# the gate: no route without --write, no write without the token


def test_the_default_app_serves_no_paper_route_at_all():
    read_only = TestClient(create_app(root=DEFAULT_ROOT))
    assert read_only.get("/api/paper/funds").status_code == 404
    assert read_only.post("/api/paper/funds", json={}).status_code == 404
    assert "/api/paper/funds" not in read_only.get("/openapi.json").json()["paths"]


def test_write_mode_without_a_token_refuses_to_build(monkeypatch):
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    monkeypatch.delenv(WRITE_ENV, raising=False)
    with pytest.raises(ValueError, match=TOKEN_ENV):
        create_app(write=True)
    assert create_app(write=False) is not None  # and read-only never asks for one


def test_a_paper_route_without_the_bearer_token_is_401(client):
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}, {"Authorization": "Basic x"}):
        response = client.get("/api/paper/funds", headers=headers)
        assert response.status_code == 401, headers
        assert response.headers["www-authenticate"] == "Bearer"
    assert client.get("/api/paper/funds", headers=AUTH).json() == {"root": str(client.app.state.paper.root), "funds": []}


def test_write_mode_leaves_the_tournament_where_it_was(client):
    assert client.get("/api/tournament/sessions").status_code == 200
    assert client.post("/api/tournament/sessions", headers=AUTH).status_code == 405
    assert client.post("/api/tournament/journal", json={}, headers=AUTH).status_code == 405
    paths = client.get("/openapi.json").json()["paths"]
    assert {
        "/api/paper/funds",
        "/api/paper/funds/{name}",
        "/api/paper/funds/{name}/ledger",
        "/api/paper/funds/{name}/ledger/{session}",
        "/api/paper/mandates",
        "/api/paper/strategies",
        "/api/paper/analysts",
    } <= set(paths)


# ---------------------------------------------------------------------------
# mandates: the strategy files a fund is deployed from


def test_saving_a_mandate_writes_the_yaml_the_cli_loads(client, roots):
    _, mandates_root = roots
    body = _spec()
    response = client.post("/api/paper/mandates", json=body, headers=AUTH)
    assert response.status_code == 201
    saved = Path(response.json()["path"])
    assert saved == mandates_root / f"{MANDATE}.yaml"
    assert load_spec(saved).name == MANDATE
    assert client.post("/api/paper/mandates", json=body, headers=AUTH).status_code == 409  # never over one
    listed = client.get("/api/paper/mandates", headers=AUTH).json()
    assert [entry["name"] for entry in listed["mandates"]] == [MANDATE]
    assert listed["mandates"][0]["error"] is None


def test_a_mandate_name_that_is_a_path_is_refused(client):
    body = {**_spec(), "name": "../escape"}
    assert client.post("/api/paper/mandates", json=body, headers=AUTH).status_code == 422
    assert client.post("/api/paper/mandates", json={"name": "x"}, headers=AUTH).status_code == 422  # not a mandate


def test_mandates_on_disk_that_do_not_load_are_listed_with_their_error(client, roots):
    _, mandates_root = roots
    mandates_root.mkdir(parents=True)
    (mandates_root / "broken.yaml").write_text("name: broken\nstrategies: []\n")
    entry = client.get("/api/paper/mandates", headers=AUTH).json()["mandates"][0]
    assert entry["name"] == "broken" and entry["spec"] is None and entry["error"]


# ---------------------------------------------------------------------------
# deploying: a mandate pointed at a universe


def test_deploying_writes_the_fund_directory_the_cli_reads(deployed, roots):
    paper_root, _ = roots
    directory = paper_root / "alpha"
    deployed_fund = load_deployed(directory)
    assert (deployed_fund.name, deployed_fund.spec.name) == ("alpha", MANDATE)
    assert deployed_fund.universe == ["AAPL", "MSFT"]
    assert (directory / "ledger").is_dir() and (directory / "broker.json").is_file()
    listed = deployed.get("/api/paper/funds", headers=AUTH).json()["funds"]
    assert listed == [
        {
            "name": "alpha",
            "mandate": MANDATE,
            "universe": ["AAPL", "MSFT"],
            "cadence": "weekly",
            "capital": 100_000.0,
            "created": deployed_fund.created,
            "sessions": 0,
            "last_session": None,
            "nav": None,
            "halted": None,
            "running": False,
        }
    ]


def test_reading_one_fund_gives_the_mandate_it_was_deployed_with(deployed):
    body = deployed.get("/api/paper/funds/alpha", headers=AUTH).json()
    assert body["deployed"]["universe"] == ["AAPL", "MSFT"]
    assert body["deployed"]["spec"]["name"] == MANDATE
    assert body["latest"] is None and body["pending"] is None


def test_deploy_refuses_a_taken_name_an_unknown_mandate_and_a_bad_universe(deployed):
    body = {"name": "alpha", "mandate": MANDATE, "universe": ["AAPL"]}
    assert deployed.post("/api/paper/funds", json=body, headers=AUTH).status_code == 409
    unknown = {**body, "name": "beta", "mandate": "nope"}
    assert deployed.post("/api/paper/funds", json=unknown, headers=AUTH).status_code == 404
    escape = {**body, "name": "beta", "mandate": "../mandates/example"}
    assert deployed.post("/api/paper/funds", json=escape, headers=AUTH).status_code == 422
    empty = {**body, "name": "beta", "universe": []}
    assert deployed.post("/api/paper/funds", json=empty, headers=AUTH).status_code == 422
    bad_name = {**body, "name": "../beta"}
    assert deployed.post("/api/paper/funds", json=bad_name, headers=AUTH).status_code == 422
    typo = {**body, "name": "beta", "univers": ["AAPL"]}
    assert deployed.post("/api/paper/funds", json=typo, headers=AUTH).status_code == 422  # extra="forbid"


def test_an_unknown_fund_is_404_and_a_path_shaped_name_is_422(client):
    assert client.get("/api/paper/funds/nope", headers=AUTH).status_code == 404
    assert client.post("/api/paper/funds/nope/tick", headers=AUTH).status_code == 404
    assert client.post("/api/paper/funds/nope/halt", json={"reason": "x"}, headers=AUTH).status_code == 404
    assert client.post("/api/paper/funds/nope/resume", headers=AUTH).status_code == 404
    assert client.get("/api/paper/funds/..%2Fetc", headers=AUTH).status_code == 404  # never a fund, never a path
    assert client.get("/api/paper/funds/.hidden", headers=AUTH).status_code == 422  # not a name a fund can have


# ---------------------------------------------------------------------------
# ticking: the CLI's tick and redo, with the fetch replaced


def _append(directory: Path, session: str = SESSION, nav: float = 100_000.0) -> SessionRecord:
    """The record `advance` would write: chained to the last one, hashed as the ledger demands."""
    ledger = Ledger(directory)
    latest = ledger.latest()
    record = SessionRecord(
        fund="alpha",
        session=session,
        universe=["AAPL", "MSFT"],
        nav=nav,
        cash=nav,
        positions={},
        marks={},
        benchmark="SPY",
        benchmark_close=600.0,
        rebalance=True,
        code_version="test",
        mandate_hash="deadbeef",
        prev_hash=latest.hash if latest is not None else None,
    )
    record.hash = record.compute_hash()
    ledger.append(record)
    return record


@pytest.fixture
def stub_tick(monkeypatch, roots):
    """Replace the network fetch and the tick itself — nothing leaves the machine."""
    from hedge_fund.api import paper as paper_module

    calls: dict = {}

    class Raw:
        def __enter__(self):
            return object()

        def __exit__(self, *exc):
            return False

    def fake_tick(directory, fd, session=None):
        if calls.get("raise") is not None:
            raise calls["raise"]
        calls["tick"] = {"directory": Path(directory), "fd": fd, "session": session}
        return _append(Path(directory), session or SESSION, calls.get("nav", 100_000.0))

    def fake_redo(directory, fd):
        if calls.get("raise") is not None:
            raise calls["raise"]
        calls["redo"] = {"directory": Path(directory), "fd": fd}
        return Ledger(Path(directory)).latest()

    monkeypatch.setattr(paper_module, "FDClient", Raw)
    monkeypatch.setattr(paper_module, "CachedDataClient", lambda raw, live=False: raw)
    monkeypatch.setattr(paper_module, "paper_tick", fake_tick)
    monkeypatch.setattr(paper_module, "paper_redo", fake_redo)
    return calls


def test_tick_records_a_session_and_the_fund_shows_it(deployed, stub_tick):
    response = deployed.post("/api/paper/funds/alpha/tick", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["record"]["session"] == SESSION and body["record"]["nav"] == 100_000.0
    assert body["fund"]["sessions"] == 1 and body["fund"]["last_session"] == SESSION
    assert body["fund"]["nav"] == 100_000.0
    detail = deployed.get("/api/paper/funds/alpha", headers=AUTH).json()
    assert detail["latest"]["session"] == SESSION and detail["pending"] is None
    assert stub_tick["tick"]["session"] is None
    assert stub_tick["tick"]["directory"] == deployed.app.state.paper.root / "alpha"


def test_tick_takes_an_explicit_session_and_again_runs_the_last_one(deployed, stub_tick):
    first = deployed.post("/api/paper/funds/alpha/tick", json={"session": SESSION}, headers=AUTH)
    assert first.status_code == 200 and stub_tick["tick"]["session"] == SESSION
    again = deployed.post("/api/paper/funds/alpha/tick", json={"again": True}, headers=AUTH)
    assert again.status_code == 200 and again.json()["record"]["session"] == SESSION
    assert stub_tick["redo"]["directory"].name == "alpha"
    assert deployed.post("/api/paper/funds/alpha/tick", json={"sessoin": SESSION}, headers=AUTH).status_code == 422


def test_a_fund_with_nothing_due_is_409(deployed, stub_tick):
    stub_tick["raise"] = NothingDue("alpha: no completed SPY session after 2026-12-11; next 2026-12-21 close")
    response = deployed.post("/api/paper/funds/alpha/tick", headers=AUTH)
    assert response.status_code == 409 and "no completed SPY session" in response.json()["detail"]
    assert deployed.get("/api/paper/funds/alpha", headers=AUTH).json()["sessions"] == 0


def test_a_halted_fund_refuses_a_tick_until_resumed(deployed, stub_tick):
    halted = deployed.post("/api/paper/funds/alpha/halt", json={"reason": "manual stop"}, headers=AUTH)
    assert halted.status_code == 200 and halted.json()["halted"] == "manual stop"
    assert deployed.get("/api/paper/funds/alpha", headers=AUTH).json()["halted"] == "manual stop"
    stub_tick["raise"] = FundHalted("alpha is halted: manual stop")
    refused = deployed.post("/api/paper/funds/alpha/tick", headers=AUTH)
    assert refused.status_code == 409 and "halted" in refused.json()["detail"]
    resumed = deployed.post("/api/paper/funds/alpha/resume", headers=AUTH)
    assert resumed.status_code == 200 and resumed.json()["halted"] is None
    assert deployed.post("/api/paper/funds/alpha/halt", json={"reason": ""}, headers=AUTH).status_code == 422


def test_a_session_that_is_not_the_next_one_is_422(deployed, stub_tick):
    stub_tick["raise"] = ValueError("alpha: session 2026-01-02 is not the next unrecorded session (2026-12-18)")
    response = deployed.post("/api/paper/funds/alpha/tick", json={"session": "2026-01-02"}, headers=AUTH)
    assert response.status_code == 422 and "next unrecorded session" in response.json()["detail"]


# ---------------------------------------------------------------------------
# the ledger: the history a curve is drawn from


def test_an_empty_chain_answers_no_point(deployed):
    body = deployed.get("/api/paper/funds/alpha/ledger", headers=AUTH).json()
    assert body == {"name": "alpha", "count": 0, "points": []}


def test_the_ledger_is_the_chain_oldest_first(deployed):
    directory = deployed.app.state.paper.root / "alpha"
    first = _append(directory, "2026-12-01", 100_000.0)
    second = _append(directory, "2026-12-02", 101_000.0)
    _append(directory, "2026-12-03", 99_500.0)
    body = deployed.get("/api/paper/funds/alpha/ledger", headers=AUTH).json()
    assert body["count"] == 3
    assert [point["session"] for point in body["points"]] == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert [point["nav"] for point in body["points"]] == [100_000.0, 101_000.0, 99_500.0]
    assert body["points"][0] == {
        "session": "2026-12-01",
        "nav": 100_000.0,
        "cash": 100_000.0,
        "benchmark": "SPY",
        "benchmark_close": 600.0,
        "rebalance": True,
        "positions": {},
        "marks": {},
        "prev_hash": None,
        "hash": first.hash,
    }
    assert body["points"][1]["prev_hash"] == first.hash and body["points"][1]["hash"] == second.hash


def test_since_answers_only_what_a_sync_does_not_have_yet(deployed):
    directory = deployed.app.state.paper.root / "alpha"
    for session, nav in (("2026-12-01", 100_000.0), ("2026-12-02", 101_000.0), ("2026-12-03", 99_500.0)):
        _append(directory, session, nav)
    body = deployed.get("/api/paper/funds/alpha/ledger?since=2026-12-02", headers=AUTH).json()
    assert [point["session"] for point in body["points"]] == ["2026-12-02", "2026-12-03"]  # since is inclusive
    assert body["count"] == 2
    later = deployed.get("/api/paper/funds/alpha/ledger?since=2026-12-04", headers=AUTH).json()
    assert later == {"name": "alpha", "count": 0, "points": []}


def test_one_session_is_answered_whole(deployed):
    directory = deployed.app.state.paper.root / "alpha"
    record = _append(directory, SESSION, 100_000.0)
    body = deployed.get(f"/api/paper/funds/alpha/ledger/{SESSION}", headers=AUTH).json()
    assert (body["name"], body["session"]) == ("alpha", SESSION)
    assert body["record"]["hash"] == record.hash and body["record"]["universe"] == ["AAPL", "MSFT"]
    # the record whole: the fields a curve point leaves out are here
    assert {"executed", "decision", "code_version", "mandate_hash", "marks", "positions"} <= set(body["record"])
    assert body["record"]["executed"] is None and body["record"]["decision"] is None  # nothing traded yet


def test_a_minute_funds_bars_keep_their_place_on_the_chain(deployed):
    directory = deployed.app.state.paper.root / "alpha"
    _append(directory, "2026-12-18T09:30:00", 100_000.0)
    _append(directory, "2026-12-18T09:35:00", 100_200.0)
    body = deployed.get("/api/paper/funds/alpha/ledger", headers=AUTH).json()
    assert [point["session"] for point in body["points"]] == ["2026-12-18T09:30:00", "2026-12-18T09:35:00"]
    whole = deployed.get("/api/paper/funds/alpha/ledger/2026-12-18T09:35:00", headers=AUTH).json()
    assert whole["record"]["session"] == "2026-12-18T09:35:00" and whole["record"]["nav"] == 100_200.0


def test_a_session_the_chain_never_recorded_is_404(deployed):
    assert deployed.get(f"/api/paper/funds/alpha/ledger/{SESSION}", headers=AUTH).status_code == 404
    assert deployed.get("/api/paper/funds/alpha/ledger/not-a-session", headers=AUTH).status_code == 404
    assert deployed.get("/api/paper/funds/nope/ledger", headers=AUTH).status_code == 404
    assert deployed.get(f"/api/paper/funds/nope/ledger/{SESSION}", headers=AUTH).status_code == 404


def test_the_ledger_routes_need_the_bearer_token(client):
    for path in ("/api/paper/funds/alpha/ledger", f"/api/paper/funds/alpha/ledger/{SESSION}"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401


# ---------------------------------------------------------------------------
# the palette a mandate is composed from


def test_the_strategy_library_is_the_shipped_one(client):
    body = client.get("/api/paper/strategies", headers=AUTH).json()
    assert [entry["name"] for entry in body["strategies"]] == sorted(path.stem for path in STRATEGY_DIR.glob("*.yaml"))
    assert all(entry["title"] and entry["spec"]["models"] for entry in body["strategies"])


def test_the_analysts_are_the_registry_the_builder_offers(client):
    body = client.get("/api/paper/analysts", headers=AUTH).json()
    assert [entry["name"] for entry in body["analysts"]] == list(ALPHA_MODEL_REGISTRY)
    for entry in body["analysts"]:
        assert entry["approach"] == get_investment_approach(entry["name"])
        assert entry["horizon_days"] == get_horizon_days(entry["name"])
        assert entry["llm"] is issubclass(ALPHA_MODEL_REGISTRY[entry["name"]], LLMAgent)
    assert body["analysts"] == analyst_registry()
