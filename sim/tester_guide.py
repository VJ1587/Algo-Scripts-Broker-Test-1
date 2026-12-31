"""Tester explanation for an all-strategy matrix report: what was tested, which scenarios each result went
through, what this run does not test, and how to read and reproduce it.

Built from the report's own manifest and counts, so the text always matches the run it sits in. Inserted once
(idempotent) at the top of matrix.html and written to tester_guide.md beside it. Presentation only: financial
cells and the simulation manifest are not changed.
"""
from pathlib import Path
from html import escape
import json
import re

BEGIN = '<!-- SIM TESTER GUIDE START -->'
END = '<!-- SIM TESTER GUIDE END -->'

STATUS_TEXT = {
    'TESTED_EXPLORATORY': 'Replayed on real history and stress tested. Results are exploratory, never a pass.',
    'NO_TRADES': 'Ran on real history, but the rules never produced a closed trade.',
    'FEATURE_ONLY': 'Context or regime model with no buy/sell direction: described, not traded.',
    'BLOCKED': 'Not run: a required input or adapter is missing (named in the row).',
    'BLOCKED_ROLL': 'Continuous futures without roll-adjusted prices: profit and loss would be wrong, so excluded.',
    'UNSUPPORTED': 'Method and instrument do not fit (for example an equity-only rule on FX).',
}


def guide_sections(report: dict) -> list:
    """[(heading, [lines])] for the tester explanation."""
    m = report.get('manifest', {})
    paths = m.get('bootstrap_paths', '?')
    risks = ', '.join(f'{r:.1%}' for r in m.get('risk_levels', [])) or 'not recorded'
    cost = m.get('cost_r', .05)
    sens = ' and '.join(f'{c:g}R' for c in m.get('cost_sensitivities_r', []) if c != cost) or 'none'
    dd, ruin = m.get('drawdown', .2), m.get('ruin', .5)
    cutoff = str(m.get('cutoff', '?'))[:10]
    subjects = report.get('subjects', [])
    kinds = {}
    for s in subjects:
        kinds[s.get('kind', '?')] = kinds.get(s.get('kind', '?'), 0) + 1
    counts = report.get('counts', {})
    n_hist = len(report.get('datasets', {}))
    return [
        ('What this test is', [
            f"Every strategy, indicator and feature model ({len(subjects)} subjects: {kinds.get('strategy', 0)} "
            f"strategies, {kinds.get('indicator', 0)} indicators, {kinds.get('feature', 0)} features) is crossed with "
            f"every instrument ({len(report.get('instruments', []))} names; {n_hist} have real daily price history).",
            f"Prices are frozen daily bars up to {cutoff} (that day and later excluded, so no unfinished bar is used). "
            "Each frozen file is fingerprinted; a changed file stops the run.",
            "It answers: which methods would have made money on which instruments after costs, and how badly could "
            "the same trades hurt the account in an unlucky order. It is an exploratory screen, not an approval.",
        ]),
        ('Scenarios each tested result goes through', [
            "1. Historical replay. Strategies run their own rules on past bars: signal at the close, fill at the next "
            "open, their own stops, targets, trailing stops and time stops. A stop and target hit in the same bar "
            "counts as the stop.",
            "2. Standard indicator exits. Indicators have no exit of their own, so each is tested with the same "
            "exits: hold 5, 10 or 20 bars, and a 1.5 ATR stop with a 3 ATR target inside 20 bars. Every exit is a "
            "separate attempt and counts toward multiple testing.",
            f"3. Cost scenarios. Results are net of an assumed {cost:g}R round-trip cost per trade, re-run at {sens}. "
            "Real spread, slippage and swap history is not available, so these are not verified broker costs.",
            f"4. Bad-luck order (bootstrap). The trades are reshuffled {paths} times in blocks of 4 consecutive weeks, "
            "keeping the same number of trades. This gives the 5th / 50th / 95th percentile expectancy: the 5th is "
            "the conservative figure used for ranking.",
            f"5. Account risk. Each reshuffled sequence is compounded at {risks} risk per trade. DD breach = share of "
            f"sequences that fall {dd:.0%} from a peak; ruin = share that fall below {ruin:.0%} of starting equity. "
            "Targets: DD breach 5% or less, ruin 1% or less.",
            "6. Chance test (coin flip). The trade results are given random signs many times. If random signs do "
            "as well as the real results, the edge may be luck (formula p-value).",
            "7. Multiple-testing control. Many methods and exits are tried, so some win by chance. The "
            "Benjamini-Hochberg check at 10% false discoveries flags which results survive.",
            "8. Data checks. Malformed or duplicate bars stop an instrument; reconstructed price stretches (USDJPY's "
            "close-only prefix) are cut, not patched; continuous futures without roll adjustment are kept out of "
            "rankings.",
        ]),
        ('Not tested in this run', [
            "Future scenario worlds (simulated crises, volatility shocks), trap/deception tests and present-state "
            "matching exist in the simulator but are not part of this matrix run.",
            "Intraday methods (futures scalp, adaptive scalp, Gold/ES scaling) and the full daily confluence scanner "
            "and BROKER replay: blocked until intraday bars or an adapter exist.",
            "Real broker costs, position sizing, margin and several positions open at once (each result is one "
            "method on one instrument, compounded in sequence).",
            "A sealed hold-out period: all history is used, so good results here still need out-of-sample proof.",
        ]),
        ('How to read the results', [
            f"{k}: {counts.get(k, 0):,} cells. {v}" for k, v in STATUS_TEXT.items()
        ] + ["Every tested cell is graded WATCH. No PASS is possible from this screen."]),
        ('Reproduce this run', [
            f"From Development\\src\\Algo-Scripts-Broker-Test-1: institutional venv python -m sim.matrix --bootstrap "
            f"{paths} --workers 3 --cutoff {cutoff} --output <folder>, then Development venv python -m "
            "sim.matrix_finalize <folder>. Same inputs, code and seed "
            f"({m.get('seed', '?')}) give the same numbers.",
        ]),
    ]


def render_html(sections: list) -> str:
    body = ''.join(f"<h3>{escape(h)}</h3><ul>" + ''.join(f"<li>{escape(x)}</li>" for x in lines) + "</ul>"
                   for h, lines in sections)
    return (f"{BEGIN}<section id='tester-guide'><h2>Tester explanation: what was tested</h2>{body}</section>{END}")


def render_md(sections: list, title: str) -> str:
    out = [f"# {title}", ""]
    for h, lines in sections:
        out += [f"## {h}", ""] + [f"- {x}" for x in lines] + [""]
    return "\n".join(out)


def write_tester_guide(output) -> list:
    output = Path(output)
    report = json.loads((output / 'matrix.json').read_text(encoding='utf-8'))
    sections = guide_sections(report)
    html = (output / 'matrix.html').read_text(encoding='utf-8')
    html = re.sub(re.escape(BEGIN) + r'.*?' + re.escape(END), '', html, flags=re.S)
    heading_end = html.find('</h1>')
    if heading_end < 0:
        raise ValueError('Report has no title heading')
    html = html[:heading_end + 5] + render_html(sections) + html[heading_end + 5:]
    (output / 'matrix.html').write_text(html, encoding='utf-8')
    (output / 'tester_guide.md').write_text(render_md(sections, 'Stress test: tester explanation'), encoding='utf-8')
    return sections


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    write_tester_guide(parser.parse_args().output)
    print('Tester explanation added')
