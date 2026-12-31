import json

from sim.tester_guide import BEGIN, write_tester_guide


def test_tester_guide_matches_manifest_and_is_inserted_once(tmp_path):
    report = {"manifest": {"bootstrap_paths": 300, "risk_levels": [.005, .01, .02], "cost_r": .05,
                           "cost_sensitivities_r": [.02, .05, .10], "drawdown": .2, "ruin": .5,
                           "cutoff": "2026-10-13T00:00:00Z", "seed": 42},
              "subjects": [{"kind": "strategy"}, {"kind": "indicator"}, {"kind": "indicator"}],
              "instruments": ["EURUSD", "NATGAS"], "datasets": {"EURUSD": {}},
              "counts": {"TESTED_EXPLORATORY": 4, "BLOCKED_ROLL": 2}}
    (tmp_path / "matrix.json").write_text(json.dumps(report), encoding="utf-8")
    (tmp_path / "matrix.html").write_text("<html><body><h1>Matrix</h1><p>cells</p></body></html>", encoding="utf-8")
    write_tester_guide(tmp_path)
    write_tester_guide(tmp_path)                                    # refresh replaces, never duplicates
    html = (tmp_path / "matrix.html").read_text(encoding="utf-8")
    assert html.count(BEGIN) == 1 and html.index(BEGIN) > html.index("</h1>") and "<p>cells</p>" in html
    md = (tmp_path / "tester_guide.md").read_text(encoding="utf-8")
    assert "reshuffled 300 times" in md and "0.5%, 1.0%, 2.0% risk" in md and "up to 2026-10-13" in md
    assert "re-run at 0.02R and 0.1R" in md and "3 subjects: 1 strategies, 2 indicators" in md
    assert "TESTED_EXPLORATORY: 4 cells" in md and "BLOCKED_ROLL: 2 cells" in md and "NO_TRADES: 0 cells" in md
