"""bulletin — write a session's ten families for one ticker, before the open.

The ten rules never change: what a ticker's reference decides is the levels.
This module writes the bulletin those numbers imply from the daily bars that
end the session before — the same hindsight-free construction as
:func:`hedge_fund.paper.plan_audit.auto_levels`, extended to the ten families
of the tournament. A bulletin generated after the fact is a reconstruction,
not a pre-registration, and its ``frozen_note`` says so; one written before the
09:30 ET open on its session is the pre-registration itself and says that.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from hedge_fund.data.sessions import NEW_YORK
from hedge_fund.paper.plan_audit import fetch_bars

BULLETIN_VERSION = 1
CAPITAL_USD = 1000.0
SIZING = "all-in, whole shares: qty = floor(capital_usd / fill price)"
COSTS = {"spread_bps": 5.0, "commission_per_share": 0.005}


def _cents(value: Decimal | float | str) -> float:
    """Round to the cent the way a broker prints it — half up, not half-to-even."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _fr(value: float) -> str:
    """A price as the French sentences write it: 149,94."""
    return f"{value:.2f}".replace(".", ",")


def _num(value: float) -> str:
    """A figure inside a French sentence: -6.73 becomes −6,73."""
    return f"{value:.2f}".replace("-", "−").replace(".", ",")


def reference_of(daily: pd.DataFrame, session: str) -> dict[str, Any]:
    """The reference a bulletin for *session* is written against: the day before.

    Every field is read from the daily bars that end before *session* — the
    close and its 20- and 50-day means, the ATR14 of the fourteen sessions
    before, the five-day move, the average volume of the twenty sessions. No
    bar of the session itself ever enters.
    """
    day = daily["start"].dt.strftime("%Y-%m-%d")
    past = daily[day < session].reset_index(drop=True)
    if len(past) < 50:
        raise RuntimeError(f"{session}: need 50 daily bars before the session, got {len(past)}")
    last = past.iloc[-1]
    close = _cents(float(last["close"]))
    atr_raw = round(float((past["high"] - past["low"]).tail(14).mean()), 4)
    atr = _cents(atr_raw)
    volume = past["volume"]
    adv = int(round(float(volume.tail(20).mean())))
    prior_volume = int(last["volume"]) if pd.notna(last["volume"]) else None
    return {
        "prior_close": close,
        "prior_session": last["start"].strftime("%Y-%m-%d"),
        "prior_open": _cents(float(last["open"])),
        "prior_high": _cents(float(last["high"])),
        "prior_low": _cents(float(last["low"])),
        "atr14": atr,
        "atr14_raw": atr_raw,
        "atr_pct": round(atr / close, 4),
        "adv": adv,
        "prior_volume": prior_volume,
        "volume_ratio_20d": round(prior_volume / adv, 4) if prior_volume and adv else None,
        "mom5_pct": round((close / float(past["close"].iloc[-6]) - 1) * 100, 2),
        "ma20": _cents(float(past["close"].tail(20).mean())),
        "ma50": _cents(float(past["close"].tail(50).mean())),
        "w52_high": _cents(float(past["high"].tail(252).max())),
        "w52_low": _cents(float(past["low"].tail(252).min())),
    }


def build_bulletin(ticker: str, session: str, reference: dict[str, Any], *,
                   capital: float = CAPITAL_USD, frozen_at: str | None = None) -> dict[str, Any]:
    """The ten families of the tournament, anchored on *reference*.

    The levels are the rules' own arithmetic: a dip is so many ATR off the
    prior close, the appui is the prior low, the open families are written
    against the open itself. ``qty`` is all the capital in whole shares at the
    price the order is written at, as the bulletin's own ``sizing`` says.
    """
    close = float(reference["prior_close"])
    atr = float(reference["atr14"])
    low = float(reference["prior_low"])
    ma20 = float(reference["ma20"])
    mom5 = float(reference["mom5_pct"])
    amplitude = round((float(reference["prior_high"]) - low) / float(reference["prior_open"]) * 100, 1)

    close_d = Decimal(str(close))
    atr_d = Decimal(str(atr))
    low_d = Decimal(str(low))

    def off(k: str) -> float:
        return float((close_d + Decimal(k) * atr_d).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    def quantum(k: str) -> float:
        return float((Decimal(k) * atr_d).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    def all_in(entry: float) -> int:
        return math.floor(capital / entry)

    creux, creux_stop = off("-0.5"), off("-1.0")
    profond, profond_stop = off("-0.75"), off("-1.5")
    cassure, cassure_stop, cassure_target = off("0.3"), off("-0.3"), off("1.5")
    appui = _cents(low_d)
    appui_stop = _cents(low_d - Decimal("0.5") * atr_d)
    appui_target = _cents(low_d + Decimal("0.5") * atr_d)
    gap_open = _cents(close_d * Decimal("0.985"))
    trend = close > ma20

    traders: list[dict[str, Any]] = [
        {
            "id": "creux", "name": "Le creux",
            "rule": "limit at prior_close - 0.5 ATR14; stop prior_close - 1.0 ATR; out at the prior close or at 16:00; cancelled if the open is at or below the stop",
            "kind": "limit", "entry": creux, "stop": creux_stop, "target": close,
            "cancel_if_open_at_or_below": creux_stop, "qty": all_in(creux), "armed_today": True,
            "expected_trigger_pct": 45.8,
            "expects": f"le prix touche {_fr(creux)} puis revient à {_fr(close)} avant la clôture",
            "expects_check": {"metric": "target_reached", "value": close},
            "thesis": (
                f"Hier {ticker} a fait {_num(amplitude)} % d'amplitude et a clôturé à {_fr(close)}. "
                f"Un repli de 0,5 ATR ({_fr(quantum('0.5'))}) m'amène à {_fr(creux)} : j'achète là pour le retour sur la clôture d'hier, "
                f"stop à {_fr(creux_stop)}, cible {_fr(close)}."
            ),
        },
        {
            "id": "creux_profond", "name": "Le creux profond",
            "rule": "limit at prior_close - 0.75 ATR14; stop prior_close - 1.5 ATR; out at the prior close or at 16:00; cancelled if the open is at or below the stop",
            "kind": "limit", "entry": profond, "stop": profond_stop, "target": close,
            "cancel_if_open_at_or_below": profond_stop, "qty": all_in(profond), "armed_today": True,
            "expected_trigger_pct": 31.6,
            "expects": f"le prix touche {_fr(profond)} puis revient à {_fr(close)} avant la clôture",
            "expects_check": {"metric": "target_reached", "value": close},
            "thesis": (
                f"Même pari, un cran plus bas : à {_fr(profond)} (−0,75 ATR) le titre a purgé {_fr(quantum('0.75'))} de plus que la clôture d'hier. "
                f"Ce niveau n'est touché que dans 32 % des séances mesurées ; stop {_fr(profond_stop)}, cible {_fr(close)}."
            ),
        },
        {
            "id": "cassure", "name": "La cassure",
            "rule": "buy-stop at prior_close + 0.3 ATR14; stop prior_close - 0.3 ATR; target prior_close + 1.5 ATR; cancelled if the open is at or above the trigger",
            "kind": "stop", "entry": cassure, "stop": cassure_stop, "target": cassure_target,
            "cancel_if_open_at_or_above": cassure, "qty": all_in(cassure), "armed_today": True,
            "expected_trigger_pct": 63.2,
            "expects": f"le prix casse {_fr(cassure)} et monte à {_fr(cassure_target)} avant la clôture",
            "expects_check": {"metric": "target_reached", "value": cassure_target},
            "thesis": (
                f"Si le marché reprend la main, il devra d'abord repasser {_fr(cassure)} (+0,3 ATR). J'achète la cassure à ce niveau, "
                f"stop à {_fr(cassure_stop)} (−0,3 ATR), objectif {_fr(cassure_target)} (+1,5 ATR)."
            ),
        },
        {
            "id": "appui", "name": "L'appui",
            "rule": "limit at the prior session low; stop prior low - 0.5 ATR; target prior low + 0.5 ATR; exit at 16:00 if neither is touched; cancelled if the open is at or below the stop",
            "kind": "limit", "entry": appui, "stop": appui_stop, "target": appui_target,
            "cancel_if_open_at_or_below": appui_stop, "qty": all_in(appui), "armed_today": True,
            "expected_trigger_pct": 47.9,
            "expects": f"le prix touche {_fr(appui)} et rebondit jusqu'à {_fr(appui_target)} avant la clôture",
            "expects_check": {"metric": "target_reached", "value": appui_target},
            "thesis": (
                f"Le plus bas de la veille est {_fr(appui)} (plus bas 52 semaines : {_fr(float(reference['w52_low']))}). "
                f"J'achète l'appui à ce niveau, stop {_fr(appui_stop)} (−0,5 ATR), objectif {_fr(appui_target)} (+0,5 ATR)."
            ),
        },
        {
            "id": "exces", "name": "L'excès de baisse",
            "rule": "if mom5 <= -5 %: buy the open, stop 1.0 ATR below the open, out at 16:00; otherwise no trade",
            "kind": "at_open", "gate": {"metric": "mom5_pct", "op": "<=", "value": -5.0},
            "gate_value_today": mom5, "armed_today": mom5 <= -5.0,
            "stop": {"anchor": "open", "atr_k": -1.0}, "target": None, "exit": "close", "qty": "all-in",
            "expected_trigger_pct": 19.0, "expects": "le prix clôture au-dessus de son ouverture",
            "expects_check": {"metric": "close_above_open"},
            "thesis": (
                f"Sur cinq jours {ticker} a fait {_num(mom5)} %. Ma règle : quand la baisse sur cinq jours atteint 5 %, "
                + (f"j'achète l'ouverture, stop 1 ATR sous l'ouverture ({_fr(quantum('1.0'))}), sortie à la clôture."
                   if mom5 <= -5.0 else "je ne fais rien aujourd'hui : la condition n'est pas remplie.")
            ),
        },
        {
            "id": "scalp", "name": "Le scalp du matin",
            "rule": "buy the open every day; sell at +1 % of the open, stop at -1 % of the open, out at 16:00 otherwise",
            "kind": "at_open", "gate": None, "armed_today": True,
            "stop": {"anchor": "open", "pct": -1.0}, "target": {"anchor": "open", "pct": 1.0},
            "exit": "close", "qty": "all-in", "expected_trigger_pct": 100.0,
            "expects": "le prix prend 1 % au-dessus de l'ouverture avant la clôture",
            "expects_check": {"metric": "target_reached", "value": "open*1.01"},
            "thesis": (
                f"Hier {ticker} a fait {_num(amplitude)} % d'amplitude. J'achète l'ouverture, je vends à +1 %, stop à −1 %, "
                f"et sinon je sors à la clôture. Pas de condition : je pars chaque matin."
            ),
        },
        {
            "id": "suite", "name": "La suite de hausse",
            "rule": "if the prior close is above its 20-day average: buy the open, stop 1.0 ATR below the open, out at 16:00; otherwise no trade",
            "kind": "at_open", "gate": {"metric": "prior_close_above_ma20"}, "gate_value_today": trend,
            "armed_today": trend, "stop": {"anchor": "open", "atr_k": -1.0}, "target": None,
            "exit": "close", "qty": "all-in", "expected_trigger_pct": 56.0, "expects": None, "expects_check": None,
            "thesis": (
                f"Ma règle : acheter l'ouverture seulement si la clôture de la veille est au-dessus de sa moyenne 20 jours. "
                f"Elle est à {_fr(close)} contre une MA20 à {_fr(ma20)} : la condition "
                + ("est remplie." if trend else "n'est pas remplie, je reste en dehors du marché aujourd'hui.")
            ),
        },
        {
            "id": "gap", "name": "Le gap",
            "rule": "if the open gaps down 1.5 % or more (open <= prior_close * 0.985): buy the open, stop 1.0 ATR below the open, target the prior close, out at 16:00; otherwise no trade",
            "kind": "at_open", "gate": {"metric": "gap_pct", "op": "<=", "value": -1.5, "open_below": gap_open},
            "gate_value_today": None, "armed_today": "conditional on the open",
            "stop": {"anchor": "open", "atr_k": -1.0}, "target": {"anchor": "prior_close", "value": close},
            "exit": "close", "qty": "all-in", "expected_trigger_pct": 15.0,
            "expects": f"si le prix ouvre sous {_fr(gap_open)}, il revient à {_fr(close)} avant la clôture",
            "expects_check": {"metric": "target_reached", "value": close},
            "thesis": (
                f"Ma règle : je n'achète qu'un trou d'ouverture d'au moins 1,5 % sous la clôture de la veille, soit une ouverture sous {_fr(gap_open)}. "
                f"Si le prix ouvre sous ce niveau, j'achète l'ouverture, stop 1 ATR sous l'ouverture, cible la clôture d'hier ({_fr(close)})."
            ),
        },
        {
            "id": "retour", "name": "Le retour au-dessus",
            "rule": "at 11:00, if the price is above the day's official open: buy at the 11:00 print, stop 0.5 ATR below the open, target 0.5 ATR above the open, out at 16:00; otherwise no trade",
            "kind": "at_time", "time": "11:00", "gate": {"metric": "price_above_open_at_time"},
            "gate_value_today": None, "armed_today": "conditional on 11:00",
            "stop": {"anchor": "open", "atr_k": -0.5}, "target": {"anchor": "open", "atr_k": 0.5},
            "exit": "close", "qty": "all-in", "expected_trigger_pct": 47.0,
            "expects": "si à 11:00 le prix est au-dessus de l'ouverture, il va jusqu'à 0,5 ATR au-dessus",
            "expects_check": {"metric": "target_reached", "value": "open+0.5*atr"},
            "thesis": (
                "À 11:00, si le prix est repassé au-dessus de l'ouverture du jour, j'achète : la matinée a alors effacé sa baisse. "
                "Stop à 0,5 ATR sous l'ouverture, objectif 0,5 ATR au-dessus, sortie à la clôture sinon."
            ),
        },
        {
            "id": "spectateur", "name": "Le spectateur",
            "rule": "never trades: the one trader allowed to declare no trade",
            "kind": "none", "decision": "no_trade", "armed_today": False, "expected_trigger_pct": 0.0,
            "expects": None, "expects_check": None,
            "thesis": (
                f"Je ne fais rien : aucune règle ne m'appartient. Hier {ticker} a fait {_num(amplitude)} % d'amplitude "
                f"et a clôturé à {_fr(close)}."
            ),
        },
    ]

    now = frozen_at or datetime.now(NEW_YORK).isoformat(timespec="seconds")
    prior_session = reference.get("prior_session")
    moment = datetime.fromisoformat(now)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=NEW_YORK)
    opening = datetime.fromisoformat(f"{session}T09:30:00").replace(tzinfo=NEW_YORK)
    if moment < opening:
        note = (
            f"Ten traders, written before the 09:30 ET open on {session}. Levels come from the "
            f"{prior_session} close ({close:.2f}) and ATR14 {atr:.2f}. Do not edit after 09:30 ET."
        )
    else:
        note = (
            f"The ten families of the tournament, generated on {now[:10]} from the "
            f"{prior_session} close ({close:.2f}) and ATR14 ({atr:.2f}). "
            f"No bar of the {session} session enters the levels: a reconstruction, not a pre-registration."
        )
    return {
        "version": BULLETIN_VERSION,
        "ticker": ticker,
        "session": session,
        "frozen_at": now,
        "frozen_note": note,
        "capital_usd": capital,
        "sizing": SIZING,
        "costs": dict(COSTS),
        "reference": dict(reference),
        "traders": traders,
    }


def write_bulletin(root: Path, ticker: str, session: str, *, capital: float = CAPITAL_USD,
                   force: bool = False, daily: pd.DataFrame | None = None) -> Path:
    """Write ``<root>/<session>/<TICKER>.json``; refuse to overwrite a bulletin already there."""
    folder = root / session
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{ticker.upper()}.json"
    if path.exists() and not force:
        raise FileExistsError(f"{path}: a bulletin is already there (--force to rewrite it)")
    frame = daily if daily is not None else fetch_bars(ticker, interval="1d", span="2y", complete_only=True)
    bulletin = build_bulletin(ticker.upper(), session, reference_of(frame, session), capital=capital)
    path.write_text(json.dumps(bulletin, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bulletin", description="write the ten families for a ticker and a session")
    parser.add_argument("--root", type=Path, default=Path("research/tournament"), help="folder of bulletins")
    parser.add_argument("--session", required=True, help="YYYY-MM-DD — the session the bulletin is for")
    parser.add_argument("--ticker", action="append", required=True, help="ticker (repeatable)")
    parser.add_argument("--capital", type=float, default=CAPITAL_USD, help="lab capital per family")
    parser.add_argument("--force", action="store_true", help="rewrite a bulletin that is already there")
    args = parser.parse_args(argv)

    for ticker in args.ticker:
        try:
            path = write_bulletin(args.root, ticker, args.session, capital=args.capital, force=args.force)
        except (FileExistsError, RuntimeError) as exc:
            print(f"{exc}", file=sys.stderr)
            continue
        bulletin = json.loads(path.read_text(encoding="utf-8"))
        reference = bulletin["reference"]
        print(f"{path}: prior close {reference['prior_close']:.2f}, ATR14 {reference['atr14']:.2f}, "
              f"appui {bulletin['traders'][3]['entry']:.2f}, gap sous {bulletin['traders'][7]['gate']['open_below']:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
