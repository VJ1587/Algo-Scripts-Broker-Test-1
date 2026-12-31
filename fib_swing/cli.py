"""fcs-1 CLI: run the Fibonacci Confluence Swing/Position playbook on completed H1 bars and write a JSON report.

usage: python -m fib_swing --h1 EURUSD_1H.csv --symbol EURUSD [--tf 2H 1H 4H] [--session utc|ny17] --output r.json
Research signals only: no orders, no feed writes.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime

import pandas as pd

from kl_fib import cli as klcli
from kl_fib import position

from . import engine


def main(argv=None):
    p = argparse.ArgumentParser(description=f"{engine.PLAYBOOK} ({engine.VERSION})")
    p.add_argument("--h1", required=True, help="CSV of completed H1 bars (time = bar open)")
    p.add_argument("--symbol", required=True)
    p.add_argument("--tf", nargs="+", default=["2H", "1H", "4H"], choices=list(engine.FREQ))
    p.add_argument("--session", choices=["utc", "ny17"], default="utc")
    p.add_argument("--timezone", help="Timezone for naive CSV timestamps")
    p.add_argument("--asof", help="Timezone-aware decision time (replay)")
    p.add_argument("--partial", type=float, default=engine.DEFAULTS["partial"], help="Share closed at TP1 (playbook 0.5-0.75)")
    p.add_argument("--output", required=True)
    a = p.parse_args(argv)
    try:
        now = pd.Timestamp(a.asof) if a.asof else pd.Timestamp(datetime.now(UTC))
        h1 = klcli.load_h1(a.h1, a.timezone)
        h1 = h1.loc[h1.index + pd.Timedelta(hours=1) <= now]
        if h1.empty:
            raise ValueError("no completed H1 bars at the decision time")
        rep = engine.run(h1, a.symbol, a.session, tuple(a.tf), cfg={"partial": a.partial})
        rep["position"] = position.run(h1, a.symbol, a.session)
        rep.update(symbol=a.symbol, session=a.session, asof=str(now), last_h1=str(h1.index[-1]))
        klcli.atomic_text(a.output, json.dumps(klcli.clean(rep), indent=2, default=str) + "\n")
        print(f"{engine.VERSION} {a.symbol} ({'preferred' if rep['preferred'] else 'any pair'}):")
        for tf, tr in rep["tracks"].items():
            print(f"  swing {tr['summary']}")
        for tf, tr in rep["position"]["tracks"].items():
            print(f"  position {tr['summary']}")
        return 0
    except (ValueError, OSError, KeyError) as exc:
        print(f"ERROR: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
