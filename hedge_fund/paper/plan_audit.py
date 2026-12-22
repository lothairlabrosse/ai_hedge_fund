"""plan_audit — settle a pre-registered plan against the session that followed.

A plan written before the open is worth something only if the evening can
settle it without discretion. This module does that mechanically: it takes
the frozen plan JSON, the session's one-minute bars and the desk's cost
model, walks the bars in time order, and answers four questions — did the
trigger fire, at what time, did the stop or the target come first, and what
did the trade pay.

Three readings of the tape are deliberately pessimistic, because a verifier
that resolves ambiguity in the trader's favour is worse than none:

* a limit leg whose session opens at or below its stop is cancelled — the
  gap ran through the plan before anyone could trade it;
* a buy-stop leg that gaps through its trigger is cancelled when the plan
  says no chasing (``cancel_if_open_at_or_above``), and otherwise fills at
  the open — a stop order is a market order once touched, never a fill at
  the trigger price that the tape never offered;
* when one bar spans both the stop and the target, the stop wins.

Only one position per session: when two live legs trigger, the earlier fill
is executed and the others are reported as shadowed, at the price they
would have paid. Shadow legs (``live: false``) are measured too — a refuted
plan is worth keeping in the record as a control.

The output goes next to the plan as ``<plan>.audit.json`` and one line is
appended to ``journal.jsonl``, so a month of sessions can be scored on two
things that do not lie: trigger calibration (Brier) and the plan's own P&L
against doing nothing.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from hedge_fund.brokers.costs import TradingCosts
from hedge_fund.data.sessions import NEW_YORK

AUDIT_VERSION = 1
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
OPEN_CLOCK = 9 * 60 + 30
CLOSE_CLOCK = 16 * 60
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_COLUMNS = ["start", "open", "high", "low", "close", "volume"]


# --------------------------------------------------------------------------
# data


def fetch_bars(ticker: str, *, interval: str = "1d", span: str = "2y", timeout: float = 30.0,
               complete_only: bool = True) -> pd.DataFrame:
    """Yahoo's chart endpoint as a frame: start (exchange time), OHLCV.

    No key and no cache: an audit is a one-shot read of a finished session,
    and a stale bar would be a wrong verdict. One-minute bars are not served
    by ``range`` beyond a week — see :func:`fetch_minute`.

    *complete_only* drops the bar that has no close yet — the session that is
    still the latest one — because a history must never be handed a half day.
    A caller that wants that session's daily print before its close has been
    filled in passes ``complete_only=False`` and settles the close itself.
    """
    params = {"range": span, "interval": interval, "includePrePost": "false"}
    resp = requests.get(YAHOO_CHART.format(ticker=ticker), params=params, headers=_HEADERS, timeout=timeout)
    resp.raise_for_status()
    return _chart_frame(ticker, resp.json(), complete_only=complete_only)


def _chart_frame(ticker: str, payload: dict[str, Any], *, complete_only: bool = True) -> pd.DataFrame:
    """The OHLCV frame inside a chart payload. Rows Yahoo could not price
    (halts, bad prints) are dropped rather than forward-filled."""
    chart = payload["chart"]
    if chart.get("error"):
        raise RuntimeError(f"{ticker}: {chart['error']}")
    result = chart["result"][0]
    quote = result["indicators"]["quote"][0]
    frame = pd.DataFrame({name: quote[name] for name in ("open", "high", "low", "close", "volume")})
    frame["start"] = pd.to_datetime(result["timestamp"], unit="s", utc=True).tz_convert(NEW_YORK)
    frame = frame.dropna(subset=["open", "high", "low", "close"] if complete_only else ["open", "high", "low"])
    return frame[_COLUMNS].sort_values("start").reset_index(drop=True)


def session_bars(frame: pd.DataFrame, session: str) -> pd.DataFrame:
    """The regular-hours bars of one session: 09:30 inclusive, 16:00 exclusive."""
    day = date.fromisoformat(session)
    clock = frame["start"].dt.hour * 60 + frame["start"].dt.minute
    bars = frame[(frame["start"].dt.date == day) & (clock >= OPEN_CLOCK) & (clock < CLOSE_CLOCK)]
    bars = bars.reset_index(drop=True)
    if bars.empty:
        raise RuntimeError(f"no regular-hours bars for {session}")
    return bars


def fetch_minute(ticker: str, *, days: int = 30, step_days: int = 6, timeout: float = 30.0) -> pd.DataFrame:
    """One-minute bars covering the last *days* calendar days, in windows.

    Yahoo answers a 1-minute request for at most about seven days at a time
    (a wider range is a 422), so the month is walked backwards in windows
    and stitched. Boundaries overlap by design; duplicates are dropped.
    """
    floor = datetime.now(NEW_YORK) - timedelta(days=days)
    cursor = datetime.now(NEW_YORK)
    frames = []
    while cursor > floor:
        start = max(floor, cursor - timedelta(days=step_days))
        params = {
            "period1": int(start.timestamp()), "period2": int(cursor.timestamp()),
            "interval": "1m", "includePrePost": "false",
        }
        resp = requests.get(YAHOO_CHART.format(ticker=ticker), params=params, headers=_HEADERS, timeout=timeout)
        if resp.status_code != 422 and resp.ok:  # an empty tail window is a 422, not a failure
            frames.append(_chart_frame(ticker, resp.json()))
        cursor = start
    if not frames:
        raise RuntimeError(f"{ticker}: no one-minute bars in the last {days} days")
    return pd.concat(frames, ignore_index=True).drop_duplicates("start").sort_values("start").reset_index(drop=True)


def _cents(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def auto_levels(daily: pd.DataFrame, session: str, *, capital: float = 1000.0, risk_pct: float = 1.0) -> dict[str, Any]:
    """The plan the measurements support, re-anchored on the close before *session*.

    Levels are k x ATR14 off the prior close, quantised to the cent in
    decimal so 127.53 - 3.375 lands on 124.16 instead of a float artefact.
    Size is risk budget / stop distance — never "all the capital": with a
    5.4 % ATR on a 1 000 $ account, all-in risks 2.4 % to 4.7 % per trade.
    """
    past = daily[daily["start"].dt.date < date.fromisoformat(session)].reset_index(drop=True)
    if len(past) < 20:
        raise RuntimeError("need at least 20 daily bars before the session")
    reference = past.iloc[-1]
    close = Decimal(str(round(float(reference["close"]), 2)))
    atr = Decimal(str(round(float((past["high"] - past["low"]).tail(14).mean()), 2)))

    def at(k: str) -> float:
        return _cents(close + Decimal(k) * atr)

    def size(stop_k: str) -> int:
        risk = Decimal(str(capital * risk_pct / 100))
        return max(1, math.floor(float(risk / (Decimal(stop_k).copy_abs() * atr))))

    legs = [
        {
            "id": "A",
            "order_type": "limit",
            "qty": size("0.5"),
            "entry": at("-0.5"),
            "stop": at("-1.0"),
            "target": _cents(close),
            "cancel_if_open_at_or_below": at("-1.0"),
            "expected_trigger_pct": 45.8,
            "note": "dip -0.5 ATR, out at the prior close; best measured variant, 1 session",
        },
        {
            "id": "V2",
            "order_type": "limit",
            "qty": size("1.0"),
            "entry": at("-0.75"),
            "stop": at("-1.5"),
            "target": _cents(close),
            "cancel_if_open_at_or_below": at("-1.5"),
            "expected_trigger_pct": 31.6,
            "note": "deeper dip, same exit; higher mean, rarer",
        },
        {
            "id": "B",
            "order_type": "stop",
            "qty": size("0.6"),
            "entry": at("0.3"),
            "stop": at("-0.3"),
            "target": at("1.5"),
            "cancel_if_open_at_or_above": at("0.3"),
            "expected_trigger_pct": 63.2,
            "live": False,
            "note": "refuted: -0.18 %/trade measured; kept as a control",
        },
    ]
    return {
        "ticker": None,
        "session": session,
        "frozen_at": datetime.now(NEW_YORK).isoformat(timespec="seconds"),
        "account_usd": capital,
        "reference": {
            "prior_close": float(close),
            "atr14": float(atr),
            "atr_pct": float(atr / close),
            "prior_volume": int(reference["volume"]) if pd.notna(reference["volume"]) else None,
        },
        "risk_pct": risk_pct,
        "legs": legs,
    }


def assert_settled(session: str, bars: pd.DataFrame, *, now: datetime | None = None) -> None:
    """Refuse to audit a session the tape has not finished.

    An audit is a verdict, and a verdict taken at 10:00 would settle a plan
    on half a day: a limit leg that fills in the afternoon would read as
    "never triggered", and a "closed" exit would price at a 10:01 print.
    """
    now = now or datetime.now(NEW_YORK)
    clock = now.hour * 60 + now.minute
    if date.fromisoformat(session) == now.date() and clock < CLOSE_CLOCK + 5:
        raise RuntimeError(f"{session}: the session is still running — audit it after 16:05 ET")
    last = bars["start"].iloc[-1]
    if last.hour * 60 + last.minute < CLOSE_CLOCK - 5:
        raise RuntimeError(f"{session}: the tape stops at {last:%H:%M}, the session looks incomplete")


def official_facts(daily: pd.DataFrame, session: str) -> dict[str, Any]:
    """The session's daily print — the only opening and closing prices that
    a plan may be settled against. Raises if the session is not in *daily*,
    because a silent fallback to minute bars is a silent 40-cent error."""
    rows = daily[daily["start"].dt.strftime("%Y-%m-%d") == session]
    if rows.empty:
        raise RuntimeError(f"{session}: no daily bar — the session may not be closed yet")
    row = rows.iloc[0]
    return {
        "open": round(float(row["open"]), 4),
        "high": round(float(row["high"]), 4),
        "low": round(float(row["low"]), 4),
        "close": round(float(row["close"]), 4),
        "volume": int(row["volume"]) if pd.notna(row["volume"]) else None,
    }


# --------------------------------------------------------------------------
# replay


@dataclass(frozen=True)
class Leg:
    id: str
    order_type: str
    qty: float
    entry: float
    stop: float
    target: float
    live: bool = True
    side: str = "long"
    cancel_if_open_at_or_below: float | None = None
    cancel_if_open_at_or_above: float | None = None
    expected_trigger_pct: float | None = None
    note: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Leg":
        known = set(cls.__dataclass_fields__)
        return cls(**{key: value for key, value in raw.items() if key in known})


@dataclass
class Outcome:
    """One leg's session, as the tape settles it."""

    id: str
    status: str  # cancelled | not_triggered | stopped | target | closed
    live: bool
    fill_time: str | None = None
    fill: float | None = None
    exit_time: str | None = None
    exit: float | None = None
    pnl: float = 0.0
    pnl_pct_notional: float = 0.0
    pnl_pct_account: float = 0.0
    mfe_pct: float | None = None
    mae_pct: float | None = None
    bars_held: int = 0
    role: str = ""  # executed | shadowed | control | idle, set by audit()
    expected_trigger_pct: float | None = None
    note: str = ""


def _stamp(moment: pd.Timestamp) -> str:
    return moment.strftime("%H:%M")


def replay(
    leg: Leg, bars: pd.DataFrame, costs: TradingCosts, *,
    account_usd: float, adv: float = 0.0, volatility: float = 0.0,
    session_open: float | None = None, session_close: float | None = None,
) -> Outcome:
    """Walk *bars* once and settle *leg*. Long-only, one entry, one exit.

    The fill bar is resolved stop-first: if the bar that touches the entry
    also trades through the stop, the trade is a stop-out, because nothing
    in a one-minute bar says which came first and the pessimistic reading
    is the only honest one.

    *session_open* and *session_close* are the session's official prints.
    They must be passed whenever the minute series is used: Yahoo's one
    minute bars start a few seconds after the opening auction (125.75
    against an official 125.35 on NVDA, 2026-12-11) and stop before the
    closing one, so a plan that gates on the open or exits at the close
    would be settled against prices nobody could trade.
    """
    if leg.side != "long":
        raise ValueError(f"leg {leg.id}: only long legs are replayed")
    if leg.order_type not in ("limit", "stop"):
        raise ValueError(f"leg {leg.id}: order_type must be limit or stop")
    participation = leg.qty / adv if adv else 0.0
    opening = session_open if session_open is not None else float(bars["open"].iloc[0])
    closing = session_close if session_close is not None else float(bars["close"].iloc[-1])

    outcome = Outcome(
        id=leg.id, status="not_triggered", live=leg.live,
        expected_trigger_pct=leg.expected_trigger_pct, note=leg.note,
    )

    if leg.order_type == "limit":
        guard = leg.cancel_if_open_at_or_below
        if guard is not None and opening <= guard:
            outcome.status = "cancelled"
            outcome.note = f"open {opening:.2f} <= {guard:.2f}: gap through the plan, no trade"
            return outcome
        touched = bars.index[bars["low"] <= leg.entry]
        if len(touched) == 0:
            return outcome
        index = int(touched[0])
        fill = min(leg.entry, float(bars["open"].loc[index]))
    else:
        guard = leg.cancel_if_open_at_or_above
        if guard is not None and opening >= guard:
            outcome.status = "cancelled"
            outcome.note = f"open {opening:.2f} >= {guard:.2f}: gap through the plan, no trade"
            return outcome
        touched = bars.index[bars["high"] >= leg.entry]
        if len(touched) == 0:
            return outcome
        index = int(touched[0])
        fill = max(leg.entry, float(bars["open"].loc[index]))

    outcome.fill_time = _stamp(bars["start"].loc[index])
    outcome.fill = round(fill, 4)

    exit_kind, exit_price, exit_index = "closed", closing, len(bars) - 1
    for cursor in range(index, len(bars)):
        low = float(bars["low"].loc[cursor])
        high = float(bars["high"].loc[cursor])
        if low <= leg.stop:
            exit_kind, exit_price, exit_index = "stopped", min(leg.stop, float(bars["open"].loc[cursor])), cursor
            break
        if high >= leg.target:
            exit_kind, exit_price, exit_index = "target", max(leg.target, float(bars["open"].loc[cursor])), cursor
            break

    outcome.status = exit_kind
    outcome.exit = round(exit_price, 4)
    outcome.exit_time = _stamp(bars["start"].loc[exit_index])
    outcome.bars_held = exit_index - index + 1

    window = bars.loc[index:exit_index]
    outcome.mfe_pct = round((float(window["high"].max()) - fill) / fill * 100, 4)
    outcome.mae_pct = round((float(window["low"].min()) - fill) / fill * 100, 4)

    buy = costs.fill_price("buy", fill, participation, volatility)
    sell = costs.fill_price("sell", exit_price, participation, volatility)
    outcome.pnl = round(leg.qty * (sell - buy) - 2 * costs.commission(leg.qty), 4)
    outcome.pnl_pct_notional = round(outcome.pnl / (buy * leg.qty) * 100, 4)
    outcome.pnl_pct_account = round(outcome.pnl / account_usd * 100, 4)
    return outcome


# --------------------------------------------------------------------------
# the session's verdict


def _hold(bars: pd.DataFrame, qty: float, costs: TradingCosts, adv: float, volatility: float,
          session_open: float | None = None, session_close: float | None = None) -> dict[str, float]:
    """Buy the open, sell the close — the benchmark the plan has to beat."""
    entry = session_open if session_open is not None else float(bars["open"].iloc[0])
    exit_price = session_close if session_close is not None else float(bars["close"].iloc[-1])
    participation = qty / adv if adv else 0.0
    buy = costs.fill_price("buy", entry, participation, volatility)
    sell = costs.fill_price("sell", exit_price, participation, volatility)
    pnl = qty * (sell - buy) - 2 * costs.commission(qty)
    return {"qty": qty, "entry": entry, "exit": exit_price, "pnl": round(pnl, 4), "pnl_pct": round(pnl / (buy * qty) * 100, 4)}


def audit(plan: dict[str, Any], bars: pd.DataFrame, costs: TradingCosts | None = None, *,
          official: dict[str, Any] | None = None) -> dict[str, Any]:
    """Settle every leg of *plan* on *bars*, then pick the session's one position.

    One position per session: the live leg that filled earliest is the one
    the desk would have held. Another live leg filling later is reported as
    shadowed rather than counted twice, and a refuted leg is measured as a
    control — what the plan we rejected would have done.

    *official* carries the session's daily O/H/L/C/volume. Minute bars say
    what the path was; the daily print says what the session actually was,
    and only the second can gate an entry or settle a close.
    """
    costs = costs or TradingCosts()
    official = official or {}
    account = float(plan.get("account_usd") or 1000.0)
    reference = plan.get("reference") or {}
    volatility = float(reference.get("atr_pct") or 0.0)
    adv = float(reference.get("adv") or 0.0)
    legs = [Leg.from_dict(raw) for raw in plan["legs"]]
    session_open = float(official.get("open", bars["open"].iloc[0]))
    session_close = float(official.get("close", bars["close"].iloc[-1]))
    high = float(official.get("high", bars["high"].max()))
    low = float(official.get("low", bars["low"].min()))
    volume = official.get("volume")
    outcomes = [
        replay(leg, bars, costs, account_usd=account, adv=adv, volatility=volatility,
               session_open=session_open, session_close=session_close)
        for leg in legs
    ]

    live_filled = [outcome for outcome in outcomes if outcome.fill is not None and outcome.live]
    executed = min(live_filled, key=lambda outcome: outcome.fill_time) if live_filled else None
    for outcome in outcomes:
        if outcome is executed:
            outcome.role = "executed"
        elif outcome.fill is None:
            outcome.role = "idle"
        elif outcome.live:
            outcome.role = "shadowed"
        else:
            outcome.role = "control"

    qty = max((leg.qty for leg in legs), default=0.0)
    hold = _hold(bars, qty, costs, adv, volatility, session_open=session_open, session_close=session_close)
    prior_close = reference.get("prior_close")

    pnl = executed.pnl if executed else 0.0
    # The Brier score must count the sessions that did *not* trade: dropping
    # the no-trigger days would score the plan only when it fired, which is
    # the optimistic bias the calibration exists to catch.
    live_outcomes = [outcome for outcome in outcomes if outcome.live] or outcomes
    scored = executed or (live_outcomes[0] if live_outcomes else None)
    expected = scored.expected_trigger_pct if scored else None
    return {
        "version": AUDIT_VERSION,
        "audited_at": datetime.now(NEW_YORK).isoformat(timespec="seconds"),
        "ticker": plan.get("ticker"),
        "session": plan.get("session") or bars["start"].iloc[0].strftime("%Y-%m-%d"),
        "session_facts": {
            "open": session_open, "high": high, "low": low, "close": session_close,
            "volume": int(volume) if volume is not None else (int(bars["volume"].sum()) if "volume" in bars else None),
            "gap_pct": round((session_open / prior_close - 1) * 100, 4) if prior_close else None,
            "range_pct": round((high - low) / session_open * 100, 4),
            "bars": int(len(bars)),
            "source": "daily" if official else "minute bars",
        },
        "outcomes": [asdict(outcome) for outcome in outcomes],
        "benchmarks": {"do_nothing": 0.0, "hold_open_to_close": hold},
        "decision": {
            "executed": executed.id if executed else None,
            "status": executed.status if executed else "cash",
            "pnl": round(pnl, 4),
            "pnl_pct_account": round(pnl / account * 100, 4),
            "vs_hold_open": round(pnl - hold["pnl"], 4),
            "vs_cash": round(pnl, 4),
            "shadow_pnl": round(sum(outcome.pnl for outcome in outcomes if outcome.role == "shadowed"), 4),
            "control_pnl": round(sum(outcome.pnl for outcome in outcomes if outcome.role == "control"), 4),
        },
        "calibration": {
            "leg": scored.id if scored else None,
            "expected_trigger_pct": expected,
            "triggered": 0 if executed is None else 1,
            "brier": None if expected is None else round((expected / 100 - (0 if executed is None else 1)) ** 2, 4),
        },
        "plan": plan,
    }


# --------------------------------------------------------------------------
# the journal: one line per session, scored later


def append_journal(path: Path, result: dict[str, Any]) -> None:
    """Append the session's line. Rewriting the file would lose history."""
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "session": result["session"],
        "ticker": result["ticker"],
        "decision": result["decision"],
        "calibration": result["calibration"],
        "hold_pnl": result["benchmarks"]["hold_open_to_close"]["pnl"],
        "outcomes": [
            {key: item[key] for key in ("id", "role", "status", "fill", "exit", "pnl")} for item in result["outcomes"]
        ],
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def journal_stats(path: Path) -> dict[str, Any]:
    """Score the journal: trigger calibration, P&L per traded session, and
    the same sessions held open-to-close.

    A plan that cannot beat its own benchmark line is a story, not an edge.
    """
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    traded = [row for row in rows if row["decision"]["executed"]]
    brier = [row["calibration"]["brier"] for row in rows if row["calibration"]["brier"] is not None]
    expected = [
        row["calibration"]["expected_trigger_pct"]
        for row in rows
        if row["calibration"]["expected_trigger_pct"] is not None
    ]
    pnl = [row["decision"]["pnl"] for row in traded]
    return {
        "sessions": len(rows),
        "sessions_traded": len(traded),
        "trigger_rate_pct": round(len(traded) / len(rows) * 100, 2) if rows else None,
        "expected_trigger_pct": round(sum(expected) / len(expected), 2) if expected else None,
        "brier": round(sum(brier) / len(brier), 4) if brier else None,
        "pnl_total": round(sum(pnl), 4),
        "pnl_mean_per_trade": round(sum(pnl) / len(pnl), 4) if pnl else None,
        "hit_rate_pct": round(sum(1 for value in pnl if value > 0) / len(pnl) * 100, 2) if pnl else None,
        "hold_total_same_sessions": round(sum(row["hold_pnl"] for row in traded), 4),
    }


# --------------------------------------------------------------------------
# terminal


def render(result: dict[str, Any]) -> str:
    """The evening's report: what the tape did, what each leg did, what it paid."""
    facts = result["session_facts"]
    gap = "" if facts["gap_pct"] is None else f"   gap {facts['gap_pct']:+.2f} %"
    rule = "  " + "-" * 82
    lines = [
        f"{result['ticker']} {result['session']} — audit",
        f"  O {facts['open']:.2f}  H {facts['high']:.2f}  L {facts['low']:.2f}  C {facts['close']:.2f}"
        f"   range {facts['range_pct']:.2f} %{gap}   {facts['bars']} bars",
        rule,
        f"  {'leg':<4} {'role':<9} {'status':<13} {'entry':<15} {'exit':<15} {'pnl $':>8} {'pnl %':>8}",
    ]
    for item in result["outcomes"]:
        fill = f"{item['fill']:.2f} @ {item['fill_time']}" if item["fill"] else "—"
        exit_text = f"{item['exit']:.2f} @ {item['exit_time']}" if item["exit"] else "—"
        pnl = f"{item['pnl']:+.2f}" if item["fill"] else "—"
        pct = f"{item['pnl_pct_notional']:+.2f}" if item["fill"] else "—"
        lines.append(f"  {item['id']:<4} {item['role']:<9} {item['status']:<13} {fill:<15} {exit_text:<15} {pnl:>8} {pct:>8}")
    lines.append(rule)
    decision = result["decision"]
    hold = result["benchmarks"]["hold_open_to_close"]
    lines.append(
        f"  decision : {decision['executed'] or 'cash'} ({decision['status']})   "
        f"P&L {decision['pnl']:+.2f} $ ({decision['pnl_pct_account']:+.2f} % of account)"
    )
    lines.append(
        f"  bench    : hold open→close {hold['pnl']:+.2f} $ ({hold['pnl_pct']:+.2f} %)   "
        f"cash 0.00   vs hold {decision['vs_hold_open']:+.2f} $"
    )
    if decision["control_pnl"]:
        lines.append(f"  control  : the non-live legs would have paid {decision['control_pnl']:+.2f} $")
    if decision["shadow_pnl"]:
        lines.append(f"  shadow   : leg shadowed by the open position {decision['shadow_pnl']:+.2f} $")
    calibration = result["calibration"]
    if calibration["expected_trigger_pct"] is not None:
        lines.append(
            f"  trigger  : pre-registered {calibration['expected_trigger_pct']:.1f} % → {calibration['triggered']}"
            f"   Brier {calibration['brier']:.3f}"
        )
    for item in result["outcomes"]:
        if item["status"] == "cancelled":
            lines.append(f"  note {item['id']}: {item['note']}")
    return "\n".join(lines)


def settle(args: argparse.Namespace, journal: Path) -> int:
    """Run one audit end to end: fetch, settle, write, journal, print."""
    daily = fetch_bars(args.ticker, interval="1d", span="2y")
    if args.plan:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        frozen = plan.get("session")
        if frozen and args.session and frozen != args.session:
            raise RuntimeError(f"the plan is for {frozen}, not {args.session}: a frozen plan settles its own session")
        session = args.session or frozen
    else:
        plan = None
        session = args.session

    minute = fetch_minute(args.ticker, days=args.lookback)
    session = session or minute["start"].dt.strftime("%Y-%m-%d").max()
    bars = session_bars(minute, session)
    assert_settled(session, bars)

    if plan is None:
        plan = auto_levels(daily, session, capital=args.capital, risk_pct=args.risk_pct)
        plan["ticker"] = args.ticker
    plan["reference"]["adv"] = float(daily["volume"].tail(20).mean())

    result = audit(plan, bars, official=official_facts(daily, session))
    target = args.plan.with_suffix(".audit.json") if args.plan else journal.parent / f"audit-{args.ticker}-{session}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    append_journal(journal, result)

    print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else render(result))
    print(f"\n  written: {target}\n  journal: {journal}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plan_audit", description="settle a pre-registered plan against the session")
    parser.add_argument("--ticker", default="NVDA")
    parser.add_argument("--session", help="YYYY-MM-DD; default: the last session in the minute bars")
    parser.add_argument("--plan", type=Path, help="the frozen plan JSON")
    parser.add_argument("--auto", action="store_true", help="derive the levels from the prior close and ATR14")
    parser.add_argument("--capital", type=float, default=1000.0)
    parser.add_argument("--risk-pct", type=float, default=1.0)
    parser.add_argument("--lookback", type=int, default=30, help="calendar days of minute bars to fetch (max ~30 at Yahoo)")
    parser.add_argument("--journal", type=Path, help="journal.jsonl to append to, or to score with --stats")
    parser.add_argument("--stats", action="store_true", help="score the journal instead of auditing a session")
    parser.add_argument("--json", action="store_true", help="print the audit object instead of the report")
    args = parser.parse_args(argv)

    default_journal = (args.plan.parent if args.plan else Path.cwd()) / "journal.jsonl"
    journal = args.journal or default_journal
    if args.stats:
        print(json.dumps(journal_stats(journal), indent=2))
        return 0
    if not args.plan and not args.auto:
        parser.error("give --plan <file> or --auto")
    try:
        return settle(args, journal)
    except (RuntimeError, requests.RequestException) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
