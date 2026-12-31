"""Generate the seven standalone Pine v6 Daily_*.pine files in this folder from daily_template.pine.txt.

The Daily_*.pine files are generated: edit the template or this script, then run: python build_pine.py
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE

MAJORS = "EURUSD GBPUSD USDJPY USDCHF USDCAD AUDUSD NZDUSD"
CROSSES = ("EURGBP EURJPY EURCHF EURCAD EURAUD EURNZD GBPJPY GBPCHF GBPCAD GBPAUD GBPNZD "
           "AUDJPY AUDCHF AUDCAD AUDNZD NZDJPY NZDCHF NZDCAD CADJPY CADCHF CHFJPY")


def fx_inputs(cross: bool) -> str:
    listname, listval, label = (("FX_CROSSES", CROSSES, "fx.crosses") if cross else ("FX_MAJORS", MAJORS, "fx.majors"))
    return f'''string G_INST = "Instrument (grids.fx / grids.jpy, tick, trade_plan)"
string fxPairIn = input.string("", "FX pair (blank = chart base + quote currency)", group=G_INST, tooltip="Six-letter pair such as EURUSD, for feeds whose currency fields do not name the pair.")
bool allowOutside = input.bool(false, "Allow pairs outside {label}", group=G_INST, tooltip="The scanner only scores the pairs listed in scanner_config.yaml {label}.")
float fxMajor = input.float(0.0500, "grids.fx.major", group=G_INST)
float fxMid = input.float(0.0250, "grids.fx.mid", group=G_INST)
float fxZoneHw = input.float(0.0015, "grids.fx.zone_half_width", group=G_INST)
float jpyMajor = input.float(5.00, "grids.jpy.major", group=G_INST)
float jpyMid = input.float(2.50, "grids.jpy.mid", group=G_INST)
float jpyZoneHw = input.float(0.15, "grids.jpy.zone_half_width", group=G_INST)
float fxTick = input.float(0.00001, "tick, non-JPY pairs", group=G_INST)
float jpyTick = input.float(0.001, "tick, JPY pairs", group=G_INST)
float fxEntryWidth = input.float(0.0010, "trade_plan.entry_width.fx", group=G_INST)
float jpyEntryWidth = input.float(0.10, "trade_plan.entry_width.jpy", group=G_INST)
float fxStopBuffer = input.float(0.0003, "trade_plan.stop_buffer.fx", group=G_INST)
float jpyStopBuffer = input.float(0.03, "trade_plan.stop_buffer.jpy", group=G_INST)
string {listname} = "{listval}"
string pairCode = str.upper(fxPairIn == "" ? syminfo.basecurrency + syminfo.currency : fxPairIn)
bool pairValid = str.length(pairCode) == 6
string pairBase = ""
string pairQuote = ""
if pairValid
    pairBase := str.substring(pairCode, 0, 3)
    pairQuote := str.substring(pairCode, 3, 6)
// build_universe: JPY grid and tick when JPY is the base or the quote; trade_plan width_key uses the quote
bool pairJpy = pairBase == "JPY" or pairQuote == "JPY"
float gMajor = pairJpy ? jpyMajor : fxMajor
float gMid = pairJpy ? jpyMid : fxMid
float gZone = pairJpy ? jpyZoneHw : fxZoneHw
float gMidZone = na
float gPatternHw = na
float gTick = pairJpy ? jpyTick : fxTick
float entryWidth = pairQuote == "JPY" ? jpyEntryWidth : fxEntryWidth
float stopBuffer = pairQuote == "JPY" ? jpyStopBuffer : fxStopBuffer
bool inUniverse = pairValid and str.contains({listname}, pairCode)
bool instOk = pairValid and (inUniverse or allowOutside)
string instNote = pairValid ? pairCode + " is not in {label}; set the FX pair input or allow outside pairs" : "Cannot read a six-letter pair from the chart; set the FX pair input"'''


def other_inputs(asset: str, major, mid, zone, midzone, pattern, tick_cfd, tick_fut, cfd_name, fut_name, entry, buffer) -> str:
    return f'''string G_INST = "Instrument (grids.{asset}, tick, trade_plan.{asset})"
float gMajor = input.float({major}, "grids.{asset}.major", group=G_INST)
float gMid = input.float({mid}, "grids.{asset}.mid", group=G_INST)
float gZone = input.float({zone}, "grids.{asset}.zone_half_width", group=G_INST)
float midZoneIn = input.float({midzone}, "grids.{asset}.mid_zone_half_width (0 = not set)", minval=0, group=G_INST)
float patternIn = input.float({pattern}, "grids.{asset}.pattern_half_width (0 = not set)", minval=0, group=G_INST)
float tickCfd = input.float({tick_cfd}, "tick, CFD ({cfd_name})", group=G_INST)
float tickFut = input.float({tick_fut}, "tick, futures ({fut_name})", group=G_INST)
float entryWidth = input.float({entry}, "trade_plan.entry_width.{asset}", group=G_INST)
float stopBuffer = input.float({buffer}, "trade_plan.stop_buffer.{asset}", group=G_INST)
float gMidZone = midZoneIn > 0 ? midZoneIn : na
float gPatternHw = patternIn > 0 ? patternIn : na
// other_instruments tick: CFD value unless the chart symbol is a futures contract
float gTick = syminfo.type == "futures" ? tickFut : tickCfd
bool instOk = true
string instNote = ""'''


COMMON_NOT = """//   - COT, headline sentiment, Forex Factory calendar and event risk: cot_points and sentiment_points are 0,
//     so Python's total (technical + overlays) is not output; only technical is.
//   - Ranking across the 34-instrument universe (top 5), same_underlying, rejection_reason, the HTML/JSON/CSV
//     files, Windows toasts (replaced by alertcondition), journal, open-position exit_check.
//   - Dynamics layer (dyn_ fields, logged only in Python), trend line flag (information only), futures roll
//     flag, check_bars OHLC sanity tests (only the 250-bar counts are checked).
//   - Python builds 2H/4H from its last 5,000 1H bars; here they are built from the whole chart history, so
//     ATR/EMA seeds and the swing engines' start state differ at the far left of the window only (decays to
//     nothing long before the latest bar; a swing engine re-synchronises once both sides have committed). The Daily scoring window (400 bars) is reproduced exactly:
//     bias walk, Daily ATR, Daily EMAs, pivots and Weekly are recomputed on that window.
//   - Grade notes and the C3 level labels are reproduced as text in the table; the flags list is not
//     (the cfg-0.19.0 R:R caution is shown in the R:R cell and the rr_caution data-window plot instead).
//   - cfg-0.19.0 split entry ladder (trade_plan.scale_in 38.2/50/61.8) and the in-trade checks (counter
//     swing, tighten, confluences standing, entry_scan_row) are Python-only."""


FILES = [
    dict(name="Daily_FX_Major_A", asset="fx_major", kind="major", grade="A", weekly=False, short=False,
         title="Daily FX Major A (scanner C1-C6)",
         what="USD major (fx.majors). A = C1 + C2 + C3 at 50/61.8 stacked inside the C2 zone + one of C4/C5/C6.\n//   Signal = grade A. C1 = Daily bias + 4H structure; C6 = 4H structure with 2H closes.",
         inputs=fx_inputs(False)),
    dict(name="Daily_FX_Major_B", asset="fx_major", kind="major", grade="B", weekly=False, short=False,
         title="Daily FX Major B (scanner C1-C6)",
         what="USD major (fx.majors). B (cfg-0.19.0) = any 3+ of C1-C6 that is not A.\n//   Signal = grade B; an A row keeps grade A (table says 'not this file's signal'), as in the MQL5 B script.",
         inputs=fx_inputs(False)),
    dict(name="Daily_FX_Cross_A", asset="fx_cross", kind="minor", grade="A", weekly=False, short=False,
         title="Daily FX Cross A (scanner C1-C6)",
         what="Non-USD cross (fx.crosses). A = C1 + C2 + C3 at 50/61.8 stacked + one of C4/C5/C6 (cfg-0.19.0: C4 no\n//   longer required, a missing C4 is a caution). Signal = grade A; any other 3+ is a B shown in the table only.",
         inputs=fx_inputs(True)),
    dict(name="Daily_Gold_A", asset="gold", kind="gold", grade="A", weekly=True, short=True,
         title="Daily Gold A (scanner C1-C6)",
         what="Gold (XAUUSD, GC). C1 = Weekly bias + Daily confirmation (no 4H); C6 = Daily structure with Daily\n//   closes. A = C1 + C2 + C3 at 50/61.8 stacked + C4. Signal = grade A.",
         inputs=other_inputs("gold", "100", "50", "10", "8", "20", "0.01", "0.1", "XAUUSD", "GC", "2.00", "1.00")),
    dict(name="Daily_Gold_B", asset="gold", kind="gold", grade="B", weekly=True, short=True,
         title="Daily Gold B (scanner C1-C6)",
         what="Gold (XAUUSD, GC). C1 = Weekly bias + Daily confirmation (no 4H); C6 = Daily structure with Daily\n//   closes. B (cfg-0.19.0) = any 3+ of C1-C6, not A (no C1 + C2 + C3 is a caution). Signal = grade B.",
         inputs=other_inputs("gold", "100", "50", "10", "8", "20", "0.01", "0.1", "XAUUSD", "GC", "2.00", "1.00")),
    dict(name="Daily_SP500_A", asset="spx", kind="a_only", grade="A", weekly=True, short=True,
         title="Daily SP500 A (scanner C1-C6)",
         what="S&P (SPX500, ES). Weekly + Daily C1, Daily C6. Signal = grade A; since cfg-0.19.0 any other 3+ is a\n//   qualified B with an 'A setups only' caution, shown in the table only (no B file).",
         inputs=other_inputs("spx", "100", "50", "20", "0", "0", "0.1", "0.25", "SPX500", "ES", "5.00", "1.00")),
    dict(name="Daily_Oil_A", asset="oil", kind="a_only", grade="A", weekly=True, short=False,
         title="Daily Oil A (scanner C1-C6)",
         what="Oil (WTI, CL). Weekly + Daily C1, Daily C6. Signal = grade A; since cfg-0.19.0 any other 3+ is a\n//   qualified B with an 'A setups only' caution, shown in the table only (no B file). No short_test (WTI and CL do not carry short_test in the config).",
         inputs=other_inputs("oil", "5.00", "2.50", "1.00", "0", "0", "0.01", "0.01", "WTI", "CL", "1.00", "0.10")),
]


def header(f: dict) -> str:
    gold_extra = ("\n//   - DXY Daily bias context for gold (never grades or blocks in Python)." if f["asset"] == "gold" else "")
    return f"""// ============================================================================================
// {f['name']}  v1.1.0 cfg-0.19.0  (Pine v6 port of the Algo daily scanner, confluences C1-C6)
// UNVERIFIED IN TRADINGVIEW: written to mirror the Python rules line by line; not compiled or run in
// TradingView. Signal-only research port: no orders, no sizing.
//
// Python source mirrored: Development/src/Algo-Scripts-Broker-Test-1/scanner.py (SCANNER_CODE_VERSION
//   0.13.1, working tree 2026-10-23 including the uncommitted owner edits) with scanner_config.yaml
//   config_version cfg-0.14.1 and trade_plan.py (cfg-0.14.0 / cfg-0.14.1); structure definition msema-1
//   (market_structure.py, cfg-0.17.0, 2026-11-08); cfg-0.18.0 (no impulse age limit) and cfg-0.19.0
//   (2026-11-14): a Daily CLOSE beyond the impulse 78.6% kills the setup (invalidate_daily_close_fib;
//   void_beyond_origin off); C4 candles count at the key level zone OR the Fib band 38.2-78.6% +/- ATR width;
//   any 3+ of C1-C6 qualify (A as before, every other 3+ = B, old asset rules are cautions); exactly 2 =
//   developing; R:R below 1:3 is a caution, never a block. Functions mirrored: daily_close_beyond_fib, ema, atr, find_swings (main and
//   internal levels), add_alternating, structure, daily_bias, select_impulse, zone_half_width, nearest_level,
//   level_half_width, in_psych_zone, zone_wick_tests, _prior_trend, _pattern_at, _is_marubozu,
//   candle_signal, chart_pattern, structure_check, weekly_from_daily, weekly_daily_read, grade_setup,
//   _missing_for_b, fib_plan, trade_plan_for, resolve_run (Daily cutoff), resample_utc, completed.
// MQL5 counterpart: mt5/Scripts/{f['name']}.mq5 (generated by mt5/build_scripts.py from
//   mt5/templates/daily.mql; its header says cfg-0.13.0). Where they differ, this file follows Python.
//
// Strategy: {f['what']}
//
// Bars and clock (closed bars only):
//   - Run on a 1-hour chart (any intraday timeframe that divides one hour works). 2H and 4H bars are rebuilt
//     from the chart bars on a 00:00 UTC grid, like resample_utc (bars.intraday_mode resample_1h); TradingView's
//     native 2H/4H follow the venue session and are not used. A bucket completes when a chart bar closes at its
//     end, or when the first bar of a later bucket arrives (weekend or missing bars).
//   - Daily boundary: the scanner's Daily bar is the Forex.com MT5 D1 bar, server clock = New York + 7h (DST
//     aware), so each Daily bar runs 17:00 to 17:00 New York and is stamped at the 17:00 New York instant in
//     UTC (mt5_to_utc). Default "Chart bars aggregated at NY 17:00" reproduces that exactly: each chart bar
//     goes to the server date of (bar time + 7h) in America/New_York. Option "request.security D" takes the
//     symbol's native Daily bar, accepted only once its time_close has passed (lookahead_off, confirmed); it
//     matches where the feed's session splits at 17:00 New York (OANDA FX/CFDs; CME splits 17:00-18:00 New
//     York). The table prints the boundary observed. Chart aggregation needs about 400 trading days of chart
//     history; use the native option when the chart history is shorter.
//   - Scan clock: one scan per completed 2H bar at 2H close + runs.minute (5), like the --daemon schedule.
//     Daily bars are frozen at the latest 00:05 UTC (resolve_run for evening, pre NY and intraday runs);
//     the last 400 completed Daily bars (n_bars_daily_scoring) form the path-dependent scoring window.
//     2H and 4H each need 250 completed bars and Daily 250 (min_completed_bars), else "data check failed".
//   - Indicators: EMA alpha 2/(n+1) seeded with the arithmetic mean of the first n closes; ATR Wilder seeded
//     with the mean of the first n true ranges (no TR on the first bar); seeds use numpy's pairwise summation
//     order. Swings (structure msema-1, market_structure.py): candidate high strictly above `left` bars and at
//     or above `right` bars; confirmed by a move away of max(ATR x mult, fixed ticks), cancelled by a new
//     extreme; main 4/4 ATR x 1.5 / 10 ticks drives bias, C1, C6 and trade plan swings, internal 2/2 ATR x 1.0
//     / 5 ticks drives the C3 impulse and chart patterns; equal highs / lows within 5 ticks are a range.
//   - Rounding: nearest grid level uses Python round() (round half to even) via f_roundEven; rr is rounded to
//     2 decimals and next_grid_level to 10 decimals the same way. Prices are not rounded to the broker tick
//     (Python reports raw floats; the MQL5 report rounds to the broker tick). Ticks are the config ticks,
//     not syminfo.mintick: they size the C3 tolerance max(2 ticks, 0.10 x 4H ATR).
//   - No VWAP or volume is used by C1-C6, so no volume fallback applies.
//
// Not reproduced:
{COMMON_NOT}{gold_extra}
// ============================================================================================"""


def build():
    tpl = (HERE / "daily_template.pine.txt").read_text(encoding="utf-8")
    OUT.mkdir(parents=True, exist_ok=True)
    for f in FILES:
        src = tpl.replace("@@HEADER@@", header(f))
        src = src.replace("@@INST_INPUTS@@", f["inputs"])
        src = src.replace("@@TITLE@@", f["title"]).replace("@@NAME@@", f["name"])
        src = src.replace("@@ASSET@@", f["asset"]).replace("@@KIND@@", f["kind"]).replace("@@GRADE@@", f["grade"])
        src = src.replace("@@WEEKLY@@", "true" if f["weekly"] else "false")
        src = src.replace("@@SHORTTEST@@", "true" if f["short"] else "false")
        src = src.replace("@@SWINGTF@@", '"D"' if f["weekly"] else '"4H"')
        assert "@@" not in src, f["name"]
        (OUT / (f["name"] + ".pine")).write_text(src, encoding="utf-8", newline="\n")
        print("wrote", f["name"], len(src.splitlines()), "lines")


if __name__ == "__main__":
    build()
