"""tournament — the ten traders settle on the tape, and the three words stay apart.

Every tape here is hand-built so the P&L can be redone on paper. The cases that
matter are the ones a day of falling prices flatters: a level never touched is
not a 'no', a target printed *before* the fill is not a win, and a trade can be
right without making money or make money without being right.
"""

import json

import pandas as pd
import pytest

from hedge_fund.brokers.costs import TradingCosts
from hedge_fund.data.sessions import NEW_YORK
from hedge_fund.paper.tournament import (
    journal_rows,
    leaderboard,
    main,
    price,
    french_date,
    read_audits,
    render,
    render_leaderboard,
    render_trade_details,
    render_trades,
    render_trader,
    settle,
    write_journal,
)

FREE = TradingCosts(spread_bps=0, commission_per_share=0, impact_coefficient=0, min_trade_pct=0)


def tape(rows, start="2026-12-14 09:30"):
    """One row per minute: (open, high, low, close)."""
    frame = pd.DataFrame(rows, columns=["open", "high", "low", "close"])
    frame["volume"] = 1_000
    frame["start"] = pd.date_range(start, periods=len(rows), freq="1min", tz=NEW_YORK)
    return frame[["start", "open", "high", "low", "close", "volume"]]


def trader(**overrides):
    base = dict(
        id="creux", name="Le creux", kind="limit", entry=124.16, stop=120.78, target=127.53,
        cancel_if_open_at_or_below=120.78, qty=2, expected_trigger_pct=45.8,
        expects_check={"metric": "target_reached", "value": 127.53},
    )
    return {**base, **overrides}


def bulletin(*traders, session="2026-12-14", capital=1000.0, prior_close=127.53, atr=6.75,
             ma20=130.0, mom5=-3.0, prior_low=124.90, ticker="NVDA"):
    return {
        "ticker": ticker, "session": session, "capital_usd": capital,
        "reference": {
            "prior_close": prior_close, "atr14": atr, "atr_pct": round(atr / prior_close, 6),
            "adv": 100_000_000, "ma20": ma20, "mom5_pct": mom5,
            "prior_low": prior_low, "prior_high": prior_close * 1.02,
        },
        "traders": list(traders),
    }


def settled(board, bars, printed, **kwargs):
    result = settle(board, bars, printed, costs=FREE, **kwargs)
    return result, {item["id"]: item for item in result["traders"]}


PRINT = {"open": 126.00, "high": 128.00, "low": 124.00, "close": 127.80, "volume": 1_000}


def test_the_three_words_are_not_the_same_word():
    """Filled, right and paid are three separate verdicts: a trade can make
    money without the sentence written before the open ever coming true."""
    bars = tape([
        (126.00, 128.50, 124.50, 124.80),  # the high is printed BEFORE the fill
        (124.80, 124.90, 124.00, 124.40),  # fills at the limit, 09:31
        (124.40, 125.00, 124.20, 124.90),  # never comes back to 127.53
    ])
    _, seats = settled(bulletin(trader()), bars, {**PRINT, "high": 128.50, "close": 124.90})
    creux = seats["creux"]
    assert creux["status"] == "closed"
    assert creux["touched"] is True          # the level was touched
    assert creux["right"] is False           # the target came before, not after, the fill
    assert creux["winner"] is True           # and the trade still made 1.48
    assert creux["exit"] == 124.90 and creux["fill_time"] == "09:31"
    assert creux["pnl"] == pytest.approx(2 * (124.90 - 124.16), abs=1e-6)


def test_a_target_reached_after_the_fill_settles_at_the_target_and_is_right():
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 125.00, 124.00, 124.50),  # fills 124.16 at 09:31
        (124.60, 128.00, 124.40, 127.80),  # runs through 127.53 at 09:32
    ])
    result, seats = settled(bulletin(trader()), bars, PRINT)
    creux = seats["creux"]
    assert creux["status"] == "target" and creux["exit"] == 127.53
    assert creux["fill"] == 124.16 and creux["fill_time"] == "09:31"
    assert creux["right"] is True and creux["winner"] is True
    assert creux["pnl"] == pytest.approx(2 * (127.53 - 124.16), abs=1e-6)
    assert creux["account"] == pytest.approx(1000.0 + creux["pnl"], abs=0.01)
    assert result["summary"] == {
        "traders": 1, "armed": 1, "traded": 1, "right": 1, "winners": 1, "losers": 0,
        "pnl_total": creux["pnl"],
    }
    assert result["benchmarks"]["hold_open_to_close"]["qty"] == 7  # floor(1000 / 126.00)


def test_a_gap_through_the_stop_cancels_the_plan_and_never_fields_a_verdict():
    bars = tape([
        (120.00, 120.50, 119.00, 119.50),
        (119.50, 121.00, 119.00, 120.80),
    ])
    _, seats = settled(bulletin(trader()), bars, {**PRINT, "open": 120.00, "low": 119.00})
    creux = seats["creux"]
    assert creux["status"] == "cancelled"
    assert creux["touched"] is False
    assert creux["right"] is None and creux["winner"] is None
    assert creux["pnl"] == 0.0 and creux["account"] == 1000.0
    assert "gap through the plan" in creux["note"]


def row_of(page, name):
    """The three verdict columns of one trader's row: (touché, juste, gagnant)."""
    line = next(line for line in page.splitlines() if name in line and "·" not in line)
    return line.split()[-5:-2]  # touché, juste, gagnant (the last two columns are P&L and account)


def test_a_level_the_tape_never_touched_is_a_dash_not_a_no():
    """The price never came: 'non' to *touched*, and nothing to say about the
    other two words. A gate that never opened is '—' to all three."""
    bars = tape([(129.00, 129.50, 128.00, 128.80), (128.80, 129.00, 127.00, 127.50)])
    printed = {**PRINT, "low": 127.00, "high": 129.50}
    result, seats = settled(bulletin(trader()), bars, printed)
    assert seats["creux"]["status"] == "not_triggered"
    assert row_of(render(result), "Le creux") == ["non", "—", "—"]

    gated = trader(id="suite", name="La suite de hausse", kind="at_open",
                   gate={"metric": "prior_close_above_ma20"}, gate_value_today=False, qty="all-in")
    result, seats = settled(bulletin(gated), bars, printed)
    assert seats["suite"]["status"] == "not_armed"
    assert row_of(render(result), "La suite") == ["—", "—", "—"]  # the question was never asked


def test_one_trader_in_full_reads_the_sentence_before_the_result():
    """The claim written before the open comes first, the tape's answer under
    the rule, the three words last — and nothing runs past the page."""
    spoke = trader(
        thesis="J'achète le repli de 0,5 ATR et je sors au retour de la clôture de la veille.",
        expects="que le prix touche 124,16 puis revienne à 127,53 avant la clôture",
    )
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 125.00, 124.00, 124.50),   # fills 124.16 at 09:31
        (124.60, 128.00, 124.40, 127.80),   # runs through the target at 09:32
    ])
    result, seats = settled(bulletin(spoke), bars, PRINT)
    page = render_trader(result, seats["creux"])
    assert page.index("J'achète le repli") < page.index("acheté 124.16") < page.index("touché : oui")
    assert "J'attends : que le prix touche 124,16" in page
    assert "sorti à l'objectif 127.53 à 09:32" in page
    assert "2 actions · +6.74 $ · compte 1006.74 $" in page
    assert "touché : oui   ·   juste : oui   ·   gagnant : oui" in page
    assert all(len(line) <= 76 for line in page.splitlines())


def test_one_trader_in_full_says_the_level_never_came():
    """A level the tape never came to is answered with the day's range, not
    with a verdict the record cannot carry."""
    bars = tape([(129.00, 129.50, 128.00, 128.80), (128.80, 129.00, 127.00, 127.50)])
    result, seats = settled(bulletin(trader()), bars, {**PRINT, "low": 127.00, "high": 129.50})
    page = render_trader(result, seats["creux"])
    assert "le prix n'est pas venu à 124.16 — plus bas 127.00, plus haut 129.50." in page
    assert "touché : non   ·   juste : —   ·   gagnant : —" in page


def test_the_spectateur_stays_in_cash_and_is_scored_as_a_position():
    bars = tape([(126.00, 128.00, 124.00, 127.80)])
    result, seats = settled(
        bulletin(trader(id="spectateur", name="Le spectateur", kind="none", expects_check=None)),
        bars, PRINT,
    )
    spectateur = seats["spectateur"]
    assert spectateur["status"] == "no_trade" and spectateur["armed"] is False
    assert spectateur["bet"] == "ne fait rien"
    assert spectateur["pnl"] == 0.0 and spectateur["account"] == 1000.0
    assert spectateur["right"] is None and spectateur["winner"] is None
    assert result["summary"]["traded"] == 0 and result["summary"]["armed"] == 0


def test_a_gate_read_before_the_open_decides_the_arm_and_nothing_else_does():
    """prior_close above/below its MA20 is a fact of the reference, not of the tape."""
    bars = tape([(126.00, 128.00, 124.00, 127.80)])
    bear = dict(id="suite", name="La suite de hausse", kind="at_open",
                gate={"metric": "prior_close_above_ma20"}, gate_value_today=False,
                stop={"anchor": "open", "atr_k": -1.0}, target=None,
                expects_check=None, qty="all-in")
    _, seats = settled(bulletin(trader(**bear)), bars, PRINT)
    assert seats["suite"]["status"] == "not_armed" and seats["suite"]["armed"] is False
    assert seats["suite"]["pnl"] == 0.0 and seats["suite"]["account"] == 1000.0

    bull = {**bear, "gate_value_today": True}
    _, seats = settled(bulletin(trader(**bull)), bars, PRINT)
    assert seats["suite"]["armed"] is True and seats["suite"]["touched"] is True
    assert seats["suite"]["fill"] == 126.00 and seats["suite"]["qty"] == 7


def test_the_gap_gate_reads_the_official_open_over_the_prior_close():
    gap = dict(id="gap", name="Le gap", kind="at_open",
               gate={"metric": "gap_pct", "op": "<=", "value": -1.5},
               stop={"anchor": "open", "atr_k": -1.0}, target={"anchor": "open", "value": 127.53},
               expects_check={"metric": "target_reached", "value": 127.53}, qty="all-in")
    bars = tape([(125.00, 125.40, 124.80, 125.20), (125.20, 126.00, 125.10, 125.90)])
    below = {**PRINT, "open": 125.00, "high": 126.00, "low": 124.80, "close": 125.90}
    _, seats = settled(bulletin(trader(**gap)), bars, below)  # open 125.00 vs 127.53: -2.0 %
    assert seats["gap"]["armed"] is True and seats["gap"]["fill"] == 125.00
    assert seats["gap"]["status"] == "closed" and seats["gap"]["right"] is False
    assert seats["gap"]["pnl"] == pytest.approx(8 * (125.90 - 125.00), abs=1e-6)

    above = {**PRINT, "open": 127.00, "high": 127.60, "low": 126.80, "close": 127.50}
    _, seats = settled(bulletin(trader(**gap)), tape([(127.00, 127.60, 126.80, 127.50)]), above)
    assert seats["gap"]["status"] == "not_armed"  # -0.4 %: not a hole
    assert seats["gap"]["pnl"] == 0.0


def test_the_eleven_oclock_trader_reads_its_gate_on_the_printed_bar_and_walks_from_there():
    bars = tape([
        (126.00, 126.20, 125.90, 126.10),  # 10:59
        (126.10, 126.40, 126.00, 126.30),  # 11:00 — the print is this bar's open
        (126.30, 127.00, 126.20, 126.90),  # 11:01
    ], start="2026-12-14 10:59")
    retour = dict(id="retour", name="Le retour au-dessus", kind="at_time", time="11:00",
                  gate={"metric": "price_above_open_at_time"},
                  stop={"anchor": "open", "atr_k": -0.5}, target={"anchor": "open", "atr_k": 0.5},
                  expects_check={"metric": "target_reached", "value": "open+0.5*atr"}, qty="all-in")

    below = {**PRINT, "open": 126.50, "high": 127.00, "low": 125.90, "close": 126.90}
    _, seats = settled(bulletin(trader(**retour)), bars, below)  # 126.10 < 126.50
    assert seats["retour"]["status"] == "not_armed"

    above = {**PRINT, "open": 125.00, "high": 127.00, "low": 124.90, "close": 126.90}
    _, seats = settled(bulletin(trader(**retour)), bars, above)
    seat = seats["retour"]
    assert seat["armed"] is True and seat["fill"] == 126.10 and seat["fill_time"] == "11:00"
    assert seat["status"] == "closed" and seat["exit"] == 126.90  # 128.375 was never reached
    assert seat["right"] is False and seat["winner"] is True
    assert seat["qty"] == 7  # floor(1000 / 126.10)
    assert seat["pnl"] == pytest.approx(7 * (126.90 - 126.10), abs=1e-6)


def test_the_open_trader_buys_the_official_open_and_leaves_at_its_anchored_target():
    bars = tape([
        (125.00, 125.40, 124.80, 125.20),
        (125.20, 126.60, 125.10, 126.40),  # open*1.01 = 126.25 is reached
    ])
    scalp = dict(id="scalp", name="Le scalp du matin", kind="at_open", gate=None,
                 stop={"anchor": "open", "pct": -1.0}, target={"anchor": "open", "pct": 1.0},
                 expects_check={"metric": "target_reached", "value": "open*1.01"}, qty="all-in")
    printed = {**PRINT, "open": 125.00, "high": 126.60, "low": 124.80, "close": 126.40}
    result, seats = settled(bulletin(trader(**scalp)), bars, printed)
    seat = seats["scalp"]
    assert seat["fill"] == 125.00 and seat["fill_time"] == "09:30"
    assert seat["status"] == "target" and seat["exit"] == 126.25
    assert seat["right"] is True and seat["winner"] is True
    assert seat["qty"] == 8 and seat["pnl"] == pytest.approx(8 * (126.25 - 125.00), abs=1e-6)
    assert seat["bet"] == "achat ouverture"
    assert result["session_facts"]["gap_pct"] == pytest.approx((125.00 / 127.53 - 1) * 100, abs=1e-3)


def test_the_bulletins_size_never_leans_on_margin():
    bars = tape([(126.00, 128.00, 124.00, 127.80), (124.80, 127.60, 124.70, 127.50)])
    printed = {**PRINT, "high": 128.00, "low": 124.00, "close": 127.50}
    _, seats = settled(bulletin(trader(qty=20)), bars, printed)  # 20 x 124.16 = 2483 > 1000
    assert seats["creux"]["qty"] == 8  # floor(1000 / 124.16)
    _, seats = settled(bulletin(trader(qty="all-in")), bars, printed)
    assert seats["creux"]["qty"] == 8


def test_the_journal_replaces_a_session_instead_of_doubling_it(tmp_path):
    path = tmp_path / "journal.jsonl"
    first = settle(bulletin(trader(), session="2026-12-14"),
                   tape([(126.00, 126.10, 124.50, 124.80), (124.80, 125.00, 124.00, 124.50),
                         (124.60, 128.00, 124.40, 127.80)]), PRINT, costs=FREE)
    second = settle(bulletin(trader(id="appui", name="L'appui"), session="2026-12-15"),
                    tape([(126.00, 128.00, 124.00, 127.80)], start="2026-12-15 09:30"),
                    PRINT, costs=FREE)
    rows = journal_rows(first) + journal_rows(second)
    assert len(journal_rows(first)) == 1 and rows[0]["session"] == "2026-12-14"
    write_journal(path, rows)
    write_journal(path, rows)  # settle both sessions a second time
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2  # one line per trader per session, not four
    assert [row["session"] for row in lines] == ["2026-12-14", "2026-12-15"]
    assert lines[0]["trader"] == "creux" and lines[0]["status"] == "target"


def test_the_leaderboard_ranks_over_every_session_on_record():
    rows = [
        {"session": "2026-12-14", "ticker": "NVDA", "seat": 1, "trader": "creux", "name": "Le creux",
         "touched": True, "right": False, "winner": False, "pnl": -5.0},
        {"session": "2026-12-15", "ticker": "NVDA", "seat": 1, "trader": "creux", "name": "Le creux",
         "touched": False, "right": None, "winner": None, "pnl": 0.0},
        {"session": "2026-12-16", "ticker": "NVDA", "seat": 1, "trader": "creux", "name": "Le creux",
         "touched": True, "right": True, "winner": False, "pnl": -3.0},
        {"session": "2026-12-16", "ticker": "MSFT", "seat": 2, "trader": "scalp",
         "name": "Le scalp du matin", "touched": True, "right": True, "winner": True, "pnl": 10.0},
    ]
    board = leaderboard(rows)
    creux = {entry["trader"]: entry for entry in board}["creux"]
    assert creux["sessions"] == 3 and creux["traded"] == 2
    assert creux["right"] == 1 and creux["winners"] == 0
    assert creux["total"] == pytest.approx(-8.0)
    assert creux["streak"] == 2  # the untraded session neither breaks nor extends the run
    assert board[0]["trader"] == "scalp"  # the ranking is money, not the last session
    assert len(render_leaderboard(board).splitlines()) == 2 + len(board)  # header, rule, one line per family


def test_the_trades_view_lists_only_the_bets_that_became_trades_and_the_winners_first():
    """Ten families on the evening page, only the fills on this one: the
    question here is what was bought and whether it paid, so a level the tape
    never came to has no line at all — and the money is read from the top."""
    hit = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 125.00, 124.00, 124.50),   # fills 124.16 at 09:31
        (124.60, 128.00, 124.40, 127.80),   # runs through 127.53 at 09:32
    ])
    won, _ = settled(bulletin(trader()), hit, PRINT)                      # +6.74, objectif
    loss, _ = settled(
        bulletin(trader(id="appui", name="L'appui")),
        tape([(126.00, 126.10, 124.50, 124.80),
              (124.80, 125.00, 124.00, 124.50),
              (124.60, 125.00, 120.00, 120.50)]),                         # stopped at 120.78
        {**PRINT, "low": 120.00, "close": 120.50},
    )
    missed, _ = settled(
        bulletin(trader(id="approfondi", name="Le creux profond", entry=120.00)),
        tape([(129.00, 129.50, 128.00, 129.20)]),
        {**PRINT, "open": 129.00, "high": 129.50, "low": 128.00, "close": 129.20},
    )
    page = render_trades([missed, loss, won])
    assert page.splitlines()[0] == "LES TRADES PRIS — lundi 14 décembre 2026"
    assert "Le creux profond" not in page  # never filled: nothing to show
    assert page.index("Le creux") < page.index("L'appui")  # +6.74 above -6.76
    assert "objectif" in page and "stop" in page
    assert "2 trades · 1 juste · 1 gagnant · total -0.02 $" in page


def test_the_trades_view_can_ask_for_the_justes_or_the_gagnants_apart():
    """Money without right: a trade can close above its entry and still have
    missed the level its sentence named — the two filters are not one."""
    bars = tape([
        (126.00, 128.50, 124.50, 124.80),   # the high is printed BEFORE the fill
        (124.80, 124.90, 124.00, 124.40),   # fills 124.16 at 09:31
        (124.40, 125.00, 124.20, 124.90),   # never comes back to 127.53
    ])
    result, seats = settled(bulletin(trader()), bars, {**PRINT, "high": 128.50, "close": 124.90})
    assert seats["creux"]["winner"] is True and seats["creux"]["right"] is False
    winners = render_trades([result], only="gagnants")
    justes = render_trades([result], only="justes")
    assert "Le creux" in winners and "+1.48" in winners
    assert "1 trade · 0 justes · 1 gagnant · total +1.48 $" in winners
    assert "Le creux" not in justes and "aucun" in justes


def test_the_detail_view_reads_one_whole_bet_per_trade_and_no_family_totals():
    """The table says what was bought; the detail says what the bet was: the
    name it was taken on, the sentence written before the open, the plan it
    rested on, the fill and the three words — one block per trade asked for,
    winners first, and no seat table anywhere."""
    spoke = trader(thesis="J'achète le repli de 0,5 ATR et je sors au retour de la clôture.",
                   expects="que le prix touche 124,16 puis revienne à 127,53 avant la clôture")
    won, _ = settled(bulletin(spoke), tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 125.00, 124.00, 124.50),   # fills 124.16 at 09:31
        (124.60, 128.00, 124.40, 127.80),   # runs through 127.53 at 09:32
    ]), PRINT)
    right_loser, _ = settled(
        bulletin(trader(id="appui", name="L'appui",
                        expects_check={"metric": "target_reached", "value": 126.00})),
        tape([
            (126.00, 126.10, 124.50, 124.80),
            (124.80, 125.00, 124.00, 124.50),   # fills 124.16 at 09:31
            (124.60, 126.50, 124.40, 126.20),   # 126.00 printed after the fill: right
            (126.00, 126.10, 120.00, 120.50),   # stopped at 120.78: not a winner
        ]),
        {**PRINT, "high": 126.50, "low": 120.00, "close": 120.50},
    )
    lucky, _ = settled(
        bulletin(trader(id="hasard", name="Le hasard")),
        tape([
            (126.00, 128.50, 124.50, 124.80),   # the high comes BEFORE the fill
            (124.80, 124.90, 124.00, 124.40),   # fills 124.16 at 09:31
            (124.40, 125.00, 124.20, 124.90),   # never comes back to 127.53
        ]),
        {**PRINT, "high": 128.50, "close": 124.90},
    )

    winners = render_trade_details([won, right_loser, lucky], only="gagnants")
    assert winners.splitlines()[0] == "LES TRADES GAGNANTS — ceux qui ont laissé de l'argent — lundi 14 décembre 2026"
    assert "P&L $" not in winners  # the seat table is not what this page answers
    assert winners.index("« J'achète le repli") < winners.index("acheté 124.16")  # the claim before the answer
    assert "NVDA  1. LE CREUX" in winners and "L'APPUI" not in winners
    assert "plan : entrée 124.16 · stop 120.78 · objectif 127.53" in winners
    assert "touché : oui   ·   juste : oui   ·   gagnant : oui" in winners
    assert "2 trades · 1 juste · 2 gagnants · total +8.22 $" in winners
    assert "LE HASARD" in winners  # money without right: +1.48, and never right

    justes = render_trade_details([won, right_loser, lucky], only="justes")
    assert "L'APPUI" in justes and "LE HASARD" not in justes
    assert "2 trades · 2 justes · 1 gagnant · total -0.02 $" in justes  # one of the two was right and lost

    assert "aucun : rien de tel ce jour-là." in render_trade_details([lucky], only="justes")


def test_the_plan_line_names_the_stop_and_the_target_and_stays_off_the_spectateur():
    """The two levels the bulletin wrote are kept with the trade and printed
    under the rule; a trader that wrote none — the spectateur — gets no line."""
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 125.00, 124.00, 124.50),
        (124.60, 128.00, 124.40, 127.80),
    ])
    result, seats = settled(
        bulletin(trader(), trader(id="spectateur", name="Le spectateur", kind="none", expects_check=None)),
        bars, PRINT,
    )
    assert seats["creux"]["stop"] == 120.78 and seats["creux"]["target"] == 127.53
    page = render_trader(result, seats["creux"])
    assert "plan : entrée 124.16 · stop 120.78 · objectif 127.53" in page
    assert "plan :" not in render_trader(result, seats["spectateur"])
    assert all(len(line) <= 76 for line in render_trader(result, seats["creux"], ticker="NVDA").splitlines())


def test_an_audit_without_the_plan_levels_takes_them_from_the_bulletin_beside_it(tmp_path):
    """The sessions settled before the stop and the target were recorded still
    carry the bulletin that wrote them: the page reads the plan from it, in
    memory, and the audit file on disk is left exactly as it was."""
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 125.00, 124.00, 124.50),
        (124.60, 128.00, 124.40, 127.80),
    ])
    board = bulletin(trader())
    result, _ = settled(board, bars, PRINT)
    old = json.loads(json.dumps(result))
    for item in old["traders"]:
        del item["stop"], item["target"]
    folder = tmp_path / "2026-12-14"
    folder.mkdir()
    (folder / "NVDA.audit.json").write_text(json.dumps(old), encoding="utf-8")
    (folder / "NVDA.json").write_text(json.dumps(board), encoding="utf-8")

    creux = read_audits(folder)[0]["traders"][0]
    assert creux["stop"] == pytest.approx(120.78, abs=1e-4)
    assert creux["target"] == pytest.approx(127.53, abs=1e-4)
    assert creux["stop"] == result["traders"][0]["stop"]  # the bulletin's arithmetic, same cent
    assert (folder / "NVDA.audit.json").read_text(encoding="utf-8") == json.dumps(old)

    (folder / "NVDA.audit.json").write_text(json.dumps(result), encoding="utf-8")  # an audit that carries them
    assert read_audits(folder)[0]["traders"][0] == result["traders"][0]


def test_the_command_line_prints_the_winning_trades_in_full(tmp_path, capsys):
    """`--trades gagnants --detail` is the evening question answered on the
    record already on disk: no settle, no seat table, one block per trade."""
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 125.00, 124.00, 124.50),
        (124.60, 128.00, 124.40, 127.80),
    ])
    result, _ = settled(
        bulletin(trader(thesis="J'achète le repli de 0,5 ATR et je sors au retour de la clôture.",
                        expects="que le prix touche 124,16 puis revienne à 127,53 avant la clôture")),
        bars, PRINT,
    )
    folder = tmp_path / "2026-12-14"
    folder.mkdir()
    (folder / "NVDA.audit.json").write_text(json.dumps(result), encoding="utf-8")

    assert main(["--root", str(tmp_path), "--session", "2026-12-14", "--audited",
                 "--trades", "gagnants", "--detail"]) == 0
    page = capsys.readouterr().out
    assert "NVDA  1. LE CREUX" in page
    assert "J'attends : que le prix touche 124,16" in page
    assert "plan : entrée 124.16 · stop 120.78 · objectif 127.53" in page
    assert "touché : oui   ·   juste : oui   ·   gagnant : oui" in page
    assert "P&L $" not in page and "1 trade · 1 juste · 1 gagnant" in page


def test_the_page_prints_the_french_date_and_a_half_up_price():
    assert french_date("2026-12-15") == "mardi 15 décembre 2026"
    assert price(123.565) == "123.57" and price(119.22) == "119.22"


def test_an_audited_session_reads_from_disk_without_settling_again(tmp_path):
    """--audited reads the *.audit.json a session was settled into: no fetch, no
    re-settle, no rewrite of the record."""
    bars = tape([
        (126.00, 126.10, 124.50, 124.80),
        (124.80, 125.00, 124.00, 124.50),
        (124.60, 128.00, 124.40, 127.80),
    ])
    result, _ = settled(bulletin(trader()), bars, PRINT)
    folder = tmp_path / "2026-12-14"
    folder.mkdir()
    (folder / "NVDA.audit.json").write_text(json.dumps(result), encoding="utf-8")
    (folder / "NVDA.json").write_text("{}", encoding="utf-8")     # a bulletin, not an audit
    read = read_audits(folder)
    assert [item["ticker"] for item in read] == ["NVDA"]
    assert read[0]["summary"] == result["summary"]
    assert read_audits(folder, tickers=["nvda"]) == read
    with pytest.raises(RuntimeError):
        read_audits(folder, tickers=["XOM"])


def test_the_page_names_what_was_cancelled_and_keeps_dashes_for_the_untouched():
    bars = tape([(129.00, 129.50, 128.00, 128.80)])
    printed = {**PRINT, "open": 129.00, "high": 129.50, "low": 128.00, "close": 128.80}
    result, seats = settled(
        bulletin(trader(), trader(id="creux2", name="Le creux profond", entry=126.00, target=None,
                                  expects_check=None)), bars, printed,
    )
    assert seats["creux"]["status"] == "not_triggered"
    assert seats["creux2"]["status"] == "not_triggered"
    page = render(result)
    assert "TOURNOI NVDA — lundi 14 décembre 2026" in page
    assert "0 trades sur 2" in page and "—" in page
    cancelled, _ = settled(bulletin(trader()), tape([(120.00, 120.50, 119.00, 119.50)]),
                           {**PRINT, "open": 120.00, "low": 119.00})
    assert "annulé creux" in render(cancelled)
