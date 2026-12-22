"""frozen allocation tests — the file under research/portfolio/ is the fixture."""

import copy
from pathlib import Path

import pytest

from hedge_fund.portfolio.frozen import check, load, value

ALLOC_PATH = Path(__file__).resolve().parents[2] / "research" / "portfolio" / "2026-12-15.json"


@pytest.fixture()
def alloc():
    return copy.deepcopy(load(ALLOC_PATH))


def _failed(alloc):
    return {c.name for c in check(alloc) if not c.ok}


def test_the_frozen_file_passes_every_check(alloc):
    assert [c.name for c in check(alloc) if not c.ok] == []


def test_fractional_share_is_rejected(alloc):
    p = alloc["positions"][0]
    p["shares"] = 12.5
    p["amount"] = round(12.5 * p["ref_price"], 2)
    alloc["totals"]["invested_usd"] = round(sum(x["amount"] for x in alloc["positions"]), 2)
    assert "whole shares" in _failed(alloc)


def test_a_weight_above_the_band_is_rejected(alloc):
    p = alloc["positions"][0]
    p["shares"] = 30  # ~37 % of the capital, above the 20 % cap
    p["amount"] = round(30 * p["ref_price"], 2)
    alloc["totals"]["invested_usd"] = round(sum(x["amount"] for x in alloc["positions"]), 2)
    assert "weights in [10.0, 20.0] %" in _failed(alloc)


def test_ten_lines_are_rejected(alloc):
    extra = []
    for i, p in enumerate(list(alloc["positions"])[:4]):
        q = dict(p, ticker=f"X{i}")
        extra.append(q)
    alloc["positions"] = alloc["positions"] + extra
    assert any(name.startswith("lines in") for name in _failed(alloc))


def test_cash_that_does_not_complete_the_capital_is_rejected(alloc):
    alloc["cash_usd"] = 500.0
    assert "invested + cash = capital" in _failed(alloc)


def test_duplicate_ticker_is_rejected(alloc):
    alloc["positions"][1]["ticker"] = alloc["positions"][0]["ticker"]
    assert "tickers unique" in _failed(alloc)


def test_value_at_the_reference_prices_is_flat(alloc):
    prices = {p["ticker"]: p["ref_price"] for p in alloc["positions"]}
    out = value(alloc, prices)
    assert out["total_usd"] == pytest.approx(alloc["capital_usd"], abs=0.01)
    assert out["return_pct"] == pytest.approx(0.0, abs=1e-9)
    assert all(r["pnl_usd"] == 0 for r in out["positions"])


def test_value_moves_with_the_price(alloc):
    prices = {p["ticker"]: p["ref_price"] for p in alloc["positions"]}
    nvda = next(p for p in alloc["positions"] if p["ticker"] == "NVDA")
    prices["NVDA"] = nvda["ref_price"] * 1.10
    out = value(alloc, prices)
    row = next(r for r in out["positions"] if r["ticker"] == "NVDA")
    assert row["pnl_pct"] == pytest.approx(10.0, abs=1e-6)
    assert out["total_usd"] == pytest.approx(alloc["capital_usd"] + nvda["shares"] * nvda["ref_price"] * 0.10, abs=0.01)
