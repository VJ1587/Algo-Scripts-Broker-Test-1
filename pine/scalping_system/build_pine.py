"""Generate the five scalping_system Pine v6 ports from one shared core.

The scalp_*.pine files next to this script are generated: edit here, then rebuild.
Run: python build_pine.py <output_dir>   (e.g. this folder)
"""
import sys
from pathlib import Path

CORE = r'''// ============================================================================================
// scalp_@NAME@  mirrors scalping_system 1.0.0 (pyproject), strategy '@NAME@' config version '@CFGVER@'@VERNOTE@
// Python source (Development/src/Algo-Scripts-Broker-Test-1/scalping_system/):
//   src/scalping/strategies/@NAME@/strategy.py + config.yaml        (method rules and defaults)
//   src/scalping/strategy_support.py                                  (preflight, arm, confirmation, emit)
//   src/scalping/indicators.py, data.py closed_resample, adaptation/{features,profile,regime,policy}.py
//   src/scalping/cli.py run() bar loop                                (when a decision is evaluated)
// UNVERIFIED IN TRADINGVIEW: written to mirror the Python rules line by line; it has not been
// compiled or run in TradingView. Research port only: no orders, no broker connection.
//
// METHOD: @SUMMARY@
// MODES: legacy_static, fixed_atr and adaptive. adaptive is reproduced: the instrument profile is
//   built from chart bars exactly as adaptation/profile.py does (last profile_sessions complete,
//   gap-free prior sessions; per 30-minute bucket median of per-session median setup ATR). It needs
//   profile_sessions (20) complete sessions of 1m history before it is ready (NOT_READY_PROFILE
//   until then), which may exceed the 1m history your TradingView plan loads.
// SETUP BARS: use a 1-minute chart. The 5m setup bars are built here by explicit bucketing of the
//   1m bars, not by request.security. Python's closed_resample buckets by offset from the session
//   start, drops any 5m bar with a missing, extra or break-straddling 1m component or one that ends
//   after the session end, and flags missing_before for gaps since the previous kept setup bar.
//   A TradingView 5m feed aggregates whatever trades exist, cannot see a missing minute and does not
//   align to the session start, so it would not reproduce those rules. A setup bar becomes visible on
//   the close of its fifth 1m bar (available_at = close_time), which is causal.
// INDICATORS: explicit code, not ta.*: Wilder RMA seeded by the arithmetic mean of the first 14
//   valid inputs and reset by a missing input (indicators.wilder); EMA = pandas ewm(span,
//   adjust=False) seeded with the first close and hidden until n observations; pandas rolling
//   mean/sum reproduced with its Kahan add/remove algorithm (stochastic K/D, efficiency-ratio
//   denominator); RSI/ADX/stochastic/VWAP/ER/slope/gap_atr as indicators.py.
// OUTPUT: plots named like the Python columns (indicators.csv row of the latest closed setup bar:
//   ema9..ema200, atr, rsi, adx, stoch, stoch_d, vwap, er, slope, gap_atr, baseline,
//   volatility_ratio, spread, spread_atr, regime, volatility_flag, effective_atr, scale_raw,
//   distance_<coefficient>_ticks) plus the decision (status, phase, proposal_*). Codes:
//   regime 1 directional / 0 transition / -1 range; volatility_flag 0 unknown, 1 low, 2 normal,
//   3 elevated, 4 extreme; status 1 accepted, 0 rejected, -1 not_ready (na = not evaluated);
//   phase 0 IDLE, 1 ARMED, 2 CONFIRMING, 3 ORDER_PROPOSED, 4 EXPIRED, 5 INVALIDATED.
// NOT REPRODUCED:
//   - Execution simulator, fills, cost ledger, sizing (size_order), eligibility (synthetic flag,
//     futures expiry, equity manifest) and reporting. Proposals shown are Python's accepted
//     decisions before eligibility and sizing.
//   - ORDER_LIVE: Python skips re-evaluation while the simulator still holds the last proposal as a
//     pending order or open position. Pine assumes no order is live, so after a proposal the state
//     resets on the next setup bar. Expect extra proposals where Python would still be in a trade.
//   - Quotes: no bid/ask quote file. Spread is the constant instrument cost_model spread (the Python
//     path when no quotes are supplied); bid/ask = setup close -/+ spread/2; STALE_QUOTE never fires.
//   - FX conversion series: replaced by the "cash per 1.0 price move" input (only used with fees).
//   - Session calendar: one recurring daily session (optional single break) in a timezone replaces
//     the dated YAML calendar. Holidays, early closes and sessions that straddle a DST switch are not
//     known. 1m bars outside the session or inside the break are ignored (Python rejects such data).
//   - liquidity_flag / relative_activity (profile volume activity): no effect on decisions.
//   - consumed_setups / DUPLICATE_SETUP: cannot bind in the cli bar loop (each setup bar is scanned
//     at most once with no candidate), so it is not tracked. compare command and cost_multiplier.
//   - Decimal tick arithmetic: emulated in float with a 1e-9 snap before ceil/floor; prices are
//     rounded to the tick's decimals. Confirmation counts are fixed at 1 / 2 (CommonConfig rule).
// ============================================================================================
//@version=6
indicator("scalp_@NAME@ v@CFGVER@@TITLETAG@ (scalping_system research port)", shorttitle = "scalp_@NAME@", overlay = true)

// ---------------------------------------------------------------- inputs: strategy config.yaml
const string G_CFG = "Strategy config (strategies/@NAME@/config.yaml)"
string modeIn = input.string("adaptive", "mode", options = ["legacy_static", "fixed_atr", "adaptive"], group = G_CFG)
@COEF_INPUTS@
int expiryMin = input.int(15, "expiry (minutes)", minval = 1, maxval = 15, group = G_CFG)
float legacyUnit = input.float(1.0, "legacy_distance_unit (price units)", minval = 0.0000001, group = G_CFG)
float maxStopAtr = input.float(5.0, "max_stop_atr", minval = 0.0000001, group = G_CFG)
@EXTRA_INPUTS@
// ---------------------------------------------------------------- inputs: configs/adaptation.yaml
const string G_ADP = "Adaptation (configs/adaptation.yaml)"
int profileSessions = input.int(20, "profile_sessions", minval = 1, group = G_ADP)
int minBucketObs = input.int(10, "min_bucket_observations", minval = 1, group = G_ADP)
float dEnterEr = input.float(0.45, "directional_enter_er", group = G_ADP)
float dEnterSlope = input.float(0.05, "directional_enter_slope", group = G_ADP)
float dExitEr = input.float(0.35, "directional_exit_er", group = G_ADP)
float dExitSlope = input.float(0.035, "directional_exit_slope", group = G_ADP)
float rEnterEr = input.float(0.25, "range_enter_er", group = G_ADP)
float rEnterSlope = input.float(0.025, "range_enter_slope", group = G_ADP)
float rExitEr = input.float(0.35, "range_exit_er", group = G_ADP)
float rExitSlope = input.float(0.04, "range_exit_slope", group = G_ADP)
int persistence = input.int(3, "persistence", minval = 1, group = G_ADP)
float volLow = input.float(0.75, "volatility_low", group = G_ADP)
float volElev = input.float(1.5, "volatility_elevated", group = G_ADP)
float volExt = input.float(2.5, "volatility_extreme", group = G_ADP)
float scaleMin = input.float(0.5, "scale_min", minval = 0.5, maxval = 1.0, group = G_ADP)
float scaleMax = input.float(2.0, "scale_max", minval = 1.0, maxval = 2.0, group = G_ADP)
float maxSpreadRatio = input.float(0.15, "max_spread_ratio", group = G_ADP)
float minTargetCostRatio = input.float(3.0, "min_target_cost_ratio", group = G_ADP)

// ---------------------------------------------------------------- inputs: instrument yaml
const string G_INS = "Instrument (configs/instruments/*.yaml)"
float tickIn = input.float(0.0, "tick_size (0 = chart syminfo.mintick)", minval = 0.0, group = G_INS)
float spreadTicks = input.float(1.0, "cost_model.spread in ticks (DEMO configs: 1 tick)", minval = 0.0, group = G_INS)
float slipTicks = input.float(0.1, "cost_model.slippage_ticks", minval = 0.0, group = G_INS)
float feeSide = input.float(0.0, "cost_model.fee_per_unit_per_side (account ccy)", minval = 0.0, group = G_INS)
float cashPerUnitIn = input.float(0.0, "Cash per 1.0 price move per unit (0 = syminfo.pointvalue)", minval = 0.0, group = G_INS)
bool shortAllowed = input.bool(true, "short_allowed", group = G_INS)
string volumeKind = input.string("traded", "volume_kind (VWAP only for traded)", options = ["traded", "tick", "unknown"], group = G_INS)

// ---------------------------------------------------------------- inputs: session calendar
const string G_SES = "Session calendar (configs/sessions/*.yaml)"
string tzIn = input.string("America/New_York", "Session timezone", group = G_SES)
string sessIn = input.string("0930-1600", "Session HHMM-HHMM local (end <= start = overnight)", group = G_SES)
string brkIn = input.string("", "Scheduled break HHMM-HHMM local (blank = none)", group = G_SES)
bool showTable = input.bool(true, "Status table", group = "Display")

if not timeframe.isminutes or timeframe.multiplier != 1
    runtime.error("scalp_@NAME@: use a 1-minute chart (1m execution bars; 5m setup bars are built from them).")
if cT2 <= cT1
    runtime.error("scalp_@NAME@: coefficients.target2 must exceed target1 (CommonConfig).")
@EXTRA_VALIDATION@
// ---------------------------------------------------------------- constants
const int CAP = @CAP@
const int NB = 48
const int MS_MIN = 60000
bool IS_TREND = @IS_TREND@
bool IS_FAR = @IS_FAR@
bool STACK_RULE = @STACK_RULE@
float TICK = tickIn > 0 ? tickIn : syminfo.mintick
float SPREAD = spreadTicks * TICK
float CASH_PER_UNIT = cashPerUnitIn > 0 ? cashPerUnitIn : syminfo.pointvalue

f_tickDecimals(float t) =>
    int d = 0
    float v = t
    while d < 10 and math.abs(v - math.round(v)) > 1e-9
        v := v * 10
        d := d + 1
    d

f_hhmm(string s) =>
    int h = int(str.tonumber(str.substring(s, 0, 2)))
    int m = int(str.tonumber(str.substring(s, 2, 4)))
    h * 60 + m

int TICK_DEC = f_tickDecimals(TICK)
int S_START = f_hhmm(str.substring(sessIn, 0, 4))
int S_END = f_hhmm(str.substring(sessIn, 5, 9))
int S_RAW = (S_END - S_START + 1440) % 1440
int S_LEN = S_RAW == 0 ? 1440 : S_RAW
bool HAS_BRK = str.length(brkIn) >= 9
int B_S = HAS_BRK ? (f_hhmm(str.substring(brkIn, 0, 4)) - S_START + 1440) % 1440 : 0
int B_E = HAS_BRK ? (f_hhmm(str.substring(brkIn, 5, 9)) - S_START + 1440) % 1440 : 0
if na(S_START) or na(S_END) or (HAS_BRK and (na(B_S) or na(B_E) or B_E <= B_S or B_E > S_LEN))
    runtime.error("scalp_@NAME@: session must be HHMM-HHMM and the break must lie inside it.")

// ---------------------------------------------------------------- helpers
// Active-minute index since the session start (break minutes are not active, sessions.py Session.active).
f_actIdx(int off) =>
    HAS_BRK ? off - math.max(0, math.min(off, B_E) - B_S) : off

// A 5m slot at offset o (minutes) is kept only if all five minutes are active and it ends by the session end.
f_slotActive(int o) =>
    o + 5 <= S_LEN and not (HAS_BRK and o < B_E and o + 5 > B_S)

// instrument.round_price: Decimal ceil/floor on the tick grid (float emulation with a 1e-9 snap).
f_roundTick(float price, bool up) =>
    float q = price / TICK
    int r = math.round(q)
    int n = math.abs(q - r) <= 1e-9 * math.max(1.0, math.abs(q)) ? r : (up ? math.ceil(q) : math.floor(q))
    math.round(n * TICK, TICK_DEC)

// policy.distances: max(1, int(round_price(v * effective, tick, 'up') / tick)).
f_ticks(float coef, float eff) =>
    int out = na
    if not na(coef) and not na(eff)
        float q = coef * eff / TICK
        int r = math.round(q)
        int c = math.abs(q - r) <= 1e-9 * math.max(1.0, math.abs(q)) ? r : math.ceil(q)
        out := math.max(1, c)
    out

// strategy_support.distance: Decimal(ticks) * tick, used as float by the methods.
f_dist(int ticks) =>
    na(ticks) ? na : math.round(ticks * TICK, TICK_DEC)

// Decimal comparisons in emit(): treat values within 1e-9 tick as equal.
f_tol() =>
    TICK * 1e-9

f_add(string acc, string r) =>
    string out = acc
    if r != ""
        if acc == ""
            out := r
        else if not str.contains("," + acc + ",", "," + r + ",")
            out := acc + "," + r
    out

f_median(array<float> vals) =>
    float out = na
    int n = array.size(vals)
    if n > 0
        array<float> s = array.copy(vals)
        array.sort(s, order.ascending)
        int h = math.floor(n / 2)
        out := n % 2 == 1 ? array.get(s, h) : (array.get(s, h - 1) + array.get(s, h)) / 2
    out

f_trimF(array<float> a) =>
    if array.size(a) > CAP
        array.shift(a)
    array.size(a)

f_trimI(array<int> a) =>
    if array.size(a) > CAP
        array.shift(a)
    array.size(a)

f_trimB(array<bool> a) =>
    if array.size(a) > CAP
        array.shift(a)
    array.size(a)

// ---------------------------------------------------------------- types
// indicators.wilder: seed = mean of the first n valid inputs; a missing input resets warmup.
type Wilder
    int period
    float total = 0.0
    int n = 0
    float prior = na

f_wilder(Wilder w, float x) =>
    float out = na
    if na(x)
        w.total := 0.0
        w.n := 0
        w.prior := na
    else if na(w.prior)
        w.total := w.total + x
        w.n := w.n + 1
        if w.n == w.period
            w.prior := w.total / w.period
            out := w.prior
    else
        w.prior := (w.prior * (w.period - 1) + x) / w.period
        out := w.prior
    out

// indicators.ema: pandas ewm(span=n, adjust=False, min_periods=n), pandas' own update formula.
type Ema
    int period
    float val = na
    int n = 0

f_ema(Ema e, float x) =>
    float alpha = 1.0 / (1.0 + (e.period - 1) / 2.0)
    float oldWt = 1.0 - alpha
    if na(e.val)
        e.val := x
    else if e.val != x
        e.val := (oldWt * e.val + alpha * x) / (oldWt + alpha)
    e.n := e.n + 1
    e.n >= e.period ? e.val : na

// pandas rolling(window).mean() / .sum() with min_periods = window (Kahan add/remove, remove first).
type Roll
    int window
    array<float> buf
    float total = 0.0
    float compAdd = 0.0
    float compRem = 0.0
    int nobs = 0
    int negCt = 0
    int consec = 0
    float prev = na

f_roll(Roll r, float v, bool isMean) =>
    array.push(r.buf, v)
    if array.size(r.buf) > r.window
        float old = array.shift(r.buf)
        if not na(old)
            r.nobs := r.nobs - 1
            float y = -old - r.compRem
            float t = r.total + y
            r.compRem := t - r.total - y
            r.total := t
            if old < 0
                r.negCt := r.negCt - 1
    if not na(v)
        r.nobs := r.nobs + 1
        float y2 = v - r.compAdd
        float t2 = r.total + y2
        r.compAdd := t2 - r.total - y2
        r.total := t2
        if v < 0
            r.negCt := r.negCt + 1
        r.consec := not na(r.prev) and v == r.prev ? r.consec + 1 : 1
        r.prev := v
    float res = na
    if r.nobs >= r.window and r.nobs > 0
        if isMean
            res := r.total / r.nobs
            if r.consec >= r.nobs
                res := r.prev
            else if r.negCt == 0 and res < 0
                res := 0.0
            else if r.negCt == r.nobs and res > 0
                res := 0.0
        else
            res := r.consec >= r.nobs ? r.prev * r.nobs : r.total
    res

type Regime
    string lbl = "transition"
    int sign = 0
    string cand = "transition"
    int count = 0
    string vol = "unknown"
    string qual = ""

type Policy
    bool ready = false
    string reasons = ""
    float eff = na
    bool allowLong = true
    bool allowShort = true
    int conf = 1
    string regime = "transition"
    int dStop = na
    int dT1 = na
    int dT2 = na
    int dX1 = na
    int dX2 = na

type State
    string phase = "IDLE"
    int side = 0
    float entry = na
    float structure = na
    float stop = na
    int orderType = 0
    int armedAt = na
    int expiry = na
    float boundary = na
    int lastConf = na
    int confCount = 0
    int fpConf = na
    float fpEff = na
    int fpT1 = na
    int fpT2 = na
    string status = ""
    string reasons = ""
    int sigSide = 0
    int sigType = 0
    float sigEntry = na
    float sigStop = na
    float sigT1 = na
    float sigT2 = na

// ---------------------------------------------------------------- regime.update_regime
f_regime(Regime p, string featQ, float spreadAtr, float volRatio, bool hasBaseline, float er, float slope) =>
    string reasons = featQ
    if na(spreadAtr) or spreadAtr < 0
        reasons := f_add(reasons, "UNKNOWN_COSTS")
    else if spreadAtr > maxSpreadRatio
        reasons := f_add(reasons, "ABNORMAL_SPREAD")
    string vol = not hasBaseline ? "unknown" : volRatio > volExt ? "extreme" : volRatio > volElev ? "elevated" : volRatio < volLow ? "low" : "normal"
    if vol == "extreme"
        reasons := f_add(reasons, "EXTREME_VOLATILITY")
    if reasons != ""
        p.qual := reasons
        p.vol := vol
        p.count := 0
        p.cand := p.lbl
    else
        float absS = math.abs(slope)
        string cand = "transition"
        if p.lbl == "directional"
            cand := er < dExitEr or absS < dExitSlope or (p.sign != 0 and slope * p.sign <= 0) ? "transition" : "directional"
        else if p.lbl == "range"
            cand := er > rExitEr or absS > rExitSlope ? "transition" : "range"
        else
            cand := er >= dEnterEr and absS >= dEnterSlope ? "directional" : er <= rEnterEr and absS <= rEnterSlope ? "range" : "transition"
        int count = cand != p.lbl ? (cand == p.cand ? p.count + 1 : 1) : 0
        string newLbl = count >= persistence ? cand : p.lbl
        int sgn = 0
        if newLbl == "directional"
            sgn := p.lbl == "directional" and p.sign != 0 ? p.sign : (slope > 0 ? 1 : slope < 0 ? -1 : 0)
        p.lbl := newLbl
        p.sign := sgn
        p.cand := cand
        p.count := newLbl == cand ? 0 : count
        p.vol := vol
        p.qual := ""
    p.lbl

// ---------------------------------------------------------------- policy.resolve_policy
f_policy(string q0, float atr, float baseline, bool profileReady, Regime r) =>
    string reasons = q0
    float eff = na
    if modeIn == "legacy_static"
        eff := legacyUnit
    else if modeIn == "fixed_atr"
        eff := atr
    else if not na(baseline) and baseline != 0 and profileReady and not na(atr) and atr != 0
        eff := baseline * math.min(scaleMax, math.max(scaleMin, atr / baseline))
    else
        reasons := f_add(reasons, "NOT_READY_PROFILE")
    if na(eff) or eff <= 0
        reasons := f_add(reasons, "NOT_READY_ATR")
        eff := na
    if not na(eff) and not na(SPREAD)
        if SPREAD / eff > maxSpreadRatio
            reasons := f_add(reasons, "SPREAD_EFFECTIVE_ATR")
    else
        reasons := f_add(reasons, "UNKNOWN_COSTS")
    if IS_TREND and r.lbl == "range"
        reasons := f_add(reasons, "RANGE_TREND_PAUSE")
    bool dir = r.lbl == "directional"
    Policy.new(reasons == "", reasons, eff, not dir or r.sign == 1, not dir or r.sign == -1, r.lbl == "transition" ? 2 : 1, r.lbl, f_ticks(cStop, eff), f_ticks(cT1, eff), f_ticks(cT2, eff), f_ticks(cX1, eff), f_ticks(cX2, eff))

f_allowed(Policy p, int side) =>
    side == 1 ? p.allowLong : side == -1 ? p.allowShort : false

// ---------------------------------------------------------------- strategy_support
f_clear(State s) =>
    s.side := 0
    s.entry := na
    s.structure := na
    s.stop := na
    s.orderType := 0
    s.armedAt := na
    s.expiry := na
    s.boundary := na
    s.lastConf := na
    s.confCount := 0
    true

f_reject(State s, string reason, string status) =>
    s.status := status
    s.reasons := reason
    true

// preflight(): session close, reset of finished phases, expiry, structural stop, policy, regime side.
f_preflight(State s, Policy p, int asOfT, int closeT, float h, float l) =>
    string err = ""
    if asOfT >= closeT
        s.phase := s.side != 0 ? "EXPIRED" : "IDLE"
        f_clear(s)
        err := "SESSION_CLOSED"
    else
        if s.phase == "EXPIRED" or s.phase == "INVALIDATED" or s.phase == "ORDER_PROPOSED"
            s.phase := "IDLE"
            f_clear(s)
            s.fpConf := na
            s.fpEff := na
            s.fpT1 := na
            s.fpT2 := na
        if s.side != 0 and asOfT >= s.expiry
            s.phase := "EXPIRED"
            f_clear(s)
            err := "EXPIRED"
        else if s.side != 0 and (s.side == 1 ? l <= s.stop : h >= s.stop)
            s.phase := "INVALIDATED"
            f_clear(s)
            err := "STRUCTURAL_INVALIDATION"
        if err == ""
            if not p.ready
                s.phase := s.side != 0 ? "INVALIDATED" : "IDLE"
                f_clear(s)
                err := p.reasons
            else if s.side != 0 and not f_allowed(p, s.side)
                s.phase := "INVALIDATED"
                f_clear(s)
                err := "REGIME_CANCELLED"
    err

// arm(): orderType 1 market, 2 limit, 3 stop. boundary = base boundary / double neckline / far_ma mean.
f_arm(State s, Policy p, int side, float entry, float structure, int otype, float boundary, float e9, float e15, float e30, float slope, int asOfT, int closeT) =>
    string err = ""
    if not f_allowed(p, side)
        err := "REGIME_DIRECTION"
    else if STACK_RULE and p.regime == "directional" and not (side * (e9 - e15) > 0 and side * (e15 - e30) > 0 and side * slope > 0)
        err := "REGIME_STACK_ALIGNMENT"
    else if side < 0 and not shortAllowed
        err := "SHORT_UNAVAILABLE"
    else
        s.phase := "ARMED"
        s.side := side
        s.entry := entry
        s.structure := structure
        s.stop := f_roundTick(structure - side * f_dist(p.dStop), side != 1)
        s.orderType := otype
        s.armedAt := asOfT
        s.expiry := math.min(asOfT + expiryMin * MS_MIN, closeT)
        s.boundary := boundary
        s.lastConf := na
        s.confCount := 0
        s.fpConf := p.conf
        s.fpEff := p.eff
        s.fpT1 := p.dT1
        s.fpT2 := p.dT2
    err

// directional_confirmation(): r = latest 1m bar (execution) or latest setup bar; boundary optional.
f_confirm(State s, float rOpen, float rClose, int rAvail, float boundary) =>
    bool confirmed = false
    if rAvail > s.armedAt and (na(s.lastConf) or s.lastConf != rAvail)
        bool valid = s.side * (rClose - rOpen) > 0
        if not na(boundary)
            valid := valid and s.side * (rClose - boundary) > 0
        s.confCount := valid ? s.confCount + 1 : 0
        s.lastConf := rAvail
        s.phase := "CONFIRMING"
        confirmed := s.confCount >= s.fpConf
    confirmed

// emit(): tick rounding by order type, stop sanity, limit pullback, targets, cost and mean filters.
f_emit(State s, float entryIn, float bid, float ask) =>
    int sd = s.side
    float e0 = na(entryIn) ? s.entry : entryIn
    bool roundDown = (sd == 1) == (s.orderType == 2)
    float entry = f_roundTick(e0, not roundDown)
    float stop = s.stop
    string err = ""
    float t1 = na
    float t2 = na
    int kd = math.round((entry - stop) / TICK)
    if sd * kd < 1 or math.abs(entry - stop) > maxStopAtr * s.fpEff
        err := "INVALID_OR_DISTANT_STOP"
    else if s.orderType == 2 and not (sd * ((sd == 1 ? ask : bid) - entry) > f_tol())
        err := "NO_PULLBACK_LIMIT"
    if err == ""
        t1 := f_roundTick(entry + sd * f_dist(s.fpT1), sd != 1)
        t2 := f_roundTick(entry + sd * f_dist(s.fpT2), sd != 1)
        float cost = SPREAD + 2 * TICK * slipTicks + 2 * feeSide / CASH_PER_UNIT
        if sd * (t1 - entry) <= minTargetCostRatio * cost + f_tol()
            err := "TARGET_COST_FILTER"
        else if IS_FAR and sd * (s.boundary - entry) < sd * (t1 - entry) + cost - f_tol()
            err := "TARGET_MEAN_FILTER"
    if err != ""
        s.phase := "INVALIDATED"
        f_reject(s, err, "rejected")
    else
        s.phase := "ORDER_PROPOSED"
        s.status := "accepted"
        s.reasons := ""
        s.sigSide := sd
        s.sigType := s.orderType
        s.sigEntry := entry
        s.sigStop := stop
        s.sigT1 := t1
        s.sigT2 := t2
    err == ""
@METHOD_FUNCS@
// ---------------------------------------------------------------- persistent state
var Wilder wAtr = Wilder.new(14)
var Wilder wGain = Wilder.new(14)
var Wilder wLoss = Wilder.new(14)
var Wilder wPlus = Wilder.new(14)
var Wilder wMinus = Wilder.new(14)
var Wilder wDx = Wilder.new(14)
var Ema m9 = Ema.new(9)
var Ema m15 = Ema.new(15)
var Ema m30 = Ema.new(30)
var Ema m65 = Ema.new(65)
var Ema m200 = Ema.new(200)
var Roll rK = Roll.new(3, array.new<float>())
var Roll rD = Roll.new(3, array.new<float>())
var Roll rEr = Roll.new(20, array.new<float>())
var Regime rg = Regime.new()
var State st = State.new()

// closed setup bars (ring of the last CAP); index = close time, as closed_resample
var array<int> sOpenT = array.new<int>()
var array<int> sCloseT = array.new<int>()
var array<int> sSess = array.new<int>()
var array<bool> sMiss = array.new<bool>()
var array<float> sO = array.new<float>()
var array<float> sH = array.new<float>()
var array<float> sL = array.new<float>()
var array<float> sC = array.new<float>()
var array<float> sE65 = array.new<float>()
var int nSetup = 0

// latest closed setup row (indicators.csv columns)
var float vO = na
var float vH = na
var float vL = na
var float vC = na
var float vVol = na
var int vBucket = na
var bool vMiss = false
var float vE9 = na
var float vE15 = na
var float vE30 = na
var float vE65 = na
var float vE200 = na
var float pE9 = na
var float pE15 = na
var float pE30 = na
var float vAtr = na
var float vRsi = na
var float vAdx = na
var float vStoch = na
var float vStochD = na
var float vVwap = na
var float vEr = na
var float vSlope = na
var float vGap = na

// 1m session tracking and 5m bucket under construction
var int curSess = na
var int prevSince = na
var bool seenAny = false
var bool gapAcc = false
var int bOff = na
var int bCnt = 0
var bool bOk = false
var float bO = na
var float bH = na
var float bL = na
var float bC = na
var float bVol = 0.0
var bool bVolNa = false
var float vwNum = 0.0
var float vwDen = 0.0
var bool vwKnown = true

// profile (adaptation/profile.py)
var int sessSetupCount = 0
var bool sessSetupMiss = false
var array<float> curAtr = array.new<float>()
var array<int> curBkt = array.new<int>()
var array<float> profVals = array.new<float>()
var array<bool> profPres = array.new<bool>()
var int profN = 0
var array<float> profBase = array.new<float>(NB, na)
var bool profReady = false
var int evalSess = na

// features / regime row / policy row
var int lastSetupClose = na
var int lastSetupSess = na
var int lastEvalSetup = na
var float fAtr = na
var float fBaseline = na
var float fVolRatio = na
var float fSpreadAtr = na
var float fClose = na
var string fQual = ""
var float rowEff = na
var float rowScale = na
var int rowStop = na
var int rowT1 = na
var int rowT2 = na
var int rowX1 = na
var int rowX2 = na
var int EXPECTED_SETUP = 0
if barstate.isfirst
    int cnt = 0
    for o = 0 to S_LEN - 1 by 5
        if f_slotActive(o)
            cnt += 1
    EXPECTED_SETUP := cnt

// ---------------------------------------------------------------- per 1m bar
int tod = hour(time, tzIn) * 60 + minute(time, tzIn)
int since = (tod - S_START + 1440) % 1440
bool inSess = since < S_LEN
bool inBrk = HAS_BRK and since >= B_S and since < B_E
bool active = inSess and not inBrk
int sessStart = time - since * MS_MIN - second(time) * 1000
int sessEnd = sessStart + S_LEN * MS_MIN
int asOf = time + MS_MIN

bool sigLong = false
bool sigShort = false
bool armedNow = false
bool evaluated = false
bool missing1m = false

if barstate.isconfirmed and active
    // ---- session change: finalize the previous session for the profile, then 1m missing_before
    if na(curSess) or sessStart != curSess
        if not na(curSess) and sessSetupCount > 0 and sessSetupCount == EXPECTED_SETUP and not sessSetupMiss
            for b = 0 to NB - 1
                array<float> vals = array.new<float>()
                bool pres = false
                for i = 0 to array.size(curAtr) - 1
                    if array.get(curBkt, i) == b
                        pres := true
                        float a = array.get(curAtr, i)
                        if not na(a)
                            array.push(vals, a)
                array.push(profVals, f_median(vals))
                array.push(profPres, pres)
            profN += 1
            if profN > profileSessions
                for b = 0 to NB - 1
                    array.shift(profVals)
                    array.shift(profPres)
                profN -= 1
        missing1m := seenAny and f_actIdx(since) > 0
        // closed_resample missing_gap counts absent active minutes since the session start
        gapAcc := f_actIdx(since) > 0
        curSess := sessStart
        sessSetupCount := 0
        sessSetupMiss := false
        array.clear(curAtr)
        array.clear(curBkt)
        bOff := na
        vwNum := 0.0
        vwDen := 0.0
        vwKnown := true
    else
        missing1m := f_actIdx(since) - f_actIdx(prevSince) > 1
        gapAcc := gapAcc or missing1m
    prevSince := since
    seenAny := true

    // ---- 5m bucket relative to the session start (closed_resample)
    int off5 = math.floor(since / 5) * 5
    if na(bOff) or off5 != bOff
        bOff := off5
        bCnt := 0
        bOk := true
        bO := open
        bH := high
        bL := low
        bVol := 0.0
        bVolNa := false
    if since != bOff + bCnt
        bOk := false
    bH := math.max(bH, high)
    bL := math.min(bL, low)
    bC := close
    if na(volume)
        bVolNa := true
    else
        bVol := bVol + volume
    bCnt += 1

    if bOk and bCnt == 5 and f_slotActive(bOff)
        // ---- a setup bar closes now (available_at = close of this 1m bar)
        int openT = sessStart + bOff * MS_MIN
        int closeT = openT + 5 * MS_MIN
        float pC = nSetup > 0 ? array.last(sC) : na
        float pH = nSetup > 0 ? array.last(sH) : na
        float pL = nSetup > 0 ? array.last(sL) : na
        float sVolume = bVolNa ? na : bVol
        array.push(sOpenT, openT)
        array.push(sCloseT, closeT)
        array.push(sSess, sessStart)
        array.push(sMiss, gapAcc)
        array.push(sO, bO)
        array.push(sH, bH)
        array.push(sL, bL)
        array.push(sC, bC)
        nSetup += 1
        vO := bO
        vH := bH
        vL := bL
        vC := bC
        vVol := sVolume
        vBucket := math.floor(bOff / 30)
        vMiss := gapAcc
        // indicators.compute_features_input on the setup series
        pE9 := vE9
        pE15 := vE15
        pE30 := vE30
        vE9 := f_ema(m9, bC)
        vE15 := f_ema(m15, bC)
        vE30 := f_ema(m30, bC)
        vE65 := f_ema(m65, bC)
        vE200 := f_ema(m200, bC)
        float tr = na(pC) ? bH - bL : math.max(bH - bL, math.abs(bH - pC), math.abs(bL - pC))
        vAtr := f_wilder(wAtr, tr)
        float chg = na(pC) ? na : bC - pC
        float g = f_wilder(wGain, na(chg) ? na : math.max(chg, 0.0))
        float ls = f_wilder(wLoss, na(chg) ? na : -math.min(chg, 0.0))
        vRsi := na(g) or na(ls) ? na : ls == 0 ? (g > 0 ? 100.0 : 50.0) : 100 - 100 / (1 + g / ls)
        float up = na(pH) ? na : bH - pH
        float dn = na(pL) ? na : -(bL - pL)
        float plusDm = na(up) or na(dn) ? na : (up > dn and up > 0 ? up : 0.0)
        float minusDm = na(up) or na(dn) ? na : (dn > up and dn > 0 ? dn : 0.0)
        float wp = f_wilder(wPlus, plusDm)
        float wm = f_wilder(wMinus, minusDm)
        float pdi = na(vAtr) or vAtr == 0 or na(wp) ? na : 100 * wp / vAtr
        float mdi = na(vAtr) or vAtr == 0 or na(wm) ? na : 100 * wm / vAtr
        float dx = na(pdi) or na(mdi) ? na : (pdi + mdi == 0 ? 0.0 : 100 * math.abs(pdi - mdi) / (pdi + mdi))
        vAdx := f_wilder(wDx, dx)
        float raw = na
        int szS = array.size(sH)
        if szS >= 14
            float hi = array.get(sH, szS - 14)
            float lo = array.get(sL, szS - 14)
            for i = szS - 13 to szS - 1
                hi := math.max(hi, array.get(sH, i))
                lo := math.min(lo, array.get(sL, i))
            raw := hi - lo == 0 ? 50.0 : 100 * (bC - lo) / (hi - lo)
        vStoch := f_roll(rK, raw, true)
        vStochD := f_roll(rD, vStoch, true)
        if volumeKind == "traded"
            if na(sVolume)
                vwKnown := false
            vwNum := vwNum + (bH + bL + bC) / 3 * nz(sVolume)
            vwDen := vwDen + nz(sVolume)
            vVwap := vwKnown and vwDen != 0 ? vwNum / vwDen : na
        else
            vVwap := na
        float denom = f_roll(rEr, na(chg) ? na : math.abs(chg), false)
        float c20 = szS >= 21 ? array.get(sC, szS - 21) : na
        vEr := na(denom) ? na : denom == 0 ? 0.0 : (na(c20) ? na : math.abs(bC - c20) / denom)
        array.push(sE65, vE65)
        int szE = array.size(sE65)
        float e65Lag = szE >= 6 ? array.get(sE65, szE - 6) : na
        vSlope := na(vE65) or na(e65Lag) or na(vAtr) or vAtr == 0 ? na : (vE65 - e65Lag) / (5 * vAtr)
        vGap := na(pC) or na(vAtr) or vAtr == 0 ? na : math.abs(bO - pC) / vAtr
        f_trimI(sOpenT)
        f_trimI(sCloseT)
        f_trimI(sSess)
        f_trimB(sMiss)
        f_trimF(sO)
        f_trimF(sH)
        f_trimF(sL)
        f_trimF(sC)
        f_trimF(sE65)
@SETUP_HOOK@        // profile accumulation for this session
        array.push(curAtr, vAtr)
        array.push(curBkt, vBucket)
        sessSetupCount += 1
        sessSetupMiss := sessSetupMiss or gapAcc
        gapAcc := false
        lastSetupClose := closeT
        lastSetupSess := sessStart

    // ---- cli.run(): evaluate only once the current session has a closed setup bar
    if nSetup > 0 and lastSetupSess == sessStart
        if na(evalSess) or evalSess != sessStart
            // build_profile(cutoff = this session start)
            evalSess := sessStart
            bool anyBucket = false
            bool allReady = true
            for b = 0 to NB - 1
                array.set(profBase, b, na)
                bool present = false
                array<float> valid = array.new<float>()
                if profN > 0
                    for k = 0 to profN - 1
                        if array.get(profPres, k * NB + b)
                            present := true
                            float v = array.get(profVals, k * NB + b)
                            if not na(v) and v > 0
                                array.push(valid, v)
                if present
                    anyBucket := true
                    if array.size(valid) >= minBucketObs
                        array.set(profBase, b, f_median(valid))
                    else
                        allReady := false
            profReady := anyBucket and profN == profileSessions and allReady
        bool newSetup = na(lastEvalSetup) or lastSetupClose != lastEvalSetup
        if newSetup
            // compute_behavior_features + update_regime + row policy
            lastEvalSetup := lastSetupClose
            fAtr := vAtr
            fClose := vC
            fBaseline := profReady and vBucket < NB ? array.get(profBase, vBucket) : na
            fVolRatio := na(fBaseline) ? na : fAtr / fBaseline
            fSpreadAtr := fAtr > 0 ? SPREAD / fAtr : na
            string fq = ""
            if na(fAtr) or na(vEr) or na(vSlope) or na(vC) or fAtr <= 0
                fq := f_add(fq, "INVALID_FEATURES")
            if vMiss
                fq := f_add(fq, "MISSING_BAR")
            fQual := fq
            f_regime(rg, fQual, fSpreadAtr, fVolRatio, not na(fBaseline), vEr, vSlope)
            Policy rowP = f_policy(rg.qual, fAtr, fBaseline, profReady, rg)
            rowEff := rowP.eff
            rowScale := na(fBaseline) ? na : fAtr / fBaseline
            rowStop := rowP.dStop
            rowT1 := rowP.dT1
            rowT2 := rowP.dT2
            rowX1 := rowP.dX1
            rowX2 := rowP.dX2
        if newSetup or st.phase == "ARMED" or st.phase == "CONFIRMING"
            evaluated := true
            string instQ = f_add(f_add(rg.qual, fQual), missing1m ? "MISSING_BAR" : "")
            Policy cur = f_policy(instQ, fAtr, fBaseline, profReady, rg)
            float bid = fClose - SPREAD / 2
            float ask = fClose + SPREAD / 2
            st.status := ""
            st.reasons := ""
            st.sigSide := 0
            string err = f_preflight(st, cur, asOf, sessEnd, high, low)
            if err != ""
                f_reject(st, err, cur.ready ? "rejected" : "not_ready")
            else
@METHOD_EVAL@
            sigLong := st.sigSide == 1
            sigShort := st.sigSide == -1
            armedNow := st.phase == "ARMED" and st.armedAt == asOf

// ---------------------------------------------------------------- plots (Python column names)
float regimeCode = rg.lbl == "directional" ? 1 : rg.lbl == "range" ? -1 : 0
float volCode = rg.vol == "low" ? 1 : rg.vol == "normal" ? 2 : rg.vol == "elevated" ? 3 : rg.vol == "extreme" ? 4 : 0
float phaseCode = st.phase == "ARMED" ? 1 : st.phase == "CONFIRMING" ? 2 : st.phase == "ORDER_PROPOSED" ? 3 : st.phase == "EXPIRED" ? 4 : st.phase == "INVALIDATED" ? 5 : 0
float statusCode = not evaluated ? na : st.status == "accepted" ? 1 : st.status == "not_ready" ? -1 : 0
bool sig = sigLong or sigShort
plot(vE9, "ema9", color.new(color.aqua, 0))
plot(vE15, "ema15", color.new(color.blue, 0))
plot(vE30, "ema30", color.new(color.purple, 0))
plot(vE65, "ema65", color.new(color.orange, 0))
plot(vE200, "ema200", color.new(color.red, 0))
plot(vVwap, "vwap", color.new(color.yellow, 0))
plot(vO, "open", display = display.data_window)
plot(vH, "high", display = display.data_window)
plot(vL, "low", display = display.data_window)
plot(vC, "close", display = display.data_window)
plot(vVol, "volume", display = display.data_window)
plot(vBucket, "bucket", display = display.data_window)
plot(vMiss ? 1 : 0, "missing_before", display = display.data_window)
plot(vAtr, "atr", display = display.data_window)
plot(vRsi, "rsi", display = display.data_window)
plot(vAdx, "adx", display = display.data_window)
plot(vStoch, "stoch", display = display.data_window)
plot(vStochD, "stoch_d", display = display.data_window)
plot(vEr, "er", display = display.data_window)
plot(vSlope, "slope", display = display.data_window)
plot(vGap, "gap_atr", display = display.data_window)
plot(fBaseline, "baseline", display = display.data_window)
plot(fVolRatio, "volatility_ratio", display = display.data_window)
plot(SPREAD, "spread", display = display.data_window)
plot(fSpreadAtr, "spread_atr", display = display.data_window)
plot(regimeCode, "regime", display = display.data_window)
plot(rg.sign, "directional_sign", display = display.data_window)
plot(volCode, "volatility_flag", display = display.data_window)
plot(rowEff, "effective_atr", display = display.data_window)
plot(rowScale, "scale_raw", display = display.data_window)
@DIST_PLOTS@
plot(phaseCode, "phase", display = display.data_window)
plot(st.confCount, "confirmation_count", display = display.data_window)
plot(statusCode, "status", display = display.data_window)
plot(sig ? st.sigSide : na, "proposal_side", display = display.data_window)
plot(sig ? st.sigEntry : na, "proposal_entry", color.new(color.white, 0), 3, plot.style_circles)
plot(sig ? st.sigStop : na, "proposal_stop", color.new(color.red, 0), 3, plot.style_circles)
plot(sig ? st.sigT1 : na, "proposal_target1", color.new(color.lime, 0), 3, plot.style_circles)
plot(sig ? st.sigT2 : na, "proposal_target2", color.new(color.green, 0), 3, plot.style_circles)
plotshape(sigLong, "signal_long", shape.triangleup, location.belowbar, color.new(color.lime, 0), size = size.small)
plotshape(sigShort, "signal_short", shape.triangledown, location.abovebar, color.new(color.red, 0), size = size.small)

alertcondition(sigLong, "scalp_@NAME@ LONG proposal", 'scalp_@NAME@ LONG {{ticker}} entry {{plot("proposal_entry")}} stop {{plot("proposal_stop")}} t1 {{plot("proposal_target1")}} t2 {{plot("proposal_target2")}}')
alertcondition(sigShort, "scalp_@NAME@ SHORT proposal", 'scalp_@NAME@ SHORT {{ticker}} entry {{plot("proposal_entry")}} stop {{plot("proposal_stop")}} t1 {{plot("proposal_target1")}} t2 {{plot("proposal_target2")}}')
alertcondition(armedNow, "scalp_@NAME@ ARMED", "scalp_@NAME@ armed a candidate on {{ticker}}")

var table tbl = table.new(position.top_right, 2, 6, bgcolor = color.new(color.black, 20), border_width = 1)
if showTable and barstate.islast
    table.cell(tbl, 0, 0, "scalp_@NAME@ (" + modeIn + ")", text_color = color.white)
    table.cell(tbl, 1, 0, "UNVERIFIED", text_color = color.orange)
    table.cell(tbl, 0, 1, "regime", text_color = color.white)
    table.cell(tbl, 1, 1, rg.lbl + " " + str.tostring(rg.sign) + " / " + rg.vol, text_color = color.white)
    table.cell(tbl, 0, 2, "profile", text_color = color.white)
    table.cell(tbl, 1, 2, (profReady ? "ready" : "not ready") + " " + str.tostring(profN) + "/" + str.tostring(profileSessions), text_color = color.white)
    table.cell(tbl, 0, 3, "phase", text_color = color.white)
    table.cell(tbl, 1, 3, st.phase, text_color = color.white)
    table.cell(tbl, 0, 4, "last status", text_color = color.white)
    table.cell(tbl, 1, 4, st.status, text_color = color.white)
    table.cell(tbl, 0, 5, "reasons", text_color = color.white)
    table.cell(tbl, 1, 5, st.reasons, text_color = color.white)
'''

COMMON_COEF_TAIL = '''float cStop = input.float(0.5, "coefficients.stop", minval = 0.0000001, group = G_CFG)
float cT1 = input.float(@T1@, "coefficients.target1", minval = 0.0000001, group = G_CFG)
float cT2 = input.float(@T2@, "coefficients.target2", minval = 0.0000001, group = G_CFG)'''

IND = ' ' * 16  # method eval is nested inside "else" of the preflight check

METHODS = {}

METHODS['trend'] = dict(
    summary='EMA cross, ordered stack and nonmarketable pullback limit (trend/strategy.py).\n'
            '//   Setup bar: ema9 crosses ema15 (previous setup bar ema9 <= / >= ema15) with ema9>ema15>ema30\n'
            '//   (or reverse); ema9..ema30 spread <= separation. Arm a LIMIT at ema9, structure ema30, stop\n'
            '//   structure -/+ stop distance. With 1 confirmation bar it emits at once, with 2 (transition\n'
            '//   regime) the next directional 1m bar confirms. Range regime pauses trend (RANGE_TREND_PAUSE).',
    coef='''float cX1 = input.float(0.5, "coefficients.separation", minval = 0.0000001, group = G_CFG)
float cX2 = na''',
    t1='1.0', t2='2.0', extra_inputs='', extra_validation='',
    is_trend='true', is_far='false', stack='true',
    dist_plots='''plot(rowX1, "distance_separation_ticks", display = display.data_window)
plot(rowStop, "distance_stop_ticks", display = display.data_window)
plot(rowT1, "distance_target1_ticks", display = display.data_window)
plot(rowT2, "distance_target2_ticks", display = display.data_window)''',
    funcs='',
    eval='''if st.side != 0
    if f_confirm(st, open, close, asOf, na)
        f_emit(st, na, bid, ask)
    else
        f_reject(st, "AWAIT_CONFIRMATION", "rejected")
else if nSetup < 2
    f_reject(st, "INSUFFICIENT_HISTORY", "rejected")
else
    int side = vE9 > vE15 and vE15 > vE30 and pE9 <= pE15 ? 1 : vE9 < vE15 and vE15 < vE30 and pE9 >= pE15 ? -1 : 0
    if side == 0
        f_reject(st, "NO_CROSS_STACK", "rejected")
    else if math.max(vE9, vE15, vE30) - math.min(vE9, vE15, vE30) > f_dist(cur.dX1)
        f_reject(st, "EMA_SEPARATION", "rejected")
    else
        string aerr = f_arm(st, cur, side, vE9, vE30, 2, na, vE9, vE15, vE30, vSlope, asOf, sessEnd)
        if aerr != ""
            f_reject(st, aerr, "rejected")
        else if cur.conf > 1
            f_reject(st, "ARMED", "rejected")
        else
            f_emit(st, na, bid, ask)''')

METHODS['regular_ma'] = dict(
    summary='Bounded approach zone, deterministic level choice, execution confirmation (regular_ma/strategy.py).\n'
            '//   Setup bar: stochastic below 50 for longs (above 50 for shorts); outside the range regime\n'
            '//   ema15 vs ema30 must agree with the side. Candidate levels ema65, ema200, vwap whose signed\n'
            '//   distance close-level is within [approach_min, approach_max]; nearest wins, ties by that order.\n'
            '//   Longs are checked before shorts. Arm a LIMIT at the level (structure = level); the next\n'
            '//   directional 1m bar(s) confirm (1, or 2 in the transition regime) and emit.',
    coef='''float cX1 = input.float(1.0, "coefficients.approach_min", minval = 0.0000001, group = G_CFG)
float cX2 = input.float(1.5, "coefficients.approach_max", minval = 0.0000001, group = G_CFG)''',
    t1='0.5', t2='1.5', extra_inputs='',
    extra_validation='''if cX1 > cX2
    runtime.error("scalp_regular_ma: approach_min must not exceed approach_max (CommonConfig).")''',
    is_trend='false', is_far='false', stack='true',
    dist_plots='''plot(rowX1, "distance_approach_min_ticks", display = display.data_window)
plot(rowX2, "distance_approach_max_ticks", display = display.data_window)
plot(rowStop, "distance_stop_ticks", display = display.data_window)
plot(rowT1, "distance_target1_ticks", display = display.data_window)
plot(rowT2, "distance_target2_ticks", display = display.data_window)''',
    funcs='''
// regular_ma.select_level: returns [rank, level]; rank 0 ema65, 1 ema200, 2 vwap, -1 none.
f_selectLevel(int side, float minimum, float maximum, string regime, float c, float stoch, float e15, float e30, float e65, float e200, float vw) =>
    int bestRank = -1
    float bestLevel = na
    float bestDist = na
    bool ok = not na(stoch)
    if ok and regime != "range" and (na(e15) or na(e30))
        ok := false
    if ok and (side == 1 ? stoch >= 50 : stoch <= 50)
        ok := false
    if ok and regime != "range" and side * (e15 - e30) <= 0
        ok := false
    if ok
        for rank = 0 to 2
            float v = rank == 0 ? e65 : rank == 1 ? e200 : vw
            if not na(v)
                float d = side * (c - v)
                if minimum <= d and d <= maximum
                    float a = math.abs(c - v)
                    if bestRank < 0 or a < bestDist
                        bestRank := rank
                        bestLevel := v
                        bestDist := a
    [bestRank, bestLevel]
''',
    eval='''if st.side != 0
    if f_confirm(st, open, close, asOf, na)
        f_emit(st, na, bid, ask)
    else
        f_reject(st, "AWAIT_CONFIRMATION", "rejected")
else if nSetup < 1
    f_reject(st, "INSUFFICIENT_HISTORY", "rejected")
else
    bool chosen = false
    for i = 0 to 1
        if not chosen
            int side = i == 0 ? 1 : -1
            [rank, level] = f_selectLevel(side, f_dist(cur.dX1), f_dist(cur.dX2), cur.regime, vC, vStoch, vE15, vE30, vE65, vE200, vVwap)
            if rank >= 0
                chosen := true
                string aerr = f_arm(st, cur, side, level, level, 2, na, vE9, vE15, vE30, vSlope, asOf, sessEnd)
                f_reject(st, aerr != "" ? aerr : "ARMED", "rejected")
    if not chosen
        f_reject(st, "NO_LEVEL_INTERACTION", "rejected")''')

METHODS['far_ma'] = dict(
    summary='Oscillator extension -> later directional 1m bar -> breakout stop (far_ma/strategy.py).\n'
            '//   Setup bar: nearest of ema9/15/30/65/200 (ties: that order) at least `extension` away from\n'
            '//   the close, with RSI <= 20 and stochastic < 20 for longs (>= 80 / > 80 for shorts). Arm a STOP\n'
            '//   order, structure = setup low (high). A 1m bar touching the mean cancels (MEAN_TOUCHED). After\n'
            '//   the confirmation count, entry = that 1m high + 1 tick (low - 1 tick); emit also requires the\n'
            '//   mean to lie beyond target1 plus round-trip cost (TARGET_MEAN_FILTER).',
    coef='''float cX1 = input.float(1.5, "coefficients.extension", minval = 0.0000001, group = G_CFG)
float cX2 = na''',
    t1='0.5', t2='1.5', extra_inputs='', extra_validation='',
    is_trend='false', is_far='true', stack='false',
    dist_plots='''plot(rowX1, "distance_extension_ticks", display = display.data_window)
plot(rowStop, "distance_stop_ticks", display = display.data_window)
plot(rowT1, "distance_target1_ticks", display = display.data_window)
plot(rowT2, "distance_target2_ticks", display = display.data_window)''',
    funcs='',
    eval='''if st.side != 0
    if (st.side == 1 ? high >= st.boundary : low <= st.boundary)
        st.phase := "INVALIDATED"
        f_clear(st)
        f_reject(st, "MEAN_TOUCHED", "rejected")
    else if f_confirm(st, open, close, asOf, na)
        float trigger = st.side == 1 ? high + TICK : low - TICK
        f_emit(st, trigger, bid, ask)
    else
        f_reject(st, "AWAIT_CONFIRMATION", "rejected")
else if nSetup < 1
    f_reject(st, "INSUFFICIENT_HISTORY", "rejected")
else
    float thr = f_dist(cur.dX1)
    int side = 0
    float mean = na
    if not (na(vE9) or na(vE15) or na(vE30) or na(vE65) or na(vE200))
        mean := vE9
        float bestD = math.abs(vE9 - vC)
        for i = 1 to 4
            float m = i == 1 ? vE15 : i == 2 ? vE30 : i == 3 ? vE65 : vE200
            if math.abs(m - vC) < bestD
                bestD := math.abs(m - vC)
                mean := m
        if mean - vC >= thr and vRsi <= 20 and vStoch < 20
            side := 1
        else if vC - mean >= thr and vRsi >= 80 and vStoch > 80
            side := -1
    if side == 0
        f_reject(st, "NO_EXTENSION_EXTREMES", "rejected")
    else
        string aerr = f_arm(st, cur, side, vC, side == 1 ? vL : vH, 3, mean, vE9, vE15, vE30, vSlope, asOf, sessEnd)
        f_reject(st, aerr != "" ? aerr : "ARMED", "rejected")''')

METHODS['base'] = dict(
    summary='Prior six-bar consolidation, confirmed directional escape, market proposal (base/strategy.py).\n'
            '//   The six setup bars before the latest one are one session, contiguous (5 minutes apart) and\n'
            '//   span exactly 30 minutes, with high-low range <= width. The latest setup bar closes beyond the\n'
            '//   range by more than `breakout` in its own direction. Arm a MARKET order at that close, structure\n'
            '//   = opposite side of the range. With 1 confirmation bar it emits at once; with 2 (transition) the\n'
            '//   next setup bar must close in the same direction beyond the boundary, entry = its close.',
    coef='''float cX1 = input.float(0.5, "coefficients.width", minval = 0.0000001, group = G_CFG)
float cX2 = input.float(0.000001, "coefficients.breakout", minval = 0.0000001, group = G_CFG)''',
    t1='0.5', t2='1.5',
    extra_inputs='int baseMinutes = input.int(30, "base_minutes (fixed at 30 in version 1.0)", minval = 30, maxval = 30, group = G_CFG)',
    extra_validation='',
    is_trend='false', is_far='false', stack='true',
    dist_plots='''plot(rowX1, "distance_width_ticks", display = display.data_window)
plot(rowX2, "distance_breakout_ticks", display = display.data_window)
plot(rowStop, "distance_stop_ticks", display = display.data_window)
plot(rowT1, "distance_target1_ticks", display = display.data_window)
plot(rowT2, "distance_target2_ticks", display = display.data_window)''',
    funcs='''
// base.base_setup on the closed setup ring: returns [side, boundary, structure] (side 0 = none).
f_baseSetup(array<int> oT, array<int> cT, array<int> ses, array<float> hs, array<float> lsArr, float rOpen, float rClose, int total, float width, float brk) =>
    int side = 0
    float boundary = na
    float structure = na
    int sz = array.size(cT)
    if total >= 7 and sz >= 7
        int first = sz - 7
        int last = sz - 2
        int sid = array.get(ses, first)
        bool ok = array.get(ses, sz - 1) == sid
        for i = first to last
            if array.get(ses, i) != sid
                ok := false
            if i > first and array.get(cT, i) - array.get(cT, i - 1) != 300000
                ok := false
        if ok and array.get(cT, last) - array.get(oT, first) != 1800000
            ok := false
        if ok
            float hi = array.get(hs, first)
            float lo = array.get(lsArr, first)
            for i = first + 1 to last
                hi := math.max(hi, array.get(hs, i))
                lo := math.min(lo, array.get(lsArr, i))
            if not (hi - lo > width)
                if rClose > hi + brk and rClose > rOpen
                    side := 1
                    boundary := hi
                    structure := lo
                else if rClose < lo - brk and rClose < rOpen
                    side := -1
                    boundary := lo
                    structure := hi
    [side, boundary, structure]
''',
    eval='''if st.side != 0
    if f_confirm(st, vO, vC, lastSetupClose, st.boundary)
        f_emit(st, vC, bid, ask)
    else
        f_reject(st, "AWAIT_BREAKOUT_CONFIRMATION", "rejected")
else
    [side, boundary, structure] = f_baseSetup(sOpenT, sCloseT, sSess, sH, sL, vO, vC, nSetup, f_dist(cur.dX1), f_dist(cur.dX2))
    if side == 0
        f_reject(st, "NO_NARROW_BASE_ESCAPE", "rejected")
    else
        string aerr = f_arm(st, cur, side, vC, structure, 1, boundary, vE9, vE15, vE30, vSlope, asOf, sessEnd)
        if aerr != ""
            f_reject(st, aerr, "rejected")
        else if cur.conf == 1
            f_emit(st, na, bid, ask)
        else
            st.confCount := 1
            f_reject(st, "ARMED", "rejected")''')

METHODS['double'] = dict(
    cfgver='1.1', titletag=' msema-1', cap='320',
    vernote=('\n// v1.1 (2026-11-08, structure msema-1, Work/dev/decisions/0004): the two tops / bottoms are msema-1\n'
             '//   swings (scalping/market_structure.py, a copy of Algo-Scripts-Broker-Test-1/market_structure.py) of the\n'
             '//   chosen level (internal by default) instead of strict 3-bar pivots. The swing engine is the\n'
             '//   gold_es_scaling v2.9 / kl_fib v2.0 f_swings state machine run on the 5m setup ring and restarted at\n'
             '//   each session start (Python runs find_swings on the session slice). ATR at the swing = setup ATR14.\n'
             '//   CAP = 320 setup bars so a whole session (<= 288 setup bars) stays in the ring. v1.0 is in\n'
             '//   Algo-Scripts-Broker-Test-1-v1-pre-msema-structure/pine/scalping_system/.\n'
             '// UNVERIFIED IN TRADINGVIEW (v1.1): the msema-1 block has not been compiled or run in TradingView.'),
    setup_hook='''        // structure msema-1 (double v1.1): advance this session's swing engine on the new setup bar
        array.push(swAtr, vAtr)
        f_trimF(swAtr)
        f_swStep(sw, sessStart, nSetup - 1, sH, sL, swAtr, nSetup, swK, swKind, swP, swConf)
''',
    summary='Double top / bottom on msema-1 swings, timed excursion and neckline confirmation (double/strategy.py 1.1).\n'
            '//   The latest setup bar commits a swing low (high) of the chosen level (internal 2/2 by default) in\n'
            '//   the current session. Scanning back over earlier swing lows (highs) of the session sequence, an\n'
            '//   earlier one 30..120 minutes before it (no missing_before, contiguous 5m bars through the latest\n'
            '//   bar) within `tolerance` of it, with the neckline (highest high / lowest low\n'
            '//   between the swings) at least `excursion` away. Longs are tried before shorts. Arm a MARKET order\n'
            '//   at the latest setup close, structure = the more extreme swing. If the latest setup bar already\n'
            '//   closed beyond the neckline in its direction it counts as one confirmation (emits when 1 is\n'
            '//   required); otherwise later setup bars confirm, entry = their close.',
    coef='''float cX1 = input.float(0.5, "coefficients.tolerance", minval = 0.0000001, group = G_CFG)
float cX2 = input.float(1.0, "coefficients.excursion", minval = 0.0000001, group = G_CFG)''',
    t1='0.5', t2='1.5',
    extra_inputs='''int sepMin = input.int(30, "separation_min (minutes)", minval = 30, maxval = 120, group = G_CFG)
int sepMax = input.int(120, "separation_max (minutes)", minval = 30, maxval = 120, group = G_CFG)
// Structure levels (msema-1): config.yaml swing_level + structure.internal / structure.main (ATR length is the
// setup ATR14, fixed by the Python validator)
const string G_STR = "Structure levels (msema-1)"
const string LV_MAIN = "main"
const string LV_INT = "internal"
const string M_ATR = "ATR Only"
const string M_FIX = "Fixed Only"
const string M_MAX = "Max of ATR/Fixed"
string swingLevel = input.string(LV_INT, "swing_level (double tops / bottoms)", options = [LV_INT, LV_MAIN], group = G_STR)
int iLeft = input.int(2, "Internal left bars", minval = 1, group = G_STR)
int iRight = input.int(2, "Internal right bars", minval = 1, group = G_STR)
bool iUseAtr = input.bool(true, "Internal use ATR", group = G_STR)
float iAtrMult = input.float(1.0, "Internal ATR multiplier", minval = 0, step = 0.1, group = G_STR)
int iFixTicks = input.int(5, "Internal fixed ticks", minval = 0, group = G_STR)
string iMode = input.string(M_MAX, "Internal confirmation mode", options = [M_ATR, M_FIX, M_MAX], group = G_STR)
int mLeft = input.int(4, "Main left bars", minval = 1, group = G_STR)
int mRight = input.int(4, "Main right bars", minval = 1, group = G_STR)
bool mUseAtr = input.bool(true, "Main use ATR", group = G_STR)
float mAtrMult = input.float(1.5, "Main ATR multiplier", minval = 0, step = 0.1, group = G_STR)
int mFixTicks = input.int(10, "Main fixed ticks", minval = 0, group = G_STR)
string mMode = input.string(M_MAX, "Main confirmation mode", options = [M_ATR, M_FIX, M_MAX], group = G_STR)''',
    extra_validation='''if sepMin > sepMax
    runtime.error("scalp_double: separation_min must not exceed separation_max (Config).")''',
    is_trend='false', is_far='false', stack='false',
    dist_plots='''plot(rowX1, "distance_tolerance_ticks", display = display.data_window)
plot(rowX2, "distance_excursion_ticks", display = display.data_window)
plot(rowStop, "distance_stop_ticks", display = display.data_window)
plot(rowT1, "distance_target1_ticks", display = display.data_window)
plot(rowT2, "distance_target2_ticks", display = display.data_window)''',
    funcs='''
// ---- structure msema-1 (market_structure.py rules 1-4), the gold_es_scaling v2.9 / kl_fib v2.0 f_swings
// state machine on the setup ring. Global setup index g sits at ring position g - (total - size). The engine
// restarts at each session start (Python: find_swings on the session's setup bars). swK / swKind / swP /
// swConf hold the session's alternating sequence (alternating_upto at the latest setup bar): kind 1 high,
// -1 low, swK = global index of the swing bar, swConf = global index of the bar that committed it.
type SwState
    int sess = na
    int s0 = 0
    bool hA = false
    float hP = na
    int hK = -1
    float hD = na
    bool lA = false
    float lP = na
    int lK = -1
    float lD = na
    int lastKind = 0
    float lastP = na
    int lastK = -1

var SwState sw = SwState.new()
var array<float> swAtr = array.new<float>()
var array<int> swK = array.new<int>()
var array<int> swKind = array.new<int>()
var array<float> swP = array.new<float>()
var array<int> swConf = array.new<int>()

f_at(array<float> a, int g, int total) =>
    array.get(a, g - (total - array.size(a)))

// market_structure.confirmation_distance (never below one tick)
f_swDist(float atrK, bool isMain) =>
    bool useA = isMain ? mUseAtr : iUseAtr
    float mult = isMain ? mAtrMult : iAtrMult
    string cMode = isMain ? mMode : iMode
    float fixd = (isMain ? mFixTicks : iFixTicks) * TICK
    float ad = na(atrK) ? fixd : atrK * mult
    float r = cMode == M_ATR ? (useA ? ad : fixd) : cMode == M_FIX ? fixd : (useA ? math.max(ad, fixd) : fixd)
    math.max(r, TICK)

// find_swings commit + add_alternating: a same-side swing replaces the last one only when more extreme.
f_swCommit(SwState s, int k, int kind, float price, int j, array<int> aK, array<int> aKind, array<float> aP, array<int> aConf) =>
    bool ok = not (s.lastKind == kind and kind * (price - s.lastP) <= 0)
    if ok
        int n = array.size(aK)
        if n > 0 and array.get(aKind, n - 1) == kind
            array.set(aK, n - 1, k)
            array.set(aP, n - 1, price)
            array.set(aConf, n - 1, j)
        else
            array.push(aK, k)
            array.push(aKind, kind)
            array.push(aP, price)
            array.push(aConf, j)
        s.lastKind := kind
        s.lastP := price
        s.lastK := k
    ok

// One completed setup bar j (global index) of rules 1-4.
f_swStep(SwState s, int sessId, int j, array<float> hs, array<float> lsArr, array<float> atrs, int total, array<int> aK, array<int> aKind, array<float> aP, array<int> aConf) =>
    if na(s.sess) or s.sess != sessId
        s.sess := sessId
        s.s0 := j
        s.hA := false
        s.lA := false
        s.hK := -1
        s.lK := -1
        s.lastKind := 0
        s.lastP := na
        s.lastK := -1
        array.clear(aK)
        array.clear(aKind)
        array.clear(aP)
        array.clear(aConf)
    bool isMain = swingLevel == LV_MAIN
    int L = isMain ? mLeft : iLeft
    int R = isMain ? mRight : iRight
    // 1. candidate at k = j - R, only after the last committed swing
    if j - s.s0 >= L + R
        int k = j - R
        if k > s.lastK
            float ph = f_at(hs, k, total)
            float pl = f_at(lsArr, k, total)
            bool isH = true
            bool isL = true
            for q = 1 to L
                isH := isH and ph > f_at(hs, k - q, total)
                isL := isL and pl < f_at(lsArr, k - q, total)
            for q = 1 to R
                isH := isH and ph >= f_at(hs, k + q, total)
                isL := isL and pl <= f_at(lsArr, k + q, total)
            float dist = f_swDist(f_at(atrs, k, total), isMain)
            if isH and (not s.hA or ph >= s.hP)
                s.hA := true
                s.hP := ph
                s.hK := k
                s.hD := dist
            if isL and (not s.lA or pl <= s.lP)
                s.lA := true
                s.lP := pl
                s.lK := k
                s.lD := dist
    float hj = f_at(hs, j, total)
    float lj = f_at(lsArr, j, total)
    // 2. high candidate: cancelled by a higher high, confirmed by a low hD below it
    if s.hA
        if hj > s.hP
            s.hA := false
        else if lj <= s.hP - s.hD
            if f_swCommit(s, s.hK, 1, s.hP, j, aK, aKind, aP, aConf) and s.lA and s.lK <= s.hK
                s.lA := false
            s.hA := false
    // 3. low candidate, after the high
    if s.lA
        if lj < s.lP
            s.lA := false
        else if hj >= s.lP + s.lD
            if f_swCommit(s, s.lK, -1, s.lP, j, aK, aKind, aP, aConf) and s.hA and s.hK <= s.lK
                s.hA := false
            s.lA := false
    true

// double.pivot_pair (1.1): returns [found, structure, neckline].
f_pivotPair(int side, float tolerance, float excursion, int minimum, int maximum, array<int> cT, array<bool> miss, array<float> hs, array<float> lsArr, int total) =>
    bool found = false
    float structure = na
    float neckline = na
    int sz = array.size(cT)
    int gOff = total - sz
    int q = total - 1
    int kind = side == 1 ? -1 : 1
    int n = array.size(swK)
    int last = -1
    if n > 0
        for x = n - 1 to 0
            if last < 0 and array.get(swKind, x) == kind
                last := x
    if last >= 0 and array.get(swConf, last) == q
        int j = array.get(swK, last)
        float secondVal = array.get(swP, last)
        int y = last - 1
        bool stopScan = false
        while not found and not stopScan and y >= 0
            if array.get(swKind, y) == kind
                int k = array.get(swK, y)
                float elapsed = (array.get(cT, j - gOff) - array.get(cT, k - gOff)) / 60000.0
                if elapsed > maximum
                    stopScan := true
                else if elapsed >= minimum
                    bool ok = true
                    for w = k to q
                        if array.get(miss, w - gOff)
                            ok := false
                        if w > k and array.get(cT, w - gOff) - array.get(cT, w - 1 - gOff) != 300000
                            ok := false
                    if ok
                        float firstVal = array.get(swP, y)
                        float neck = side == 1 ? array.get(hs, k + 1 - gOff) : array.get(lsArr, k + 1 - gOff)
                        for w2 = k + 1 to j - 1
                            neck := side == 1 ? math.max(neck, array.get(hs, w2 - gOff)) : math.min(neck, array.get(lsArr, w2 - gOff))
                        if math.abs(firstVal - secondVal) <= tolerance and side * (neck - firstVal) >= excursion
                            found := true
                            neckline := neck
                            structure := side == 1 ? math.min(firstVal, secondVal) : math.max(firstVal, secondVal)
            y -= 1
    [found, structure, neckline]
''',
    eval='''if st.side != 0
    if f_confirm(st, vO, vC, lastSetupClose, st.boundary)
        f_emit(st, vC, bid, ask)
    else
        f_reject(st, "AWAIT_NECKLINE", "rejected")
else
    bool done = false
    for i = 0 to 1
        if not done
            int side = i == 0 ? 1 : -1
            [found, structure, neckline] = f_pivotPair(side, f_dist(cur.dX1), f_dist(cur.dX2), sepMin, sepMax, sCloseT, sMiss, sH, sL, nSetup)
            if found
                done := true
                string aerr = f_arm(st, cur, side, vC, structure, 1, neckline, vE9, vE15, vE30, vSlope, asOf, sessEnd)
                if aerr != ""
                    f_reject(st, aerr, "rejected")
                else
                    bool emitted = false
                    if side * (vC - neckline) > 0 and side * (vC - vO) > 0
                        st.confCount := 1
                        if cur.conf == 1
                            f_emit(st, na, bid, ask)
                            emitted := true
                    if not emitted
                        f_reject(st, "ARMED_AWAIT_NECKLINE", "rejected")
    if not done
        f_reject(st, "NO_CONFIRMED_PIVOT_PAIR", "rejected")''')


def build(name, m):
    coef = m['coef'] + '\n' + COMMON_COEF_TAIL.replace('@T1@', m['t1']).replace('@T2@', m['t2'])
    ev = '\n'.join((IND + line) if line.strip() else line for line in m['eval'].splitlines())
    out = CORE
    for key, val in (('@CFGVER@', m.get('cfgver', '1.0')), ('@VERNOTE@', m.get('vernote', '')),
                     ('@TITLETAG@', m.get('titletag', '')), ('@CAP@', m.get('cap', '64')),
                     ('@SETUP_HOOK@', m.get('setup_hook', '')),
                     ('@COEF_INPUTS@', coef), ('@EXTRA_INPUTS@', m['extra_inputs']),
                     ('@EXTRA_VALIDATION@', m['extra_validation']), ('@IS_TREND@', m['is_trend']),
                     ('@IS_FAR@', m['is_far']), ('@STACK_RULE@', m['stack']), ('@METHOD_FUNCS@', m['funcs']),
                     ('@METHOD_EVAL@', ev), ('@DIST_PLOTS@', m['dist_plots']), ('@SUMMARY@', m['summary']),
                     ('@NAME@', name)):
        out = out.replace(key, val)
    assert '@' not in out.replace('@version', ''), name
    return out


if __name__ == '__main__':
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    for name, m in METHODS.items():
        (dest / f'scalp_{name}.pine').write_text(build(name, m), encoding='utf-8', newline='\n')
        print('wrote', dest / f'scalp_{name}.pine')
