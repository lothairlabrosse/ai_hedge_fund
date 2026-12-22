"""tournament — settle the ten traders of one session, then rank them over time.

A tournament file (``research/tournament/<session>/<TICKER>.json``) is a
bulletin written before the open: the same ten families of rules on every
ticker, each one with the price it buys, where it cuts, where it exits and the
sentence that says what it expects to see (a price, before a time). This module
turns that bulletin into the evening page — *touché*, *juste*, *gagnant* — and
writes one line per trader to a journal, so the leaderboard is built from the
sessions on record and never from the winner of the day.

The settlement is the audit's, not a second one. A limit or a stop leg is
replayed by :func:`hedge_fund.paper.plan_audit.replay`, so the same three
pessimistic readings hold — a gap through the stop cancels the plan, a stop
order never fills at a trigger the tape never offered, the stop wins a bar that
spans both levels — and the cost model is the bulletin's own (5 bps a side plus
$0.005 a share, plus the square-root impact on the order's share of ADV). The
two traders with no static entry — the open and the 11:00 print — become a
limit at the price the tape actually printed, so they walk the same tape.

The three words are kept apart on purpose: a trade can be *right* and lose
money, and it can *win* without being right. A level the tape never touched is
not a 'no': it is '—', and it pays nothing.

``--trades`` reads the day as a table of fills; ``--trades gagnants --detail``
reads it as trades — one block per bet with the sentence it was written from,
the plan it named, the fill and the three words, and no table of seats.
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import operator
import re
import sys
import textwrap
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Iterable, Mapping

import pandas as pd
import requests

from hedge_fund.brokers.costs import TradingCosts
from hedge_fund.data.sessions import NEW_YORK
from hedge_fund.paper.plan_audit import Leg, assert_settled, fetch_bars, fetch_minute, replay, session_bars

TOURNAMENT_VERSION = 1
JOURNAL_FILE = "journal.jsonl"

_DAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
_MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet",
           "août", "septembre", "octobre", "novembre", "décembre")
_OPS = {"<=": operator.le, ">=": operator.ge, "<": operator.lt, ">": operator.gt, "==": operator.eq}
_ARITH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


# --------------------------------------------------------------------------
# the session's print


def session_print(daily: pd.DataFrame, minute: pd.DataFrame, session: str) -> dict[str, Any]:
    """The session's open, high, low, volume and closing price.

    The daily row is the print; its close is the hole. Yahoo leaves that field
    empty while the row is still the latest one, and the closing auction — the
    16:00 minute bar — is the number it fills in afterwards. The close is read
    from there and never from a 15:59 print: the two differ by more than the
    spread on a session that closes at its low.
    """
    rows = daily[daily["start"].dt.strftime("%Y-%m-%d") == session]
    if rows.empty:
        raise RuntimeError(f"{session}: no daily bar — the session may not be closed yet")
    row = rows.iloc[0]
    same_day = minute[minute["start"].dt.strftime("%Y-%m-%d") == session]
    closing = same_day[same_day["start"].dt.strftime("%H:%M") == "16:00"]
    if len(closing):
        close = float(closing["close"].iloc[-1])
    elif pd.notna(row["close"]):
        close = float(row["close"])
    else:
        raise RuntimeError(f"{session}: no closing print — the session may not be settled yet")
    return {
        "open": round(float(row["open"]), 4),
        "high": round(float(row["high"]), 4),
        "low": round(float(row["low"]), 4),
        "close": round(close, 4),
        "volume": int(row["volume"]) if pd.notna(row["volume"]) else None,
    }


def session_facts(bulletin: Mapping[str, Any], printed: Mapping[str, Any]) -> dict[str, Any]:
    """Everything a trader's own levels may be anchored on: the session's print
    and the reference it was written against (prior close, ATR14, MA20)."""
    ref = bulletin.get("reference") or {}
    return {
        "open": float(printed["open"]), "high": float(printed["high"]),
        "low": float(printed["low"]), "close": float(printed["close"]),
        "prior_close": float(ref["prior_close"]), "atr": float(ref["atr14"]),
        "prior_low": ref.get("prior_low"), "prior_high": ref.get("prior_high"),
        "ma20": ref.get("ma20"), "mom5_pct": ref.get("mom5_pct"),
    }


# --------------------------------------------------------------------------
# reading a bulletin's levels


def _arith(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_arith(node.operand)
    if isinstance(node, ast.BinOp) and type(node.op) in _ARITH:
        return _ARITH[type(node.op)](_arith(node.left), _arith(node.right))
    raise ValueError(f"unsupported arithmetic in a level: {ast.dump(node)}")


def number(value: Any, facts: Mapping[str, Any]) -> float | None:
    """A level written as a number, or as an arithmetic sentence on the
    session's own prices ('open*1.01', 'open+0.5*atr'). Only numbers and the
    four operators survive the substitution; nothing else is evaluated."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value)
    for name in ("prior_close", "atr", "open", "close"):
        text = re.sub(rf"\b{name}\b", lambda _match, key=name: repr(float(facts[key])), text)
    if set(text) - set("0123456789.+-*/() "):
        raise ValueError(f"cannot read the level {value!r}")
    return _arith(ast.parse(text, mode="eval").body)


def level(spec: Any, facts: Mapping[str, Any]) -> float | None:
    """An anchored level: ``{'anchor': 'open', 'pct': -1.0}`` (a percentage of the
    anchor), ``{'anchor': 'open', 'atr_k': -0.5}`` (k ATR off it), or a plain
    number already."""
    if spec is None:
        return None
    if isinstance(spec, (int, float)) and not isinstance(spec, bool):
        return float(spec)
    anchor = float(facts[spec["anchor"]])
    if "pct" in spec:
        return anchor * (1 + float(spec["pct"]) / 100)
    if "atr_k" in spec:
        return anchor + float(spec["atr_k"]) * float(facts["atr"])
    return float(spec["value"])


def print_at(bars: pd.DataFrame, stamp: str) -> tuple[int, float] | None:
    """The print at *stamp*: the bar whose minute is *stamp*, or the last print
    before it when the tape has no bar exactly there. Returns its index and
    price."""
    clock = bars["start"].dt.strftime("%H:%M")
    exact = bars.index[clock == stamp]
    if len(exact):
        index = int(exact[0])
        return index, float(bars["open"].loc[index])
    before = bars.index[clock < stamp]
    if len(before):
        index = int(before[-1])
        return index, float(bars["close"].loc[index])
    return None


def gate_open(trader: Mapping[str, Any], facts: Mapping[str, Any], bars: pd.DataFrame) -> bool:
    """Whether the condition the bulletin named was met at the moment it named —
    read from the reference it was written with and the open or the 11:00
    print, never from anything only the close could tell."""
    gate = trader.get("gate")
    if not gate:
        return True
    metric = gate["metric"]
    if metric == "mom5_pct":
        value = trader.get("gate_value_today")
        value = facts.get("mom5_pct") if value is None else value
        return _OPS[gate["op"]](float(value), float(gate["value"]))
    if metric == "prior_close_above_ma20":
        value = trader.get("gate_value_today")
        if value is None:
            value = facts["prior_close"] > float(facts["ma20"])
        return bool(value)
    if metric == "gap_pct":
        gap = (facts["open"] / facts["prior_close"] - 1) * 100
        return _OPS[gate["op"]](gap, float(gate["value"]))
    if metric == "price_above_open_at_time":
        found = print_at(bars, trader["time"])
        return found is not None and found[1] > facts["open"]
    raise ValueError(f"{trader.get('id')}: unknown gate {metric!r}")


# --------------------------------------------------------------------------
# settling one trader


@dataclass
class TraderResult:
    """One trader's session: what it did, what it was worth, and whether the
    sentence it wrote came true."""

    seat: int
    id: str
    name: str
    bet: str
    armed: bool
    status: str  # no_trade | not_armed | cancelled | not_triggered | stopped | target | closed
    touched: bool = False
    right: bool | None = None
    winner: bool | None = None
    qty: int = 0
    fill: float | None = None
    fill_time: str | None = None
    exit: float | None = None
    exit_time: str | None = None
    pnl: float = 0.0
    account: float = 1000.0
    expected_trigger_pct: float | None = None
    note: str = ""
    level: float | None = None   # the price the order was written at
    stop: float | None = None    # where the plan cuts
    target: float | None = None  # where it takes profit
    expects: str = ""            # the sentence written before the open
    thesis: str = ""             # the two or three lines of reasoning under it


def bet_of(trader: Mapping[str, Any]) -> str:
    """The bet in the four words the evening page has room for."""
    kind = trader.get("kind")
    if kind == "none":
        return "ne fait rien"
    if kind == "limit":
        return f"achat {trader['entry']:.2f}"
    if kind == "stop":
        return f"cassure {trader['entry']:.2f}"
    if kind == "at_time":
        return f"achat {trader['time']}"
    metric = (trader.get("gate") or {}).get("metric")
    if metric == "gap_pct":
        return "achat si gap"
    if metric == "prior_close_above_ma20":
        return "achat si tendance"
    if metric == "mom5_pct":
        return "achat si excès"
    return "achat ouverture"


def expects_met(trader: Mapping[str, Any], bars: pd.DataFrame, facts: Mapping[str, Any],
                fill_time: str | None) -> bool | None:
    """Whether the sentence written before the open came true.

    Asked only of a trade that happened: a level the tape never touched is
    '—', not a 'no' — a trader cannot be right about a move it was not in.
    The window runs from the fill to the close, because a target is a price
    the tape has to reach *after* the entry, never the one it gapped away from.
    """
    check = trader.get("expects_check")
    if not check:
        return None
    metric = check["metric"]
    if metric == "close_above_open":
        return facts["close"] > facts["open"]
    if metric == "target_reached":
        target = number(check.get("value"), facts)
        if target is None or fill_time is None:
            return None
        clock = bars["start"].dt.strftime("%H:%M")
        window = bars[clock >= fill_time]
        return bool(len(window)) and float(window["high"].max()) >= target - 1e-9
    raise ValueError(f"{trader.get('id')}: unknown expects_check {metric!r}")


def settle_trader(trader: Mapping[str, Any], bars: pd.DataFrame, facts: Mapping[str, Any], *,
                  costs: TradingCosts, capital: float, adv: float = 0.0, volatility: float = 0.0,
                  seat: int = 0) -> TraderResult:
    """Settle one trader on one session's tape.

    The four kinds of entry become a :class:`Leg` walked by the audit's
    :func:`replay`: a ``limit`` and a ``stop`` at the price the bulletin wrote,
    an ``at_open`` at the official open, an ``at_time`` at the print of that
    minute (the walk starts there). ``none`` — the spectateur — stays in cash,
    which is a position and is scored as one.
    """
    kind = trader.get("kind")
    result = TraderResult(
        seat=seat, id=trader.get("id", "?"), name=trader.get("name", trader.get("id", "?")),
        bet=bet_of(trader), armed=False, status="no_trade",
        expected_trigger_pct=trader.get("expected_trigger_pct"), account=capital,
        expects=str(trader.get("expects") or ""), thesis=str(trader.get("thesis") or ""),
    )
    if kind == "none":
        return result
    if not gate_open(trader, facts, bars):
        result.status = "not_armed"
        return result
    result.armed = True

    stop = level(trader.get("stop"), facts)
    target = level(trader.get("target"), facts)
    result.stop = None if stop is None else round(stop, 4)
    result.target = None if target is None else round(target, 4)
    guard_low = guard_high = None
    walk = bars
    if kind == "limit":
        order_type, entry = "limit", float(trader["entry"])
        guard_low = trader.get("cancel_if_open_at_or_below")
    elif kind == "stop":
        order_type, entry = "stop", float(trader["entry"])
        guard_high = trader.get("cancel_if_open_at_or_above")
    elif kind == "at_open":
        order_type, entry = "limit", float(facts["open"])
    elif kind == "at_time":
        found = print_at(bars, trader["time"])
        if found is None:
            return result
        index, entry = found
        order_type = "limit"
        walk = bars.iloc[index:].reset_index(drop=True)
    else:
        raise ValueError(f"{trader.get('id')}: unknown kind {kind!r}")

    qty = trader.get("qty")
    if qty in (None, "all-in"):
        qty = math.floor(capital / entry)  # all-in, whole shares, at the price that fills
    else:
        qty = int(qty)
        if qty * entry > capital:  # the bulletin's size never leans on margin
            qty = math.floor(capital / entry)
    if qty < 1:
        result.note = "not enough capital for one whole share"
        return result
    result.qty = qty
    result.level = round(entry, 4)

    leg = Leg(
        id=result.id, order_type=order_type, qty=qty, entry=entry,
        stop=stop if stop is not None else -math.inf,
        target=target if target is not None else math.inf,
        cancel_if_open_at_or_below=guard_low, cancel_if_open_at_or_above=guard_high,
        expected_trigger_pct=result.expected_trigger_pct,
    )
    outcome = replay(leg, walk, costs, account_usd=capital, adv=adv, volatility=volatility,
                     session_open=facts["open"], session_close=facts["close"])
    result.status = outcome.status
    result.note = outcome.note
    result.fill, result.fill_time = outcome.fill, outcome.fill_time
    result.exit, result.exit_time = outcome.exit, outcome.exit_time
    if outcome.fill is None:
        return result

    result.touched = True
    result.right = expects_met(trader, walk, facts, outcome.fill_time)
    result.pnl = outcome.pnl
    result.winner = outcome.pnl > 0
    result.account = round(capital + outcome.pnl, 2)
    return result


def _hold(printed: Mapping[str, Any], costs: TradingCosts, capital: float, adv: float,
          volatility: float) -> dict[str, float]:
    """Buy the open, sell the close with the same money and the same costs — the
    line the ten traders have to beat, and most days do not."""
    qty = math.floor(capital / printed["open"])
    participation = qty / adv if adv else 0.0
    buy = costs.fill_price("buy", printed["open"], participation, volatility)
    sell = costs.fill_price("sell", printed["close"], participation, volatility)
    pnl = qty * (sell - buy) - 2 * costs.commission(qty)
    return {
        "qty": qty,
        "pnl": round(pnl, 4),
        "move_pct": round((printed["close"] / printed["open"] - 1) * 100, 4),
    }


def bulletin_costs(bulletin: Mapping[str, Any]) -> TradingCosts:
    """The bulletin's own cost schedule: it was written with one, so it settles
    with that one — 5 bps a side and $0.005 a share unless it says otherwise."""
    raw = bulletin.get("costs") or {}
    return TradingCosts(
        spread_bps=float(raw.get("spread_bps", 5.0)),
        commission_per_share=float(raw.get("commission_per_share", 0.005)),
    )


def settle(bulletin: Mapping[str, Any], bars: pd.DataFrame, printed: Mapping[str, Any], *,
           costs: TradingCosts | None = None) -> dict[str, Any]:
    """Settle the ten traders of *bulletin* on one session's tape."""
    costs = costs or bulletin_costs(bulletin)
    facts = session_facts(bulletin, printed)
    capital = float(bulletin.get("capital_usd") or 1000.0)
    reference = bulletin.get("reference") or {}
    adv = float(reference.get("adv") or 0.0)
    volatility = float(reference.get("atr_pct") or 0.0)
    results = [
        settle_trader(trader, bars, facts, costs=costs, capital=capital, adv=adv,
                      volatility=volatility, seat=seat)
        for seat, trader in enumerate(bulletin["traders"], start=1)
    ]
    traded = [item for item in results if item.touched]
    return {
        "version": TOURNAMENT_VERSION,
        "audited_at": datetime.now(NEW_YORK).isoformat(timespec="seconds"),
        "ticker": bulletin.get("ticker"),
        "session": bulletin.get("session"),
        "session_facts": {
            **{key: printed[key] for key in ("open", "high", "low", "close", "volume")},
            "gap_pct": round((facts["open"] / facts["prior_close"] - 1) * 100, 4),
            "range_pct": round((facts["high"] - facts["low"]) / facts["open"] * 100, 4),
            "bars": int(len(bars)),
            "source": "daily print, close from the 16:00 auction",
        },
        "reference": reference,
        "traders": [asdict(item) for item in results],
        "summary": {
            "traders": len(results),
            "armed": sum(1 for item in results if item.armed),
            "traded": len(traded),
            "right": sum(1 for item in traded if item.right),
            "winners": sum(1 for item in traded if item.winner),
            "losers": sum(1 for item in traded if item.winner is False),
            "pnl_total": round(sum(item.pnl for item in traded), 4),
        },
        "benchmarks": {
            "do_nothing": 0.0,
            "hold_open_to_close": _hold(printed, costs, capital, adv, volatility),
        },
    }


# --------------------------------------------------------------------------
# the journal: one line per trader per session, so the ranking has a memory


def journal_rows(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The ten lines one settled bulletin adds to the journal."""
    return [
        {
            "session": result["session"], "ticker": result["ticker"], "seat": item["seat"],
            "trader": item["id"], "name": item["name"], "status": item["status"],
            "armed": item["armed"], "touched": item["touched"], "right": item["right"],
            "winner": item["winner"], "pnl": item["pnl"],
        }
        for item in result["traders"]
    ]


def read_journal(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_journal(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    """Rewrite the blocks the incoming lines belong to, and keep the rest of the
    history: settling a session a second time corrects it, it does not double it.
    A block is one bulletin — one session, one ticker."""
    incoming = [dict(row) for row in rows]
    blocks = {(row["session"], row["ticker"]) for row in incoming}
    kept = [row for row in read_journal(path) if (row["session"], row["ticker"]) not in blocks]
    kept.extend(incoming)
    kept.sort(key=lambda row: (row["session"], row["ticker"], row.get("seat", 0)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in kept), encoding="utf-8")


def leaderboard(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Rank the trader families over every session on record.

    *séances* counts the rows the family sat at — one per ticker per session —
    while *justes* and *gagnants* only count the ones it traded. The streak is
    the longest run of losing trades in the order they were sat: a session
    without a trade neither breaks the run nor extends it, because a trader
    that stayed out did not lose.
    """
    seats: dict[str, dict[str, Any]] = {}
    for row in sorted(rows, key=lambda item: (item["session"], item["ticker"])):
        entry = seats.setdefault(row["trader"], {
            "seat": row.get("seat", 0), "trader": row["trader"], "name": row["name"],
            "sessions": 0, "traded": 0, "right": 0, "winners": 0, "total": 0.0,
            "streak": 0, "run": 0,
        })
        entry["sessions"] += 1
        if not row["touched"]:
            continue
        entry["traded"] += 1
        entry["right"] += 1 if row["right"] else 0
        entry["winners"] += 1 if row["winner"] else 0
        entry["total"] = round(entry["total"] + row["pnl"], 4)
        entry["run"] = entry["run"] + 1 if row["pnl"] < 0 else 0
        entry["streak"] = max(entry["streak"], entry["run"])
    return sorted(seats.values(), key=lambda entry: (-entry["total"], -entry["right"], entry["seat"]))


# --------------------------------------------------------------------------
# terminal


def french_date(session: str) -> str:
    day = date.fromisoformat(session)
    return f"{_DAYS[day.weekday()]} {day.day} {_MONTHS[day.month - 1]} {day.year}"


def price(value: float) -> str:
    """Two decimals, rounded the way a broker prints them — half up, not the
    float's half-to-even, so 123.565 is 123.57 and not 123.56."""
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _yes_no(value: bool | None) -> str:
    return "—" if value is None else ("oui" if value else "non")


def _count(n: int, word: str) -> str:
    """'1 trade', '0 trades' — the plural starts at two."""
    return f"{n} {word if n == 1 else word + 's'}"


def _touched(item: Mapping[str, Any]) -> str:
    if item["status"] in ("no_trade", "not_armed"):
        return "—"
    return "oui" if item["touched"] else "non"


def render(result: Mapping[str, Any]) -> str:
    """The evening page: what the tape did, then the ten bets in the order they
    were written, each with its three words and what it paid."""
    facts = result["session_facts"]
    reference = result.get("reference") or {}
    summary = result["summary"]
    hold = result["benchmarks"]["hold_open_to_close"]
    rule = "  " + "-" * 88
    lines = [
        f"TOURNOI {result['ticker']} — {french_date(result['session'])}",
        "",
        f"  ouverture {price(facts['open'])} · plus haut {price(facts['high'])} · plus bas {price(facts['low'])}"
        f" · clôture {price(facts['close'])}   ({facts['gap_pct']:+.2f} % vs veille, amplitude {facts['range_pct']:.2f} %)",
    ]
    if reference:
        lines.append(
            f"  veille : clôture {price(reference['prior_close'])} · plus bas {price(reference['prior_low'])}"
            f" · plus haut {price(reference['prior_high'])} · ATR {price(reference['atr14'])}"
        )
    lines += [
        "",
        f"  {'#':<3} {'trader':<22} {'son pari':<18} {'touché':<7} {'juste':<6} {'gagnant':<8} {'P&L $':>8} {'compte':>9}",
        rule,
    ]
    for item in result["traders"]:
        pnl = f"{item['pnl']:+.2f}" if item["touched"] else "—"
        lines.append(
            f"  {item['seat']:<3} {item['name']:<22} {item['bet']:<18} {_touched(item):<7}"
            f" {_yes_no(item['right']):<6} {_yes_no(item['winner']):<8} {pnl:>8} {item['account']:>9.2f}"
        )
    lines.append(rule)
    lines.append(
        f"  {_count(summary['armed'], 'armé')} · {_count(summary['traded'], 'trade')} sur {summary['traders']} · "
        f"{_count(summary['right'], 'juste')} · {_count(summary['winners'], 'gagnant')} · total {summary['pnl_total']:+.2f} $"
        f"   (acheter l'ouverture, vendre la clôture : {hold['pnl']:+.2f} $, {hold['move_pct']:+.2f} %)"
    )
    for item in result["traders"]:
        if item["status"] == "cancelled":
            lines.append(f"  annulé {item['id']} : {item['note']}")
    return "\n".join(lines)


def _what_happened(result: Mapping[str, Any], item: Mapping[str, Any]) -> list[str]:
    """The tape's answer to one trader, in the two or three lines the page has
    room for: never a narrative the record cannot support."""
    facts = result["session_facts"]
    status = item["status"]
    if status == "no_trade":
        return ["ne fait rien aujourd'hui — le seul à qui c'est permis."]
    if status == "not_armed":
        return ["la condition écrite avant l'ouverture n'était pas remplie : la question"
                " n'a pas été posée au marché."]
    if status == "cancelled":
        return [f"plan annulé avant l'achat : {item['note']}"]
    if status == "not_triggered":
        written = f"le prix n'est pas venu à {price(item['level'])}" if item.get("level") else \
            "le prix n'est pas venu au niveau écrit"
        return [f"{written} — plus bas {price(facts['low'])}, plus haut {price(facts['high'])}."]
    word = {"stopped": "au stop", "target": "à l'objectif", "closed": "à la clôture"}.get(status, status)
    return [
        f"acheté {price(item['fill'])} à {item['fill_time']}, sorti {word}"
        f" {price(item['exit'])} à {item['exit_time']}.",
        f"{_count(item['qty'], 'action')} · {item['pnl']:+.2f} $ · compte {item['account']:.2f} $",
    ]


def _plan_line(item: Mapping[str, Any]) -> str:
    """The plan the trade was written on — the entry it names, where it cuts,
    where it exits — in one line under the rule. Empty when the bulletin wrote
    no level at all (the spectateur, a gate that never opened)."""
    parts = []
    if item.get("level") is not None:
        parts.append(f"entrée {price(item['level'])}")
    if item.get("stop") is not None:
        parts.append(f"stop {price(item['stop'])}")
    if item.get("target") is not None:
        parts.append(f"objectif {price(item['target'])}")
    return "plan : " + " · ".join(parts) if parts else ""


def render_trader(result: Mapping[str, Any], item: Mapping[str, Any], *,
                  ticker: str | None = None) -> str:
    """One trader in full — the sentence written before the open, then the
    tape's answer, then the three words. The claim is read before the result;
    that order is the point. *ticker* anchors the header on the name the trade
    was taken on, for the page where many names sit next to each other."""
    head = f"{item['seat']}. {item['name'].upper():<{46 if ticker else 56}}écrit avant 9h30"
    lines = [f"{ticker:<6}{head}" if ticker else head, ""]
    if item.get("thesis"):
        lines += textwrap.wrap(f"« {item['thesis']} »", width=76,
                               initial_indent="   ", subsequent_indent="     ")
        lines.append("")
    if item.get("expects"):
        lines += textwrap.wrap(f"J'attends : {item['expects']}", width=76,
                               initial_indent="   ", subsequent_indent="              ")
        lines.append("")
    lines.append("   " + "-" * 72)
    plan = _plan_line(item)
    if plan:
        lines.append("   " + plan)
    for answer in _what_happened(result, item):
        lines += textwrap.wrap(answer, width=76, initial_indent="   ", subsequent_indent="   ")
    lines += ["", f"   touché : {_touched(item)}   ·   juste : {_yes_no(item['right'])}"
                  f"   ·   gagnant : {_yes_no(item['winner'])}"]
    return "\n".join(lines)


def render_leaderboard(entries: Iterable[Mapping[str, Any]]) -> str:
    """The ranking over the sessions on record — one line per trader family.

    A family that never traded shows a dash where a count would be: it cannot
    be right about a move it was never in.
    """
    lines = [
        f"  {'#':<3} {'trader':<22} {'séances':>7} {'justes':>6} {'gagnants':>8}"
        f" {'total $':>9} {'série':>6}",
        "  " + "-" * 70,
    ]
    for entry in entries:
        traded = entry["traded"] > 0
        right = f"{entry['right']:>6}" if traded else f"{'—':>6}"
        winners = f"{entry['winners']:>8}" if traded else f"{'—':>8}"
        lines.append(
            f"  {entry['seat']:<3} {entry['name']:<22} {entry['sessions']:>7}"
            f" {right} {winners} {entry['total']:>+9.2f} {entry['streak']:>6}"
        )
    return "\n".join(lines)


_TRADE_TITLES = {
    "all": "LES TRADES PRIS",
    "justes": "LES TRADES JUSTES — l'attente écrite s'est réalisée",
    "gagnants": "LES TRADES GAGNANTS — ceux qui ont laissé de l'argent",
}
_EXIT_WORDS = {"target": "objectif", "stopped": "stop", "closed": "clôture"}


def trades_taken(results: Iterable[Mapping[str, Any]], only: str = "all"
                 ) -> list[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    """The fills the trade views show, the winners first: every (result, trader)
    pair that touched its level — narrowed to the *justes* or the *gagnants*
    when asked, sorted on the money. A family that never filled has no line."""
    taken = [(result, item) for result in results for item in result["traders"] if item["touched"]]
    if only == "justes":
        taken = [(result, item) for result, item in taken if item["right"]]
    elif only == "gagnants":
        taken = [(result, item) for result, item in taken if item["winner"]]
    taken.sort(key=lambda pair: (-pair[1]["pnl"], pair[0]["ticker"], pair[1]["seat"]))
    return taken


def _trades_footer(taken: Iterable[tuple[Mapping[str, Any], Mapping[str, Any]]]) -> str:
    """The one line under both trade views: how many, how many right, how many
    paid, and the lab money the families started from."""
    taken = list(taken)
    return (
        f"  {_count(len(taken), 'trade')} · {_count(sum(1 for _, item in taken if item['right']), 'juste')}"
        f" · {_count(sum(1 for _, item in taken if item['winner']), 'gagnant')}"
        f" · total {sum(item['pnl'] for _, item in taken):+.2f} $"
        f"   (compte 1000.00 $ par famille au départ)"
    )


def _trade_header(results: list[Mapping[str, Any]], only: str) -> list[str]:
    """The title of a trade view, dated by the session on the page."""
    title = _TRADE_TITLES[only]
    session = results[0]["session"] if results else ""
    return [f"{title} — {french_date(session)}" if session else title, ""]


def _no_trades(only: str) -> str:
    return (
        "  aucun trade : les dix familles sont restées hors du marché." if only == "all"
        else "  aucun : rien de tel ce jour-là."
    )


def render_trades(results: Iterable[Mapping[str, Any]], only: str = "all") -> str:
    """Only the bets that became trades — one line per fill, the winners first.

    The evening page lists the ten families, dashes included, because the
    question there is whether the bet was well written. The question here is
    the other one: what was actually bought, what it was sold at, and whether
    it made money. A family that never filled has no line.
    """
    results = list(results)
    taken = trades_taken(results, only)
    lines = _trade_header(results, only)
    if not taken:
        lines.append(_no_trades(only))
        return "\n".join(lines)
    head = (f"  {'ticker':<7} {'trader':<20} {'achat':<14} {'sortie':<14} {'motif':<9}"
            f" {'P&L $':>8} {'juste':<6} gagnant")
    rule = "  " + "-" * (len(head) - 2)
    lines += [head, rule]
    for result, item in taken:
        bought = f"{price(item['fill'])} {item['fill_time']}"
        sold = f"{price(item['exit'])} {item['exit_time']}"
        lines.append(
            f"  {result['ticker']:<7} {item['name']:<20} {bought:<14} {sold:<14}"
            f" {_EXIT_WORDS.get(item['status'], item['status']):<9} {item['pnl']:>+8.2f}"
            f" {_yes_no(item['right']):<6} {_yes_no(item['winner'])}"
        )
    lines.append(rule)
    lines.append(_trades_footer(taken))
    return "\n".join(lines)


def render_trade_details(results: Iterable[Mapping[str, Any]], only: str = "all") -> str:
    """Each trade in full, the winners first — the ticker it was taken on, the
    sentence written before the open, the plan it rested on, the tape's answer,
    the three words.

    The table says what was bought and whether it paid; this says what the bet
    *was*, on which name, and why it won or came true. One block per trade and
    no family totals: the question is the winning strategies, not the seats.
    """
    results = list(results)
    taken = trades_taken(results, only)
    lines = _trade_header(results, only)
    if not taken:
        lines.append(_no_trades(only))
        return "\n".join(lines)
    for result, item in taken:
        lines.append(render_trader(result, item, ticker=str(result.get("ticker") or "")))
        lines.append("")
    lines.append(_trades_footer(taken))
    return "\n".join(lines)


def settle_session(root: Path, session: str, *, tickers: Iterable[str] | None = None,
                   lookback: int = 30) -> list[dict[str, Any]]:
    """Settle every bulletin of *session*: write each audit next to its bulletin,
    feed the journal, and return the results in file order."""
    folder = root / session
    paths = [path for path in sorted(folder.glob("*.json")) if not path.name.endswith(".audit.json")]
    if tickers:
        wanted = {ticker.upper() for ticker in tickers}
        paths = [path for path in paths if path.stem.upper() in wanted]
    if not paths:
        raise RuntimeError(f"{folder}: no bulletin to settle")

    results = []
    for path in paths:
        bulletin = json.loads(path.read_text(encoding="utf-8"))
        frozen = bulletin.get("session")
        if frozen and frozen != session:
            raise RuntimeError(
                f"{path.name}: the bulletin is for {frozen}, not {session}: a frozen bulletin settles its own session"
            )
        ticker = bulletin["ticker"]
        daily = fetch_bars(ticker, interval="1d", span="1mo", complete_only=False)
        minute = fetch_minute(ticker, days=lookback)
        bars = session_bars(minute, session)
        assert_settled(session, bars)
        result = settle(bulletin, bars, session_print(daily, minute, session))
        path.with_suffix(".audit.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        results.append(result)

    write_journal(root / JOURNAL_FILE, [row for result in results for row in journal_rows(result)])
    return results


def _with_plan_levels(audit: dict[str, Any], folder: Path) -> dict[str, Any]:
    """Complete an audit with the stop and the target its bulletin wrote.

    An audit settled before those two levels were recorded still sits next to
    the bulletin that holds them, and they are the bulletin's own arithmetic on
    the session's reference — so the detail page can print the plan without
    settling the session again. An audit that already carries the fields is
    left exactly as it is on disk.
    """
    traders = audit.get("traders") or []
    if not traders or "stop" in traders[0]:
        return audit
    bulletin_path = folder / f"{audit.get('ticker')}.json"
    if not bulletin_path.exists():
        return audit
    bulletin = json.loads(bulletin_path.read_text(encoding="utf-8"))
    facts = session_facts(audit, audit["session_facts"])
    specs = {spec.get("id"): spec for spec in bulletin.get("traders", [])}
    for item in traders:
        spec = specs.get(item.get("id"))
        if not spec:
            continue
        for name in ("stop", "target"):
            if item.get(name) is None and spec.get(name) is not None:
                item[name] = round(level(spec[name], facts), 4)
    return audit


def read_audits(folder: Path, tickers: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """The settled session as it sits on disk — no fetch, no re-settle, no rewrite.

    Settling a session twice re-reads the provider's latest print and can move a
    cent or two, so reading the page is not settling again: ``--audited`` reads
    the ``*.audit.json`` the session was settled into. An audit that predates
    the plan's own levels is completed from the bulletin beside it, in memory.
    """
    paths = sorted(folder.glob("*.audit.json"))
    if tickers:
        wanted = {ticker.upper() for ticker in tickers}
        paths = [path for path in paths if path.name.split(".")[0].upper() in wanted]
    if not paths:
        raise RuntimeError(f"{folder}: no audit to read — settle the session first")
    return [_with_plan_levels(json.loads(path.read_text(encoding="utf-8")), folder) for path in paths]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tournament", description="settle the ten traders of a session and rank them")
    parser.add_argument("--root", type=Path, default=Path("research/tournament"), help="folder of bulletins")
    parser.add_argument("--session", help="YYYY-MM-DD; default: the newest folder under the root")
    parser.add_argument("--ticker", action="append", help="settle only this ticker (repeatable)")
    parser.add_argument("--lookback", type=int, default=30, help="calendar days of minute bars to fetch (max ~30 at Yahoo)")
    parser.add_argument("--json", action="store_true", help="print the settled objects instead of the page")
    parser.add_argument("--stats", action="store_true", help="print the leaderboard from the journal")
    parser.add_argument("--why", metavar="ID[,ID...]",
                        help="print one trader in full — its sentence next to the result — for these ids, or 'all'")
    parser.add_argument("--trades", nargs="?", const="all", choices=["all", "justes", "gagnants"],
                        metavar="TOUS|JUSTES|GAGNANTS",
                        help="print only the trades taken, the winners first; optionally only the justes or the gagnants")
    parser.add_argument("--detail", action="store_true",
                        help="with the trades, print each one in full — the sentence written before the open, the plan, the fill, the verdicts — instead of the table")
    parser.add_argument("--audited", action="store_true",
                        help="read the audits already on disk instead of settling the session again")
    args = parser.parse_args(argv)

    journal = args.root / JOURNAL_FILE
    if args.stats:
        print(render_leaderboard(leaderboard(read_journal(journal))))
        return 0
    session = args.session or max(folder.name for folder in args.root.iterdir() if folder.is_dir())
    try:
        if args.audited:
            results = read_audits(args.root / session, tickers=args.ticker)
        else:
            results = settle_session(args.root, session, tickers=args.ticker, lookback=args.lookback)
    except (RuntimeError, requests.RequestException) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.trades or args.detail:
        only = args.trades or "all"
        print(render_trade_details(results, only=only) if args.detail
              else render_trades(results, only=only))
        return 0
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        for result in results:
            print(render(result))
            print()
        print(render_leaderboard(leaderboard(read_journal(journal))))
    if args.why:
        wanted = None if args.why.strip().lower() == "all" else {
            part.strip() for part in args.why.split(",") if part.strip()
        }
        for result in results:
            for item in result["traders"]:
                if wanted is None or item["id"] in wanted:
                    print()
                    print(render_trader(result, item))
    return 0


if __name__ == "__main__":
    sys.exit(main())
