# The ten-trader tournament — the page you read at the close

The evening page is produced by `hedge_fund.paper.tournament`. The mock-up
below was written to validate the shape; it was built as drawn, and the session
of 2026-12-15 is the first one settled on the tape (`*.audit.json` next to each
bulletin, one line per trader per session in `journal.jsonl`). The numbers of
the mock-up come from the session of Monday 14 December 2026 (NVDA), settled
with the audit's own cost model (5 bps per side, $0.005 a share). The ten
strategies are examples of what the AI would write before the open — they were
**not** written before that open, so the mock-up is of the form, not a
pre-registered plan.

## The rules

1. **Same stock for all ten**, same session (NVDA here).
2. **Everyone starts with $1,000 of paper money.** The real account stays at
   $1,000 and is untouched. Whole shares, no leverage, no shorting — on a cash
   account the only two moves are *buy* and *do nothing*.
3. **Before 09:30 ET** every trader has written his bulletin: the price he
   buys, where he cuts, where he exits, **one sentence saying what he expects
   to see** (a price, before a time), and **why** — two or three lines of
   reasoning. Nothing is edited after the open.
4. **One trader only** may say "I do nothing today". Another can also end the
   day without a trade — but not by choice: the price never came to his level.
   The page tells the two apart.
5. **In the evening** the session is replayed minute by minute. Three words:
   - **touched** — the trade took place
   - **right** — the sentence written before the open came true
   - **winner** — the trade made money

   A trade can be right and lose money; a trade can win without being right.
   Both columns stay.

## The ten, for 14 December

| # | trader | the bet, in one line |
|---|--------|----------------------|
| 1 | Le creux | buy the −0.5 ATR dip at 124.16, target the prior close 127.53, stop 120.78 |
| 2 | Le creux profond | same idea one notch lower: buy 120.78 |
| 3 | La cassure | buy the break above 129.56, stop 125.50, target 137.66 |
| 4 | L'appui | buy the prior low 123.88, out at the close |
| 5 | L'excès de baisse | after −8 % in five days, buy the open and hold to the close |
| 6 | Le scalp du matin | buy the open, out at +1 % (128.58) or −1 % (126.04) |
| 7 | La suite de hausse | buy the open only if the stock is above its 20-day average |
| 8 | Le gap | buy the open only if it gaps down 1.5 % or more |
| 9 | Le retour au-dessus | buy at 11:00 only if the price is above the open |
| 10 | Le spectateur | does nothing — the one allowed |

## The evening page

```
TOURNOI NVDA — lundi 14 décembre 2026

  ouverture 127.31 · plus haut 129.67 (09:36) · plus bas 123.54 (15:59) · clôture 123.62
  veille : clôture 127.53 · plus bas 123.88 · plus haut 128.92 · ATR 6.75

  #   trader                son pari             touché  juste  gagnant    P&L $    compte
  1   Le creux              achat 124.16         oui     non    non       -5.39     994.61
  2   Le creux profond      achat 120.78         non     —      —             —    1000.00
  3   La cassure            achat 129.56         oui     non    non      -29.38     970.62
  4   L'appui               achat 123.88         oui     non    non       -3.15     996.85
  5   L'excès de baisse     achat 127.31         oui     non    non      -26.78     973.22
  6   Le scalp du matin     achat 127.31         oui     oui    oui       +7.92    1007.92
  7   La suite de hausse    achat si tendance    —       —      —             —    1000.00
  8   Le gap                achat si gap         —       —      —             —    1000.00
  9   Le retour au-dessus   achat 11h            oui     non    non      -30.00     970.00
  10  Le spectateur         ne fait rien         —       —      —             —    1000.00

  7 armés · 6 trades sur 10 · 1 juste · 1 gagnant · total -86.78 $   (acheter l'ouverture, vendre la clôture : +4.08 $, +0.32 %)
```

A trader whose gate never opened shows a dash in all three columns — the
question was never asked of the tape. One whose gate opened but whose level the
price never came to shows `non` for *touché* and a dash for the other two: the
answer is known, the verdict does not exist. The P&L column follows the same
rule: a trade that never took place has no result to print, so a dash, not
`0.00`. A cancelled plan (a gap through the stop) is listed under the table
with its reason. The printed page draws a rule above and below the table,
prints the day's amplitude next to the open and the close, and names each bet in
its own code words (`achat 11:00`, `cassure 129.56`); the widths above are the
mock-up's.

## Settling a session

From the repository root, after 16:05 ET:

```bash
../.venv/bin/python -m hedge_fund.paper.tournament --session 2026-12-15
```

It settles every bulletin of the session, writes `<TICKER>.audit.json` next to
each one, replaces that session's block in `journal.jsonl` (settling twice
corrects, it does not double) and prints the pages then the ranking. Add
`--ticker NVDA` to settle one name (repeatable — the twenty of 2026-12-15 were
settled as six then fourteen), `--json` for the objects, `--stats` for the
leaderboard alone, `--why creux,scalp` (or `--why all`) for the lines in full
below, and `--trades` (or `--trades gagnants` / `--trades justes`) for the bets
that actually became trades — what was bought, at what, and whether it paid.
Add `--detail` to read those trades in full instead of as a table: one block per
trade, the sentence written before the open first, the plan under the rule, the
fill, the three words — no seat totals anywhere. `--trades gagnants --detail`
is the winning strategies, name by name.
Add `--audited` to read the `*.audit.json` already on disk instead of settling
again: settling re-reads the provider's latest print (a cent or two), reading
the page does not have to. So `--audited --trades gagnants` is the evening
question asked of the record, not a new settlement of it.
The settlement is `hedge_fund.paper.plan_audit.replay`'s, not a second
one: same pessimistic readings, same cost schedule (the bulletin's). Each
`*.audit.json` carries the sentence that was written before the open
(`expects`, `thesis`), the price the order was written at (`level`) and the two
levels it cut and exited at (`stop`, `target`), so the plan and the verdict
*juste* can be checked from the audit alone. The audits written before those two
fields existed (2026-12-15 and earlier) are completed from the bulletin beside
them when the page is read, in memory — the file on disk is not touched.

Tests: `hedge_fund/paper/test_tournament.py`.

## One line in full — the reasoning next to the result

Printed by `--why <id>`: the sentence written before the open first, the tape's
answer under the rule, the three words last. The command wraps the bulletin's
`thesis` and `expects` as they were written and states what the audit recorded
— the plan it named (its entry, its stop, its target), the fill, the exit, the
size, the money; the prose under the rule in the two blocks below was written
by hand for 14 December, which is where the numbers come from.

```
1. LE CREUX                                                   écrit avant 9h30

   « NVDA a perdu 8 % en cinq jours et clôture à 127,53. Un repli de
     0,5 ATR (3,38 $) l'amène à 124,16, juste au-dessus du plus bas de
     52 semaines (123,88). J'achète là pour un rebond vers la clôture
     de la veille, 127,53. Si le prix ouvre sous 120,78, le plan est
     mort : je ne cours pas après. »

   J'attends : que le prix touche 124,16 puis remonte à 127,53 avant la clôture.

   ---------------------------------------------------------------------------
   plan : entrée 124.16 · stop 120.78 · objectif 127.53
   Ce qui s'est passé : le prix a touché 124,16 à 15:57, trois minutes avant
   la cloche. Le rebond n'a pas eu le temps d'exister ; le prix a fini au
   plus bas du jour, 123,54.
   Sorti à la clôture, 123,62 · 8 actions · -5,39 $

   touché : oui   ·   juste : non   ·   gagnant : non
```

```
6. LE SCALP DU MATIN                                          écrit avant 9h30

   « Le marché vend NVDA depuis cinq jours. Les premières minutes servent
     souvent à rattraper le retard : j'achète à l'ouverture et je sors à
     +1 % (128,58), ou au stop à -1 % (126,04). Je ne garde jamais après
     midi : à 12h je suis sorti, quoi qu'il arrive. »

   J'attends : que le prix fasse +1 % dans les trente minutes qui suivent
              l'ouverture.

   ---------------------------------------------------------------------------
   plan : entrée 127.31 · stop 126.04 · objectif 128.58
   Ce qui s'est passé : acheté 127,31 à 09:30, +1 % touché à 09:31
   (plus haut 128,76). Sorti à 128,58 · 7 actions · +7,92 $

   touché : oui   ·   juste : oui   ·   gagnant : oui
```

## The leaderboard, after n sessions

```
  #   trader                 séances justes gagnants   total $  série
  ----------------------------------------------------------------------
  6   Le scalp du matin            1      1        1     +7.92      0
  2   Le creux profond             1      —        —     +0.00      0
  7   La suite de hausse           1      —        —     +0.00      0
  8   Le gap                       1      —        —     +0.00      0
  10  Le spectateur                1      —        —     +0.00      0
  4   L'appui                      1      0        0     -3.15      1
  1   Le creux                     1      0        0     -5.39      1
  5   L'excès de baisse            1      0        0    -26.78      1
  3   La cassure                   1      0        0    -29.38      1
  9   Le retour au-dessus          1      0        0    -30.00      1
```

Three columns carry the record, not the day: *total $* ranks, *justes* and
*gagnants* only count the trades taken, and *série* is the longest run of losing
trades in the order the family sat — a session without a trade (the dash rows)
neither extends the run nor breaks it, because a trader that stayed out did not
lose.

One session says nothing. 14 December fell 4.8 % from high to low and closed
at the low: every buy lost except the one that left one minute after the open. The
next morning's ranking will look nothing like this — which is why we keep the
journal instead of the winner of the day.

## What the build answered, and what is still open

Answered when the page was built (`hedge_fund/paper/tournament.py`):

1. **This page.** The three words stay, and they are three separate verdicts:
   *touché* = a fill happened, *juste* = the sentence written before the open
   came true (`expects_check`), *gagnant* = the trade made money (`pnl > 0`). A
   trade can be *gagnant* without being *juste* — the MSFT creux of 15 December
   was. `--trades` (or `--trades gagnants` / `--trades justes`) prints the
   fills only, the winners first; `--why` gives the sentence behind one, and
   `--detail` prints each selected trade in full — the sentence, the plan, the
   fill, the three words — with no family table.
2. **The size.** As mocked: `$1,000` of lab capital per family, whole shares,
   all of it — `qty = floor(capital / fill price)`, the fill being the price
   that actually fills, and the bulletin's size is capped so it never leans on
   margin.
3. **The identity of the families.** The ten are fixed rules, the same ten
   every day: the leaderboard's *séances* counts the sessions a family sat at
   (even the spectateur's), so a record builds rather than restarting.

Still open, and to be answered by the journal rather than by the code:

4. **Are the ten families the right ten?** One session cannot say; the ranking
   after twenty can.
5. **Over how many sessions do we declare a strategy good?** The current plan
   says 20. Until then the leaderboard is a record, not a verdict.

## The session files — `<TICKER>.json`, ten traders each

One file per ticker and per session, in `research/tournament/<session>/`, frozen
before 09:30 ET. The ten families are the same ten rules on every ticker; only
the levels move (they are re-derived from that ticker's own prior close and
ATR14). `2026-12-15` holds **twenty** tickers: the six names of the frozen
portfolio in `research/portfolio/` — written before the open, so the lab and the
account read the same tape — and fourteen more whose bulletins were generated
after the close by `hedge_fund.paper.bulletin` (next section). The six, as they
were frozen:

| file | close 14/12 | ATR14 | armed at 09:30 (of the four level orders + at-open) |
|---|---|---|---|
| `NVDA.json` | 123.62 | 6.14 | creux 120.55, creux_profond 119.02, cassure 125.46, appui 123.54, exces, scalp |
| `MSFT.json` | 428.19 | 12.96 | creux 421.71, creux_profond 418.47, cassure 432.08, appui 427.95, exces (mom5 −6.62 %), scalp |
| `AMZN.json` | 253.28 | 6.83 | creux 249.87, creux_profond 248.16, cassure 255.33, appui 250.69, scalp (exces off: mom5 −0.78 %) |
| `JPM.json` | 294.09 | 6.71 | creux 290.74, creux_profond 289.06, cassure 296.10, appui 292.86, exces (mom5 −6.57 %), scalp |
| `XOM.json` | 151.23 | 2.58 | creux 149.94, creux_profond 149.30, cassure 152.00, appui 150.72, exces (mom5 −6.73 %), scalp |
| `WMT.json` | 122.60 | 2.42 | creux 121.39, creux_profond 120.79, cassure 123.33, appui 122.01, scalp (exces off: mom5 −2.48 %) |

`suite` is armed on none of the six (every close is below its MA20); `gap` and
`retour` wait for the open and 11:00; `spectateur` declares no trade.

### The other fourteen — `hedge_fund.paper.bulletin`

The ten rules are arithmetic on the reference, so the bulletin any ticker's
reference implies can be written out: `creux` at prior close − 0.5 ATR14,
`creux_profond` at − 0.75, `cassure` at + 0.3, `appui` at the prior low, the
size `floor(1000 / entry)`. Fed the six references of `2026-12-15`, the
generator reproduces their sixty traders level for level
(`hedge_fund/paper/test_bulletin.py`). Fourteen more names were added to the
session that way:

```bash
../.venv/bin/python -m hedge_fund.paper.bulletin --session 2026-12-15 \
  --ticker AAPL --ticker GOOGL --ticker META --ticker TSLA --ticker AVGO \
  --ticker ORCL --ticker KO --ticker PG --ticker JNJ --ticker CAT \
  --ticker DIS --ticker BAC --ticker PFE --ticker UNH
```

Twenty tickers × ten traders × $1,000 = $200,000 of lab capital — a measuring
grid, not an account. Two things the generator is not. It is not a
pre-registration: a bulletin generated after the close is a reconstruction —
its `frozen_note` says so, and only the six above were written before the open.
And it is not a new rule: the fourteen tickers add no idea, they add names to
the same ten bets. What they buy is volume of evidence — sixty bets gave two
gagnants, two hundred gave eleven.

Tests: `hedge_fund/paper/test_bulletin.py`.

## The first settled session — mardi 15 décembre 2026

Settled after the close, from `research/tournament/2026-12-15/*.audit.json`:

| ticker | gap | range | armés | trades | justes | gagnants | P&L des dix | hold open→close |
|---|---|---|---|---|---|---|---|---|
| AAPL | -0.14 % | 1.73 % | 5 | 4 | 0 | 0 | -29.05 $ | -14.62 $ |
| AMZN | +1.83 % | 3.37 % | 5 | 1 | 0 | 0 | -8.55 $ | -21.92 $ |
| AVGO | +1.24 % | 2.70 % | 6 | 2 | 1 | 1 | +2.47 $ | -5.72 $ |
| BAC | -0.29 % | 2.15 % | 5 | 4 | 2 | 1 | -20.75 $ | +0.54 $ |
| CAT | +0.52 % | 3.06 % | 6 | 4 | 1 | 1 | -13.26 $ | -7.01 $ |
| DIS | +1.27 % | 3.58 % | 6 | 5 | 0 | 0 | -52.52 $ | -30.21 $ |
| GOOGL | +0.84 % | 3.01 % | 6 | 5 | 0 | 1 | -58.68 $ | -19.65 $ |
| JNJ | +0.18 % | 2.08 % | 5 | 3 | 0 | 1 | -10.98 $ | -13.81 $ |
| JPM | -0.90 % | 1.61 % | 6 | 4 | 0 | 0 | -16.76 $ | -4.05 $ |
| KO | +0.02 % | 1.06 % | 5 | 2 | 1 | 1 | +4.49 $ | -2.26 $ |
| META | +2.35 % | 3.07 % | 6 | 2 | 0 | 0 | -22.96 $ | -17.62 $ |
| MSFT | +1.37 % | 3.43 % | 6 | 4 | 0 | 1 | -47.39 $ | -24.43 $ |
| NVDA | -0.39 % | 3.62 % | 6 | 4 | 0 | 0 | -77.55 $ | -32.42 $ |
| ORCL | +4.49 % | 8.45 % | 6 | 2 | 2 | 0 | -11.43 $ | +46.52 $ |
| PFE | -2.40 % | 4.73 % | 6 | 4 | 1 | 1 | -27.96 $ | -26.57 $ |
| PG | -0.23 % | 0.93 % | 6 | 4 | 0 | 1 | -10.21 $ | -3.33 $ |
| TSLA | +3.62 % | 3.56 % | 5 | 1 | 0 | 0 | -8.30 $ | -19.80 $ |
| UNH | +0.39 % | 1.93 % | 6 | 3 | 0 | 1 | -14.83 $ | -7.48 $ |
| WMT | +0.08 % | 2.43 % | 5 | 4 | 0 | 0 | -35.46 $ | -19.79 $ |
| XOM | -1.81 % | 2.68 % | 8 | 5 | 1 | 1 | -33.73 $ | -12.13 $ |
| **vingt** | | | **115** | **67** | **9** | **11** | **-493.42 $** | **-235.76 $** |

The six of the portfolio alone are the row that existed before the fourteen
were added: 36 armés, 22 trades, 1 juste, 2 gagnants, -219.45 $ against
-114.75 $ for the hold. The fourteen newcomers added 45 trades, 8 justes,
9 gagnants and -273.97 $ — the same ratio, four times the material.

The figures are the ones in the audits on disk. The provider revises its daily
print after the close: settling the six a second time, half an hour later, moved
NVDA's open from 123.15 to 123.14 and their total from -219.69 $ to -219.45 $.
So settle a session once and keep the audit; a re-settle re-reads the latest
print and can move a cent or two. The fourteen new audits were written once and
not touched again.

The leaderboard after that one session, twenty seats per family — one per
ticker:

```
  #   trader                 séances justes gagnants   total $  série
  ----------------------------------------------------------------------
  10  Le spectateur               20      —        —     +0.00      0
  9   Le retour au-dessus         20      1        0    -14.76      3
  2   Le creux profond            20      0        1    -27.88      3
  1   Le creux                    20      1        4    -31.41      2
  3   La cassure                  20      0        0    -34.50      3
  8   Le gap                      20      0        0    -35.07      2
  7   La suite de hausse          20      0        0    -38.89      3
  4   L'appui                     20      2        3    -80.76      6
  5   L'excès de baisse           20      0        0   -107.04      7
  6   Le scalp du matin           20      5        3   -123.11     14
```

### The trades themselves — `--trades`

The page above is the ten families, dashes and all. The question the families
exist to answer is a narrower one — what was bought, what it was sold at, and
whether it paid — so `--trades` prints only that, the winners first:

```
LES TRADES PRIS — mardi 15 décembre 2026

  ticker  trader               achat          sortie         motif        P&L $ juste  gagnant
  --------------------------------------------------------------------------------------------
  PFE     L'appui              27.29 09:30    27.77 09:31    objectif    +15.88 oui    oui
  BAC     Le creux             43.77 11:12    44.26 13:07    objectif     +9.56 oui    oui
  XOM     Le scalp du matin    148.49 09:30   149.97 09:31   objectif     +7.96 oui    oui
  AVGO    Le scalp du matin    351.97 09:30   355.96 09:30   objectif     +7.25 oui    oui
  KO      L'appui              92.89 13:00    93.67 14:18    objectif     +6.75 oui    oui
  CAT     Le scalp du matin    534.95 09:30   540.30 09:31   objectif     +4.78 oui    oui
  JNJ     Le creux profond     255.04 10:49   255.67 15:59   clôture      +1.07 non    oui
  PG      Le creux             171.59 13:35   171.84 15:59   clôture      +0.32 non    oui
  MSFT    Le creux             421.71 13:42   422.28 15:59   clôture      +0.26 non    oui
  UNH     L'appui              337.31 11:05   337.76 15:59   clôture      +0.19 non    oui
  GOOGL   Le creux             262.27 15:51   262.57 15:59   clôture      +0.07 non    oui
  AAPL    Le creux profond     327.68 15:59   327.68 15:59   clôture      -1.02 non    non
  ORCL    Le retour au-dessus  106.79 11:00   106.79 11:00   objectif     -1.10 oui    non
  CAT     L'appui              529.79 14:35   528.50 15:59   clôture      -1.85 non    non
  JPM     Le creux             290.74 10:12   290.41 15:59   clôture      -1.92 non    non
  KO      Le scalp du matin    93.45 09:30    93.33 15:59    clôture      -2.26 non    non
  PG      L'appui              172.32 09:30   171.84 15:59   clôture      -3.33 non    non
  PG      Le scalp du matin    172.32 09:30   171.84 15:59   clôture      -3.33 non    non
  JNJ     Le creux             256.54 10:11   255.67 15:59   clôture      -3.43 non    non
  PG      Le retour au-dessus  172.43 11:00   171.84 15:59   clôture      -3.88 non    non
  JPM     L'excès de baisse    291.45 09:30   290.41 15:59   clôture      -4.05 non    non
  JPM     Le scalp du matin    291.45 09:30   290.41 15:59   clôture      -4.05 non    non
  WMT     Le creux profond     120.79 12:59   120.36 15:59   clôture      -4.51 non    non
  AVGO    La suite de hausse   351.97 09:30   349.95 15:59   clôture      -4.78 —      non
  AAPL    Le creux             329.34 10:26   327.68 15:59   clôture      -6.01 non    non
  DIS     Le creux profond     130.44 15:41   129.72 15:59   clôture      -6.04 non    non
  META    Le scalp du matin    673.60 09:30   667.90 09:35   stop         -6.39 non    non
  JPM     L'appui              291.45 09:30   289.51 12:32   stop         -6.75 non    non
  CAT     L'excès de baisse    534.95 09:30   528.50 15:59   clôture      -7.01 non    non
  UNH     L'excès de baisse    341.14 09:30   337.76 15:59   clôture      -7.48 non    non
  UNH     Le scalp du matin    341.14 09:30   337.73 10:57   stop         -7.54 non    non
  XOM     Le creux profond     148.49 09:30   147.36 15:07   stop         -7.72 non    non
  TSLA    Le scalp du matin    375.69 09:30   371.93 09:31   stop         -8.30 non    non
  AMZN    Le scalp du matin    257.91 09:30   255.33 10:00   stop         -8.55 non    non
  JNJ     Le scalp du matin    260.00 09:30   257.40 09:31   stop         -8.63 non    non
  GOOGL   Le scalp du matin    268.84 09:30   266.15 10:13   stop         -8.91 non    non
  BAC     La cassure           44.56 15:00    44.21 15:59    clôture      -8.93 non    non
  CAT     La cassure           537.13 09:30   528.50 15:59   clôture      -9.19 non    non
  DIS     Le creux             131.03 11:00   129.85 15:50   stop         -9.27 non    non
  DIS     L'appui              131.65 10:44   130.47 15:41   stop         -9.27 non    non
  WMT     Le creux             121.39 11:55   120.36 15:59   clôture      -9.31 non    non
  MSFT    Le scalp du matin    434.00 09:30   429.71 10:31   stop         -9.48 non    non
  PFE     Le creux profond     27.29 09:30    27.06 09:33    stop         -9.66 non    non
  XOM     Le retour au-dessus  148.67 11:00   147.20 15:19   stop         -9.79 non    non
  ORCL    Le scalp du matin    103.03 09:30   102.00 09:30   stop        -10.33 oui    non
  DIS     Le scalp du matin    133.89 09:30   132.55 10:00   stop        -10.40 non    non
  BAC     L'appui              44.13 09:30    43.71 11:12    stop        -10.46 non    non
  WMT     L'appui              122.01 10:34   120.80 12:59   stop        -10.75 non    non
  WMT     Le scalp du matin    122.70 09:30   121.47 11:04   stop        -10.89 non    non
  BAC     Le scalp du matin    44.13 09:30    43.69 11:14    stop        -10.93 oui    non
  NVDA    Le scalp du matin    123.14 09:30   121.91 10:10   stop        -10.93 non    non
  AAPL    Le scalp du matin    332.21 09:30   328.89 10:37   stop        -11.00 non    non
  AAPL    L'appui              331.28 09:31   327.95 15:59   stop        -11.02 non    non
  PFE     Le scalp du matin    27.29 09:32    27.02 09:34    stop        -11.21 non    non
  NVDA    Le creux             120.55 10:13   119.22 15:59   clôture     -11.69 non    non
  XOM     L'excès de baisse    148.49 09:30   146.63 15:59   clôture     -12.10 non    non
  XOM     Le gap               148.49 09:30   146.63 15:59   clôture     -12.10 non    non
  GOOGL   L'appui              266.57 10:11   262.25 15:51   stop        -13.80 non    non
  MSFT    L'appui              427.95 10:47   421.47 13:43   stop        -13.84 non    non
  GOOGL   La cassure           269.18 09:30   264.00 13:29   stop        -16.38 non    non
  META    La suite de hausse   673.60 09:30   657.72 15:59   clôture     -16.57 —      non
  DIS     La suite de hausse   133.89 09:30   131.53 10:45   stop        -17.54 —      non
  GOOGL   L'excès de baisse    268.84 09:30   262.57 15:59   clôture     -19.65 non    non
  NVDA    L'appui              123.15 09:30   120.47 10:13   stop        -22.51 non    non
  PFE     Le gap               27.29 09:32    26.69 10:22    stop        -22.98 non    non
  MSFT    L'excès de baisse    434.00 09:30   422.28 15:59   clôture     -24.33 non    non
  NVDA    L'excès de baisse    123.14 09:30   119.22 15:59   clôture     -32.42 non    non
  --------------------------------------------------------------------------------------------
  67 trades · 9 justes · 11 gagnants · total -493.42 $   (compte 1000.00 $ par famille au départ)
```

`--trades gagnants` keeps only the eleven that made money (from PFE's +15.88 $
down to GOOGL's +0.07 $, total +54.10 $) and `--trades justes` the nine whose
written expectation came true (total +29.83 $). Six of the eleven were also
*justes*; five were carried by the close without the sentence ever coming true
(MSFT's creux again, and four more of a few cents). Three of the nine *justes*
lost money anyway — a target reached on a minute that also took the stop, and
costs. The other fifty-six lost. `--trades` alone is the day's answer to "does
any of this make money"; `--why <id>` then shows the sentence that bet was
written from.

### The winning trades in full — `--trades gagnants --detail`

The table is the index; this is the trade. `--detail` prints one block per
selected trade, the winners first: the ticker and the family that took it, the
thesis and the sentence written before the open, the plan the bulletin named
under the rule, the fill and the exit and the money, the three words last. No
seat table, no family totals — the ten seats are the instrument, the winning
trades are the answer.

```
LES TRADES GAGNANTS — ceux qui ont laissé de l'argent — mardi 15 décembre 2026

PFE   4. L'APPUI                                       écrit avant 9h30

   « Le plus bas de la veille est 27,47 (plus bas 52 semaines : 23,62).
     J'achète l'appui à ce niveau, stop 27,17 (−0,5 ATR), objectif 27,77
     (+0,5 ATR). »

   J'attends : le prix touche 27,47 et rebondit jusqu'à 27,77 avant la
              clôture

   ------------------------------------------------------------------------
   plan : entrée 27.47 · stop 27.17 · objectif 27.77
   acheté 27.29 à 09:30, sorti à l'objectif 27.77 à 09:31.
   36 actions · +15.88 $ · compte 1015.88 $

   touché : oui   ·   juste : oui   ·   gagnant : oui

BAC   1. LE CREUX                                      écrit avant 9h30

   « Hier BAC a fait 3,20 % d'amplitude et a clôturé à 44,26. Un repli de
     0,5 ATR (0,50) m'amène à 43,77 : j'achète là pour le retour sur la
     clôture d'hier, stop à 43,27, cible 44,26. »

   J'attends : le prix touche 43,77 puis revient à 44,26 avant la clôture

   ------------------------------------------------------------------------
   plan : entrée 43.77 · stop 43.27 · objectif 44.26
   acheté 43.77 à 11:12, sorti à l'objectif 44.26 à 13:07.
   22 actions · +9.56 $ · compte 1009.56 $

   touché : oui   ·   juste : oui   ·   gagnant : oui

   … les neuf autres gagnants, du +15.88 $ de PFE au +0.07 $ de GOOGL …

  11 trades · 6 justes · 11 gagnants · total +54.10 $   (compte 1000.00 $ par famille au départ)
```

Read from the PFE block: the plan named a buy at 27,47, a stop at 27,17 and an
exit at 27,77; the fill came at 27,29 because the minute tape opened below the
limit; the exit was the target one minute later; the sentence written before
the open — touch 27,47 and rebound to 27,77 — is what the tape then did, so
*juste* and *gagnant* both read oui. Six of the eleven gagnants read that way;
the other five (JNJ, PG, MSFT, UNH, GOOGL) were carried by the close with
*juste* non, from +1.07 $ down to +0.07 $. `--trades justes --detail` asks the
other question — the nine whose sentence came true, three of which lost money
anyway (total +29.83 $).

Two things to read there and not to over-read. Of the twenty names the six of
the portfolio fell all session — each close within 0.4 % of its low — while
ORCL gapped up 4.5 % and never came back; the dip-buy families lost on the
first six and lost again on the fourteen, and the eleven gagnants are six
targets taken in the first minutes and five closes a few cents above the fill.
And the ten did worse than simply holding the open (-493.42 $ against -235.76 $
for twenty flat lines of $1,000): five families per ticker are five copies of
the same bet on the same name, so the grid is not diversified, it is a fan-out.
One session says nothing about a family; the journal and the ranking are the
record, the day is an anecdote.

On the same tape the frozen portfolio of `research/portfolio/2026-12-15.json`
— bought on the 14 December closes, 9 999.40 $ invested in six lines — marks
at 9 799.37 $, or **-2.01 %** (`hedge_fund.portfolio.frozen ... NVDA=119.22
MSFT=422.28 AMZN=250.87 JPM=290.41 XOM=146.63 WMT=120.36`).

## The next session — mercredi 23 décembre 2026, written before the open

The same twenty names, bulletins generated on 22 December at 18:48 ET from the
2026-12-22 close — before the open, so these are the bet and not a reading of
it. Each one carries the pre-registration note (`written before the 09:30 ET
open on 2026-12-23 … Do not edit after 09:30 ET`); the generator reads its own
clock, and a bulletin written after 09:30 would have carried the reconstruction
note instead. One command, twenty names:

```bash
../.venv/bin/python -m hedge_fund.paper.bulletin --session 2026-12-23 \
  --ticker AAPL --ticker AMZN --ticker AVGO --ticker BAC --ticker CAT \
  --ticker DIS --ticker GOOGL --ticker JNJ --ticker JPM --ticker KO \
  --ticker META --ticker MSFT --ticker NVDA --ticker ORCL --ticker PFE \
  --ticker PG --ticker TSLA --ticker UNH --ticker WMT --ticker XOM
```

| ticker | clôture 22/12 | ATR14 | le creux | le creux profond | la cassure | l'appui | le gap sous |
|--------|-------:|------:|--------:|--------:|--------:|--------:|--------:|
| AAPL  | 341.54 |  6.84 | 338.12 | 336.41 | 343.59 | 340.72 | 336.42 |
| AMZN  | 272.83 |  6.08 | 269.79 | 268.27 | 274.65 | 269.88 | 268.74 |
| AVGO  | 388.94 | 14.71 | 381.59 | 377.91 | 393.35 | 378.66 | 383.11 |
| BAC   |  46.53 |  1.01 |  46.03 |  45.77 |  46.83 |  46.25 |  45.83 |
| CAT   | 574.32 | 15.07 | 566.79 | 563.02 | 578.84 | 563.42 | 565.71 |
| DIS   | 132.15 |  2.27 | 131.02 | 130.45 | 132.83 | 131.31 | 130.17 |
| GOOGL | 289.92 |  7.54 | 286.15 | 284.27 | 292.18 | 286.72 | 285.57 |
| JNJ   | 254.42 |  5.30 | 251.77 | 250.45 | 256.01 | 254.17 | 250.60 |
| JPM   | 307.50 |  6.51 | 304.25 | 302.62 | 309.45 | 304.50 | 302.89 |
| KO    |  93.28 |  1.43 |  92.57 |  92.21 |  93.71 |  92.79 |  91.88 |
| META  | 732.04 | 20.97 | 721.56 | 716.31 | 738.33 | 725.08 | 721.06 |
| MSFT  | 458.91 | 11.97 | 452.93 | 449.93 | 462.50 | 455.35 | 452.03 |
| NVDA  | 134.93 |  5.70 | 132.08 | 130.66 | 136.64 | 133.89 | 132.91 |
| ORCL  | 118.06 |  5.18 | 115.47 | 114.18 | 119.61 | 116.13 | 116.29 |
| PFE   |  26.27 |  0.63 |  25.96 |  25.80 |  26.46 |  26.17 |  25.88 |
| PG    | 173.94 |  2.40 | 172.74 | 172.14 | 174.66 | 173.58 | 171.33 |
| TSLA  | 392.16 | 14.18 | 385.07 | 381.53 | 396.41 | 382.68 | 386.28 |
| UNH   | 344.11 |  9.42 | 339.40 | 337.05 | 346.94 | 343.93 | 338.95 |
| WMT   | 122.94 |  2.28 | 121.80 | 121.23 | 123.62 | 121.72 | 121.10 |
| XOM   | 158.67 |  2.56 | 157.39 | 156.75 | 159.44 | 157.79 | 156.29 |

Two gates the reference settles on its own, before any open:

- **L'excès de baisse** is armed for none of the twenty: no name is down 5 % on
  five days (the weakest are PFE −1.20 %, JNJ −0.49 %, KO −0.05 %) — the
  family writes, and watches.
- **La suite de hausse** is armed for ten: close above the 20-day mean —
  AMZN, AVGO, CAT, DIS, GOOGL, META, ORCL, PG, TSLA, XOM.

**Le gap** (ouverture sous la dernière colonne) and **Le retour au-dessus** (à
11:00) stay conditional on the tape; **Le scalp du matin** starts every day;
**Le spectateur** never trades. Settling is the evening's:

```bash
../.venv/bin/python -m hedge_fund.paper.tournament --session 2026-12-23
```
