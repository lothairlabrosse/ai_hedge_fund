"""plan_audit — the tape settles the plan, and the pessimistic reading wins.

Every fixture here is a hand-built tape, so the expected P&L is arithmetic
anyone can redo on paper. The cases that matter are the ones that flatter a
plan: a gap through the stop, a bar that spans both the stop and the target,
a stop order that opens beyond its trigger.
"""

import json
from datetime import datetime

import pandas as pd
import pytest

from hedge_fund.brokers.costs import TradingCosts
from hedge_fund.data.sessions import NEW_YORK
from hedge_fund.paper.plan_audit import (
    append_journal,
    assert_settled,
    audit,
    auto_levels,
    journal_stats,
    Leg,
    official_facts,
    replay,
    session_bars,
)

FREE = TradingCosts(spread_bps=0, commission_per_share=0, impact_coefficient=0, min_trade_pct=0)
DESK = TradingCosts()


def tape(rows, start="2026-12-14 09:30"):
    """One row per minute: (open, high, low, close)."""
    frame = pd.DataFrame(rows, columns=["open", "high", "low", "close"])
    frame["volume"] = 1_000
    frame["start"] = pd.date_range(start, periods=len(rows), freq="1min", tz=NEW_YORK)
    return frame[["start", "open", "high", "low", "close", "volume"]]


def leg(**overrides):
    base = dict(id="A", order_type="limit", qty=2, entry=124.16, stop=120.78, target=127.53,
                cancel_if_open_at_or_below=120.78)
    return Leg(**{**base, **overrides})


def test_a_limit_buy_fills_on_the_first_touch_and_leaves_at_the_target():
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),  # does not reach the entry
        (124.80, 125.00, 124.00, 124.50),  # touches it: filled at the limit, not at the open
        (124.60, 128.00, 124.40, 127.80),  # runs through the target
    ])
    outcome = replay(leg(), bars, DESK, account_usd=1000.0)
    assert outcome.status == "target"
    assert outcome.fill == 124.16
    assert outcome.fill_time == "09:31"
    assert outcome.exit == 127.53
    assert outcome.exit_time == "09:32"
    assert outcome.bars_held == 2


def test_the_fill_bar_that_also_trades_through_the_stop_is_a_stop_out():
    """Half a bar cannot say which came first. The plan pays the worst case."""
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 124.90, 120.00, 120.50),  # fills at 124.16 and stops at 120.78 in one minute
    ])
    outcome = replay(leg(), bars, DESK, account_usd=1000.0)
    assert outcome.status == "stopped"
    assert outcome.exit == 120.78
    assert outcome.fill_time == outcome.exit_time == "09:31"
    assert outcome.bars_held == 1


def test_a_gap_open_below_the_stop_cancels_the_plan():
    """The bug that made a naive backtest look like an edge: a gap through the
    stop is not a stop-out, it is a plan that never traded."""
    bars = tape([
        (120.00, 120.50, 119.00, 119.50),
        (119.50, 121.00, 119.00, 120.80),
    ])
    outcome = replay(leg(), bars, DESK, account_usd=1000.0)
    assert outcome.status == "cancelled"
    assert outcome.fill is None
    assert outcome.pnl == 0.0
    assert "gap through the plan" in outcome.note


def test_a_plan_never_touched_is_not_triggered():
    bars = tape([
        (128.00, 128.50, 124.30, 127.00),
        (127.00, 129.00, 124.40, 128.00),
    ])
    outcome = replay(leg(), bars, DESK, account_usd=1000.0)
    assert outcome.status == "not_triggered"
    assert outcome.fill is None and outcome.pnl == 0.0


def test_a_stop_leg_that_gaps_through_its_trigger_cancels_when_the_plan_says_no_chasing():
    breakout = leg(id="B", order_type="stop", entry=129.56, stop=125.50, target=137.66,
                   cancel_if_open_at_or_below=None, cancel_if_open_at_or_above=129.56)
    bars = tape([
        (130.50, 131.00, 130.00, 130.80),  # opens through the trigger: the setup was never measured
        (130.80, 138.00, 130.50, 137.90),
    ])
    outcome = replay(breakout, bars, DESK, account_usd=1000.0)
    assert outcome.status == "cancelled"
    assert outcome.fill is None


def test_a_stop_leg_without_the_no_chasing_rule_fills_at_the_open_not_the_trigger():
    """A stop order is a market order once touched — never at the trigger price."""
    breakout = leg(id="B", order_type="stop", entry=129.56, stop=125.50, target=137.66,
                   cancel_if_open_at_or_below=None, cancel_if_open_at_or_above=None)
    bars = tape([
        (130.50, 131.00, 130.00, 130.80),
        (130.80, 132.00, 130.50, 131.50),
        (131.50, 138.00, 131.00, 137.90),
    ])
    outcome = replay(breakout, bars, DESK, account_usd=1000.0)
    assert outcome.fill == 130.50
    assert outcome.status == "target"
    assert outcome.exit == 137.66


def test_a_session_that_touches_neither_level_settles_at_the_close():
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 124.90, 124.00, 124.40),
        (124.40, 126.50, 124.20, 126.00),
    ])
    outcome = replay(leg(), bars, DESK, account_usd=1000.0)
    assert outcome.status == "closed"
    assert outcome.exit == 126.00
    assert outcome.exit_time == "09:32"
    # 2 shares x (126.00 x 0.9995 - 124.16 x 1.0005), minus 2 sides x 2 shares x 0.005
    assert outcome.pnl == pytest.approx(2 * (126.00 * 0.9995 - 124.16 * 1.0005) - 4 * 0.005, abs=1e-4)


def test_costs_are_the_half_spread_both_ways_plus_both_commissions():
    bars = tape([
        (125.00, 125.20, 124.00, 124.50),
        (124.50, 128.00, 124.40, 127.80),
    ])
    free = replay(leg(), bars, FREE, account_usd=1000.0)
    desk = replay(leg(), bars, DESK, account_usd=1000.0)
    assert free.pnl == pytest.approx(2 * (127.53 - 124.16), abs=1e-6)
    assert desk.pnl == pytest.approx(2 * (127.53 * 0.9995 - 124.16 * 1.0005) - 4 * 0.005, abs=1e-4)
    assert desk.pnl < free.pnl


def raw(**overrides):
    base = dict(id="A", order_type="limit", qty=2, entry=124.16, stop=120.78, target=127.53,
                cancel_if_open_at_or_below=120.78, expected_trigger_pct=45.8)
    return {**base, **overrides}


def plan(*legs, account=1000.0):
    return {
        "ticker": "NVDA", "session": "2026-12-14", "account_usd": account,
        "reference": {"prior_close": 127.53, "atr14": 6.75, "atr_pct": round(6.75 / 127.53, 6)},
        "legs": list(legs),
    }


def test_one_position_per_session_the_earliest_fill_is_executed_and_the_other_shadowed():
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 124.90, 124.00, 124.40),  # A fills 09:31
        (124.40, 124.50, 122.00, 122.50),  # V2 fills 09:32, too late for a second position
        (122.50, 128.00, 122.40, 127.90),  # both reach their target
    ])
    result = audit(plan(raw(), raw(id="V2", qty=1, entry=122.47, stop=117.41)), bars)
    roles = {item["id"]: item["role"] for item in result["outcomes"]}
    assert roles == {"A": "executed", "V2": "shadowed"}
    assert result["decision"]["executed"] == "A"
    assert result["decision"]["pnl"] == pytest.approx(2 * (127.53 * 0.9995 - 124.16 * 1.0005) - 4 * 0.005, abs=1e-4)
    assert result["decision"]["shadow_pnl"] == pytest.approx(127.53 * 0.9995 - 122.47 * 1.0005 - 2 * 0.005, abs=1e-3)
    assert result["decision"]["control_pnl"] == 0.0


def test_a_refuted_leg_is_measured_as_a_control_never_as_a_position():
    bars = tape([
        (128.50, 129.00, 128.00, 128.80),  # below the breakout trigger
        (128.80, 130.00, 128.50, 129.80),  # triggers: filled at 129.56
        (129.80, 138.00, 129.50, 137.90),  # runs to the target
    ])
    breakout = raw(id="B", order_type="stop", entry=129.56, stop=125.50, target=137.66,
                   cancel_if_open_at_or_below=None, cancel_if_open_at_or_above=129.56, live=False,
                   expected_trigger_pct=63.2)
    result = audit(plan(breakout), bars)
    assert result["decision"]["executed"] is None
    assert result["decision"]["status"] == "cash"
    assert result["decision"]["pnl"] == 0.0
    assert result["outcomes"][0]["role"] == "control"
    assert result["decision"]["control_pnl"] > 0
    assert result["calibration"]["triggered"] == 0
    assert result["calibration"]["brier"] == pytest.approx(0.632 ** 2, abs=1e-4)


def test_the_benchmark_is_buying_the_open_and_selling_the_close():
    bars = tape([(126.00, 126.10, 125.00, 125.50), (125.50, 126.00, 124.00, 124.50)])
    result = audit(plan(raw(), raw(id="V2", qty=1, entry=122.47, stop=117.41)), bars)
    hold = result["benchmarks"]["hold_open_to_close"]
    assert hold["qty"] == 2
    assert hold["entry"] == 126.00 and hold["exit"] == 124.50
    assert hold["pnl"] == pytest.approx(2 * (124.50 * 0.9995 - 126.00 * 1.0005) - 4 * 0.005, abs=1e-6)
    assert result["decision"]["vs_hold_open"] == pytest.approx(result["decision"]["pnl"] - hold["pnl"], abs=1e-6)


def test_the_journal_appends_one_line_per_session_and_scores_it(tmp_path):
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 125.00, 124.00, 124.50),
        (124.60, 128.00, 124.40, 127.80),
    ])
    journal = tmp_path / "journal.jsonl"
    result = audit(plan(raw()), bars)
    append_journal(journal, result)
    append_journal(journal, result)
    assert len(journal.read_text(encoding="utf-8").splitlines()) == 2
    stats = journal_stats(journal)
    assert stats["sessions"] == 2 and stats["sessions_traded"] == 2
    assert stats["trigger_rate_pct"] == 100.0
    assert stats["brier"] == pytest.approx((1 - 0.458) ** 2, abs=1e-4)
    assert stats["pnl_total"] == pytest.approx(2 * result["decision"]["pnl"], abs=1e-4)
    assert json.loads(journal.read_text(encoding="utf-8").splitlines()[0])["session"] == "2026-12-14"


def test_auto_levels_land_on_the_published_cents():
    days = 30
    frame = pd.DataFrame({
        "open": [127.53] * days, "high": [130.905] * days,
        "low": [124.155] * days, "close": [127.53] * days, "volume": [1e6] * days,
    })
    frame["start"] = pd.date_range("2026-11-01", periods=days, freq="B", tz=NEW_YORK)
    built = auto_levels(frame, "2026-12-14", capital=1000.0, risk_pct=1.0)
    family = {item["id"]: item for item in built["legs"]}
    assert built["reference"]["atr14"] == 6.75
    assert family["A"]["entry"] == 124.16 and family["A"]["stop"] == 120.78
    assert family["A"]["target"] == 127.53 and family["A"]["qty"] == 2
    assert family["V2"]["entry"] == 122.47 and family["V2"]["stop"] == 117.41
    assert family["B"]["entry"] == 129.56 and family["B"]["target"] == 137.66
    assert family["B"]["live"] is False


def test_the_official_daily_print_settles_the_open_and_the_close():
    """The minute series starts after the auction and stops before the close;
    only the daily print can gate an entry or settle a close."""
    bars = tape([(125.75, 125.80, 124.00, 124.50), (124.50, 126.00, 124.40, 125.90)])
    official = {"open": 125.35, "high": 126.00, "low": 123.90, "close": 127.53, "volume": 10}
    result = audit(plan(raw()), bars, official=official)
    facts = result["session_facts"]
    assert facts["open"] == 125.35 and facts["close"] == 127.53
    assert facts["source"] == "daily"
    assert result["outcomes"][0]["exit"] == 127.53
    assert result["benchmarks"]["hold_open_to_close"]["entry"] == 125.35


def test_the_cancel_guard_reads_the_official_open_not_the_first_minute_bar():
    bars = tape([(125.75, 126.10, 125.60, 125.90)])
    guarded = raw(entry=126.00, stop=125.50, target=127.53, cancel_if_open_at_or_below=125.50)
    official = {"open": 125.35, "high": 126.10, "low": 125.30, "close": 125.90, "volume": 1}
    assert audit(plan(guarded), bars)["outcomes"][0]["status"] != "cancelled"
    assert audit(plan(guarded), bars, official=official)["outcomes"][0]["status"] == "cancelled"


def test_the_audit_refuses_a_session_that_is_still_running():
    bars = tape([(126.00, 126.10, 125.00, 125.50)])
    with pytest.raises(RuntimeError, match="still running"):
        assert_settled("2026-12-14", bars, now=datetime(2026, 12, 14, 10, 0, tzinfo=NEW_YORK))
    with pytest.raises(RuntimeError, match="looks incomplete"):
        assert_settled("2026-12-14", bars, now=datetime(2026, 12, 15, 9, 0, tzinfo=NEW_YORK))
    closed = tape([(126.00, 126.10, 125.00, 125.50)], start="2026-12-14 15:59")
    assert_settled("2026-12-14", closed, now=datetime(2026, 12, 14, 16, 10, tzinfo=NEW_YORK))


def test_official_facts_refuse_a_session_that_has_no_daily_bar():
    frame = pd.DataFrame({
        "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0], "volume": [1],
        "start": pd.date_range("2026-12-11", periods=1, freq="B", tz=NEW_YORK),
    })
    with pytest.raises(RuntimeError, match="no daily bar"):
        official_facts(frame, "2026-12-14")


def test_session_bars_keep_regular_hours_only():
    premorning = tape([(1, 1, 1, 1)] * 6, start="2026-12-14 09:25")  # 09:25 to 09:30
    after = tape([(1, 1, 1, 1)], start="2026-12-14 16:00")
    bars = session_bars(pd.concat([premorning, after], ignore_index=True), "2026-12-14")
    assert [moment.strftime("%H:%M") for moment in bars["start"]] == ["09:30"]
