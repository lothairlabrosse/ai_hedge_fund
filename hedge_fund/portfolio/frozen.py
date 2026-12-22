"""A frozen whole-share allocation: check its invariants and mark it to market.

The file under ``research/portfolio/`` is written before the open and never
edited. After the open there are only two things left to do with it: verify
that the frozen numbers are internally consistent, and value the lines against
later prices. Both live here; neither touches the file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

# Defaults; a file may override them in its own "rules" block.
RULES: dict[str, Any] = {
    "lines": [5, 7],
    "max_weight_pct": 20.0,
    "min_weight_pct": 10.0,
    "min_sectors": 4,
    "min_invested_pct": 99.0,
}
CENT = 0.01


@dataclass(frozen=True)
class Check:
    """One invariant, its verdict, and the number it was judged on."""

    name: str
    ok: bool
    detail: str


def load(path: str | Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def check(alloc: Mapping[str, Any]) -> list[Check]:
    """Every invariant a frozen allocation must satisfy, pass or fail.

    The file is the authority on its own rules; ``RULES`` only fills the gaps.
    """
    rules = {**RULES, **alloc.get("rules", {})}
    lo, hi = rules["lines"]
    capital = float(alloc["capital_usd"])
    positions = list(alloc["positions"])
    checks: list[Check] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append(Check(name, bool(ok), detail))

    shares = [p["shares"] for p in positions]
    add("whole shares", all(isinstance(s, int) and not isinstance(s, bool) and s > 0 for s in shares),
        ", ".join(f"{p['ticker']}:{p['shares']}" for p in positions))

    bad_amt = [p["ticker"] for p in positions if abs(p["amount"] - p["shares"] * p["ref_price"]) > CENT / 2]
    add("amount = shares x ref_price", not bad_amt, "all lines" if not bad_amt else "mismatch: " + ", ".join(bad_amt))

    invested = round(sum(p["amount"] for p in positions), 2)
    declared = float(alloc.get("totals", {}).get("invested_usd", invested))
    add("amounts sum to totals.invested_usd", abs(declared - invested) <= CENT, f"{declared:.2f} vs {invested:.2f}")

    cash = float(alloc.get("cash_usd", 0.0))
    add("invested + cash = capital", abs(invested + cash - capital) <= CENT,
        f"{invested:.2f} + {cash:.2f} vs {capital:.2f}")

    invested_pct = invested / capital * 100
    add(f"invested >= {rules['min_invested_pct']} %", invested_pct >= rules["min_invested_pct"] - 1e-9,
        f"{invested_pct:.2f} %")

    add(f"lines in [{lo}, {hi}]", lo <= len(positions) <= hi, f"{len(positions)} lines")

    weights = [p["amount"] / capital * 100 for p in positions]
    off_band = [f"{p['ticker']} {w:.1f} %" for p, w in zip(positions, weights)
                if not rules["min_weight_pct"] <= w <= rules["max_weight_pct"]]
    add(f"weights in [{rules['min_weight_pct']}, {rules['max_weight_pct']}] %", not off_band,
        "all lines" if not off_band else "off band: " + ", ".join(off_band))

    bad_w = [p["ticker"] for p, w in zip(positions, weights) if abs(p["weight_pct"] - round(w, 2)) > CENT / 2]
    add("weight_pct = amount / capital", not bad_w, "all lines" if not bad_w else "mismatch: " + ", ".join(bad_w))

    tickers = [p["ticker"] for p in positions]
    add("tickers unique", len(set(tickers)) == len(tickers), ", ".join(tickers))

    sectors = {p.get("sector", "") for p in positions}
    add(f"sectors >= {rules['min_sectors']}", "" not in sectors and len(sectors) >= rules["min_sectors"],
        f"{len(sectors)} sectors: " + ", ".join(sorted(s for s in sectors if s)))
    return checks


def value(alloc: Mapping[str, Any], prices: Mapping[str, float]) -> dict[str, Any]:
    """Mark the frozen lines at ``prices``: per-line move, totals, return."""
    capital = float(alloc["capital_usd"])
    rows, market = [], 0.0
    for p in alloc["positions"]:
        px = float(prices[p["ticker"]])
        v = p["shares"] * px
        market += v
        rows.append({
            "ticker": p["ticker"], "shares": p["shares"], "ref_price": p["ref_price"], "price": px,
            "amount": p["amount"], "value": round(v, 2),
            "pnl_usd": round(v - p["amount"], 2),
            "pnl_pct": round((px / p["ref_price"] - 1) * 100, 2),
        })
    total = market + float(alloc.get("cash_usd", 0.0))
    return {
        "positions": rows, "market_value": round(market, 2), "cash_usd": round(float(alloc.get("cash_usd", 0.0)), 2),
        "total_usd": round(total, 2), "return_pct": round((total / capital - 1) * 100, 2),
    }


def _main(argv: list[str]) -> int:
    """Check a frozen file (always) and mark it (only when prices are given)."""
    path = argv[0] if argv else "research/portfolio/2026-12-15.json"
    alloc = load(path)
    checks = check(alloc)
    print(f"{path} — {alloc.get('capital_usd')} $ — frozen_at {alloc.get('frozen_at')}")
    for c in checks:
        print(f"  [{'ok' if c.ok else 'FAIL'}] {c.name}: {c.detail}")
    prices = {}
    for arg in argv[1:]:
        if "=" in arg:
            ticker, px = arg.split("=", 1)
            prices[ticker] = float(px)
    if prices:
        out = value(alloc, prices)
        for r in out["positions"]:
            print(f"  {r['ticker']:6s} {r['shares']:3d} x {r['price']:8.2f} = {r['value']:9.2f}  {r['pnl_pct']:+6.2f} %")
        print(f"  total {out['total_usd']:.2f} $  ({out['return_pct']:+.2f} %)")
    return 0 if all(c.ok for c in checks) else 1


if __name__ == "__main__":
    import sys

    raise SystemExit(_main(sys.argv[1:]))
