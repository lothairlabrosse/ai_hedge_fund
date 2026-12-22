"""bulletin — the ten families re-anchored on a reference, before the open.

The numbers the reference carries are the ones the six hand-written bulletins
of 2026-12-15 were built from, so the generator is checked against them: if it
reproduces the levels they carry, a ticker it writes is the same bet.
"""

import pandas as pd
import pytest

from hedge_fund.brokers.costs import TradingCosts
from hedge_fund.data.sessions import NEW_YORK
from hedge_fund.paper.bulletin import build_bulletin, reference_of
from hedge_fund.paper.tournament import settle

FREE = TradingCosts(spread_bps=0, commission_per_share=0, impact_coefficient=0, min_trade_pct=0)

XOM_REFERENCE = {
    "prior_close": 151.23, "prior_session": "2026-12-14", "prior_open": 153.0,
    "prior_high": 153.66, "prior_low": 150.72, "atr14": 2.58, "atr14_raw": 2.5757,
    "atr_pct": 0.0171, "adv": 13867145, "prior_volume": 12620900,
    "volume_ratio_20d": 0.9101, "mom5_pct": -6.73, "ma20": 160.51, "ma50": 168.47,
    "w52_high": 188.5, "w52_low": 114.61,
}


def seats_of(board):
    return {trader["id"]: trader for trader in board["traders"]}


def daily_frame(days=60, close=100.0, band=2.0, volume=1_000):
    """A year of flat sessions: 100 the open and the close, 99 to 101 the range."""
    return pd.DataFrame({
        "start": pd.bdate_range("2026-09-01", periods=days, tz=NEW_YORK),
        "open": close, "high": close + band / 2, "low": close - band / 2, "close": close,
        "volume": volume,
    })


def test_the_generator_reproduces_the_levels_the_hand_written_bulletins_carry():
    seats = seats_of(build_bulletin("XOM", "2026-12-15", XOM_REFERENCE))
    assert seats["creux"]["entry"] == 149.94
    assert seats["creux"]["stop"] == 148.65
    assert seats["creux"]["target"] == 151.23
    assert seats["creux"]["cancel_if_open_at_or_below"] == 148.65
    assert seats["creux"]["qty"] == 6                    # floor(1000 / 149.94)
    assert seats["creux_profond"]["entry"] == 149.30
    assert seats["creux_profond"]["stop"] == 147.36
    assert seats["creux_profond"]["target"] == 151.23
    assert seats["cassure"]["entry"] == 152.00
    assert seats["cassure"]["stop"] == 150.46
    assert seats["cassure"]["target"] == 155.10
    assert seats["cassure"]["cancel_if_open_at_or_above"] == 152.00
    assert seats["appui"]["entry"] == 150.72
    assert seats["appui"]["stop"] == 149.43
    assert seats["appui"]["target"] == 152.01
    assert seats["appui"]["qty"] == 6
    assert seats["gap"]["gate"]["open_below"] == 148.96         # prior_close * 0.985
    assert seats["gap"]["target"] == {"anchor": "prior_close", "value": 151.23}
    assert seats["exces"]["exit"] == "close" and seats["exces"]["qty"] == "all-in"
    assert seats["retour"]["time"] == "11:00"
    assert seats["spectateur"]["kind"] == "none"


def test_the_gates_are_read_off_the_reference_the_bulletin_was_written_with():
    seats = seats_of(build_bulletin("XOM", "2026-12-15", XOM_REFERENCE))
    assert seats["exces"]["armed_today"] is True
    assert seats["exces"]["gate_value_today"] == -6.73
    assert seats["suite"]["armed_today"] is False           # 151.23 is under its MA20, 160.51
    assert seats["suite"]["gate_value_today"] is False
    assert seats["gap"]["armed_today"] == "conditional on the open"
    assert seats["retour"]["armed_today"] == "conditional on 11:00"
    assert seats["scalp"]["gate"] is None and seats["scalp"]["armed_today"] is True

    rising = {**XOM_REFERENCE, "ma20": 140.0, "mom5_pct": -3.0}
    seats = seats_of(build_bulletin("XOM", "2026-12-15", rising))
    assert seats["suite"]["armed_today"] is True
    assert seats["exces"]["armed_today"] is False


def test_the_reference_is_read_before_the_session_and_never_on_it():
    frame = daily_frame()
    last = frame["start"].iloc[-1].strftime("%Y-%m-%d")
    session = (frame["start"].iloc[-1] + pd.Timedelta(days=3)).strftime("%Y-%m-%d")
    reference = reference_of(frame, session)
    assert reference["prior_session"] == last
    assert reference["prior_close"] == 100.0
    assert reference["prior_low"] == 99.0 and reference["prior_high"] == 101.0
    assert reference["atr14"] == 2.0                        # mean(high - low) over 14 sessions
    assert reference["ma20"] == 100.0 and reference["ma50"] == 100.0
    assert reference["mom5_pct"] == 0.0
    assert reference["adv"] == 1_000
    assert reference["w52_high"] == 101.0 and reference["w52_low"] == 99.0
    assert reference["atr_pct"] == 0.02

    # a bar of the session itself, however wild, is not part of the reference
    day = pd.DataFrame([{"start": pd.Timestamp(session, tz=NEW_YORK), "open": 500.0, "high": 900.0,
                         "low": 500.0, "close": 800.0, "volume": 5}])
    assert reference_of(pd.concat([frame, day], ignore_index=True), session) == reference


def test_the_note_tells_a_pre_registration_from_a_reconstruction():
    before = build_bulletin("XOM", "2026-12-15", XOM_REFERENCE, frozen_at="2026-12-15T08:49:22-05:00")
    assert before["frozen_note"] == (
        "Ten traders, written before the 09:30 ET open on 2026-12-15. Levels come from the "
        "2026-12-14 close (151.23) and ATR14 2.58. Do not edit after 09:30 ET."
    )
    after = build_bulletin("XOM", "2026-12-15", XOM_REFERENCE, frozen_at="2026-12-16T16:24:09-05:00")
    assert "a reconstruction, not a pre-registration" in after["frozen_note"]
    # the open itself is not "before the open": at 09:30 ET the session has begun
    at_open = build_bulletin("XOM", "2026-12-15", XOM_REFERENCE, frozen_at="2026-12-15T09:30:00-05:00")
    assert "reconstruction" in at_open["frozen_note"]


def test_a_generated_bulletin_settles_on_a_tape():
    board = build_bulletin("XOM", "2026-12-15", XOM_REFERENCE)
    bars = pd.DataFrame(
        [(152.00, 152.50, 151.20, 151.60), (151.60, 152.20, 150.50, 150.80), (150.80, 151.40, 150.10, 151.30)],
        columns=["open", "high", "low", "close"],
    )
    bars["volume"] = 1_000
    bars["start"] = pd.date_range("2026-12-15 09:30", periods=len(bars), freq="1min", tz=NEW_YORK)
    printed = {"open": 152.00, "high": 152.50, "low": 150.10, "close": 151.30, "volume": 1_000}
    result = settle(board, bars, printed, costs=FREE)
    assert result["session"] == "2026-12-15" and result["ticker"] == "XOM"
    assert result["summary"]["traders"] == 10
    assert {item["status"] for item in result["traders"]} <= {
        "no_trade", "not_armed", "cancelled", "not_triggered", "stopped", "target", "closed",
    }
    assert pytest.approx(result["summary"]["pnl_total"]) == sum(
        item["pnl"] for item in result["traders"] if item["touched"]
    )
