//+------------------------------------------------------------------+
//| Scalp_regular_ma_Native.mq5                                      |
//| Native MQL5 port of one scalping_system research method.         |
//+------------------------------------------------------------------+
// Python source mirrored: scalping_system/src/scalping/strategies/regular_ma/strategy.py and config.yaml
//   (package instrument-adaptive-scalping 1.0.0, strategy config version '1.0', schema_version 1), plus the
//   shared code it runs through: strategy_support.py (preflight, arm, directional_confirmation, emit,
//   distance), data.py (load_bars missing_before, closed_resample 5min), indicators.py
//   (compute_features_input), adaptation/profile.py, features.py, regime.py, policy.py, instrument.py
//   (round_price), execution/costs.py (round_trip_price), and the decision loop of cli.py run().
// Method: closed 5m bar inside the approach zone [approach_min, approach_max] beyond the nearest of EMA65, EMA200,
//   VWAP (ties by that order), stochastic on the pullback side of 50, EMA15/30 aligned unless the regime is
//   'range'; LIMIT at the level (structure = level), emitted after 1 (transition: 2) one-minute directional bars.
// Bars: 1m execution bars (fixture or LIVE M1). The 5m setup bars are built inside the script exactly as
//   closed_resample does: per session, 5 consecutive 1m bars aligned to the session start; a bucket with
//   any missing minute is skipped and the next 5m bar is flagged missing_before.
// Sessions: one session per UTC calendar date that has bars, [InpSessionStartMin, InpSessionEndMin) UTC,
//   no breaks (the Python package takes an explicit calendar file; the parity reference
//   mt5/native/parity/scalping_reference.py builds the same calendar). Bars outside the window are dropped.
// Indicators (5m): pandas ewm(span, adjust=False, min_periods=span) EMAs 9/15/30/65/200, Wilder ATR/RSI 14
//   (seed = sequential mean, reset on NaN), stochastic 14/3 (pandas Kahan rolling mean), session VWAP
//   (pandas Kahan group cumsum; NaN unless InpVolumeKind = traded), efficiency ratio 20 (pandas Kahan
//   rolling sum), slope = (EMA65 - EMA65[5]) / (5 ATR).
// Modes (InpDistanceMode = config 'mode'): legacy_static (effective unit = legacy_distance_unit), fixed_atr
//   (current 5m ATR), adaptive (same-bucket profile baseline from the prior profile_sessions complete
//   sessions, scaled by clamp(ATR / baseline, scale_min, scale_max)). All three are deterministic from the
//   bars alone and are reproduced. Distances = max(1, ceil(coefficient * effective / tick)) ticks.
// Tick arithmetic: Python uses Decimal(str(x)); here x / tick is snapped to the nearest integer when within
//   1e-13 relative, else floored or ceiled, and tick multiples are rebuilt from their decimal string.
// Instrument (no YAML here): tick size, constant spread (cost_model.spread), slippage_ticks,
//   fee_per_unit_per_side, cash per price unit (multiplier), short_allowed, volume kind are inputs;
//   pnl currency = account currency (no FX conversion). Defaults = configs/instruments/DEMO_FX.yaml values.
// Output per 1m bar: direction LONG|SHORT on an accepted proposal, NEUTRAL when the bar was evaluated
//   without one, NO_SIGNAL when cli.run would not evaluate the bar; status, phase, reasons (joined by |),
//   regime, latest closed 5m bar indicators, policy distances, candidate and proposal levels.
// Not reproduced: the execution Simulator (fills, exits, order_live feedback, cancellations), size_order
//   and risk_fraction / risk_cap / target_fractions / pyramiding / partial_size_policy sizing, eligible(),
//   quote and FX-conversion files (max_quote_age_seconds, quote spreads), reporting and run manifests,
//   gap_atr / adx / profile activity, excursion and traits (no decision uses them), the consumed-setup
//   duplicate guard (a setup bar can never be armed twice in this loop), Python config validation errors
//   beyond the input checks below. Fixed by the Python validator and therefore constants here: EMA periods
//   9/15/30/65/200, RSI 14, stochastic 14/3, extreme levels 20/80, bucket 30 min, ATR 14, ER 20, slope lag 5,
//   setup 5min, execution 1min; version '1.0' only (the 15/30-minute setup variants need a named non-1.0 config).
// LIVE mode: CopyRates(_Symbol, PERIOD_M1) closed bars only (shift 1); server time converted to UTC with
//   InpLiveServerOffsetMin (-1 = TimeTradeServer() - TimeGMT()). Writes native_signals/<name>_<symbol>_M1.csv.
// No trading calls of any kind.
// PARITY: pending
#property strict
#property script_show_inputs
#property version "1.00"
#property description "scalping_system regular_ma native port (instrument-adaptive-scalping 1.0.0, config 1.0). PARITY: pending"

enum ENUM_SCALP_RUN   { MODE_LIVE = 0, MODE_FIXTURE = 1 };
enum ENUM_SCALP_DIST  { DIST_LEGACY_STATIC = 0, DIST_FIXED_ATR = 1, DIST_ADAPTIVE = 2 };
enum ENUM_SCALP_VOL   { SCALP_VOLUME_TRADED = 0, SCALP_VOLUME_TICK = 1, SCALP_VOLUME_UNKNOWN = 2 };

input ENUM_SCALP_RUN  InpMode                 = MODE_FIXTURE;                    // LIVE (chart symbol, M1) or FIXTURE (CSV)
input string          InpFixtureIn            = "eurusd_1m.csv";                 // under MQL5/Files (1m bars, UTC)
input string          InpFixtureOut           = "scalp_regular_ma__eurusd_1m.mt5.csv"; // under MQL5/Files
input int             InpLiveBars             = 50000;                           // LIVE: closed M1 bars (adaptive needs 20 prior complete sessions)
input int             InpLiveServerOffsetMin  = -1;                              // LIVE: server minus UTC minutes, -1 = auto
input ENUM_SCALP_DIST InpDistanceMode         = DIST_ADAPTIVE;                   // mode (config.yaml: adaptive)
input int             InpSessionStartMin      = 0;                               // session window start, UTC minutes (0..1439)
input int             InpSessionEndMin        = 1440;                            // session window end, UTC minutes (1..1440)
input double          InpTickSize             = 0.00001;                         // instrument tick_size (LIVE: 0 = symbol tick)
input double          InpSpread               = 0.00001;                         // cost_model.spread (price units)
input double          InpSlippageTicks        = 0.1;                             // cost_model.slippage_ticks
input double          InpFeePerUnitPerSide    = 0.0;                             // cost_model.fee_per_unit_per_side
input double          InpCashPerPriceUnit     = 1.0;                             // multiplier (x lot size when quoted in lots)
input bool            InpShortAllowed         = true;                            // short_allowed
input ENUM_SCALP_VOL  InpVolumeKind           = SCALP_VOLUME_TICK;                     // volume_kind (VWAP only when traded)
input double          InpCoefApproachMin      = 1.0;                             // coefficients.approach_min
input double          InpCoefApproachMax      = 1.5;                             // coefficients.approach_max
input double          InpCoefStop             = 0.5;                             // coefficients.stop
input double          InpCoefTarget1          = 0.5;                             // coefficients.target1
input double          InpCoefTarget2          = 1.5;                             // coefficients.target2
input int             InpConfirmationBars     = 1;                               // confirmation_bars (validator: 1)
input int             InpStrongConfirmBars    = 2;                               // strong_confirmation_bars (validator: 2)
input int             InpExpiry               = 15;                              // expiry minutes (1..15)
input int             InpMaxHold              = 15;                              // max_hold minutes (1..15)
input double          InpLegacyDistanceUnit   = 1.0;                             // legacy_distance_unit
input double          InpMaxStopAtr           = 5.0;                             // max_stop_atr
input int             InpProfileSessions      = 20;                              // adaptation.profile_sessions
input int             InpMinBucketObs         = 10;                              // adaptation.min_bucket_observations
input double          InpDirEnterEr           = 0.45;                            // adaptation.directional_enter_er
input double          InpDirEnterSlope        = 0.05;                            // adaptation.directional_enter_slope
input double          InpDirExitEr            = 0.35;                            // adaptation.directional_exit_er
input double          InpDirExitSlope         = 0.035;                           // adaptation.directional_exit_slope
input double          InpRangeEnterEr         = 0.25;                            // adaptation.range_enter_er
input double          InpRangeEnterSlope      = 0.025;                           // adaptation.range_enter_slope
input double          InpRangeExitEr          = 0.35;                            // adaptation.range_exit_er
input double          InpRangeExitSlope       = 0.04;                            // adaptation.range_exit_slope
input int             InpPersistence          = 3;                               // adaptation.persistence
input double          InpVolatilityLow        = 0.75;                            // adaptation.volatility_low
input double          InpVolatilityElevated   = 1.5;                             // adaptation.volatility_elevated
input double          InpVolatilityExtreme    = 2.5;                             // adaptation.volatility_extreme
input double          InpScaleMin             = 0.5;                             // adaptation.scale_min (>= 0.5)
input double          InpScaleMax             = 2.0;                             // adaptation.scale_max (<= 2.0)
input double          InpMaxSpreadRatio       = 0.15;                            // adaptation.max_spread_ratio
input double          InpMinTargetCostRatio   = 3.0;                             // adaptation.min_target_cost_ratio

const string SCANNER_ID = "scalp_regular_ma";
const string METHOD_ID  = "regular_ma";

#define KIND_MARKET 0
#define KIND_LIMIT  1
#define KIND_STOP   2

//--- 1m bars
long     g_t[];
double   g_o[], g_h[], g_l[], g_c[], g_v[];
int      g_n = 0;
int      g_sess[];
bool     g_miss1[];
//--- sessions
long     g_s_start[], g_s_end[];
int      g_ns = 0;
//--- 5m setup bars
long     s_t[];
double   s_o[], s_h[], s_l[], s_c[], s_v[];
int      s_sess[], s_bucket[];
bool     s_miss[];
int      g_m = 0;
//--- 5m indicators
double   i_e9[], i_e15[], i_e30[], i_e65[], i_e200[], i_atr[], i_rsi[], i_stoch[], i_vwap[], i_er[], i_slope[];
//--- tick arithmetic
double   g_tick = 0.0;
int      g_tick_digits = 0;
double   g_cost = 0.0;
//--- coefficients (config 'coefficients', order of config.yaml)
string   g_coef_name[];
double   g_coef_val[];
int      g_ncoef = 0;
//--- profile
bool     pr_ready = false;
bool     pr_has[48];
bool     pr_bucket_ready[48];
double   pr_atr[48];
//--- regime state
bool     r_init = false;
string   r_label = "transition", r_cand = "transition", r_vol = "unknown", r_reasons = "";
int      r_sign = 0, r_count = 0;
//--- features of the latest evaluated setup bar
double   f_atr, f_baseline, f_volratio, f_er, f_slope, f_spread_atr, f_bid, f_ask;
bool     f_has_baseline = false;
string   f_reasons = "";
//--- policy (current) and frozen policy
double   p_eff;
bool     p_has_eff = false;
long     p_dist[];
int      p_allowed = 0, p_conf = 1, p_hold = 15;
bool     p_restrict = false;
bool     p_ready = false;
string   p_reasons = "", p_regime = "transition";
double   fz_eff;
long     fz_dist[];
int      fz_conf = 1;
//--- strategy state
string   st_phase = "IDLE";
int      st_count = 0;
bool     c_has = false;
int      c_side = 0, c_kind = 0;
double   c_entry, c_structure, c_stop, c_extra;
string   c_extra_s = "";
long     c_stop_n = 0, c_armed_at = 0, c_expiry = 0, c_last_conf = -1;
//--- decision of the current bar
string   d_status = "", d_reasons = "";
bool     d_prop = false;
int      d_side = 0;
double   d_entry, d_stop, d_t1, d_t2;
//--- per-row outputs
string   o_dir[], o_status[], o_phase[], o_reasons[], o_regime[], o_setup_time[], o_cexp[], o_cextra_s[];
double   o_ind[];          // g_n x 11
double   o_num[];          // g_n x NUMCOLS (baseline .. confirmation_count, extra, signal block)
#define I_APPROACH_MIN 0
#define I_APPROACH_MAX 1
#define I_STOP 2
#define I_TARGET1 3
#define I_TARGET2 4
#define EXTRA_NUM 0
const string EXTRA_COL = "cand_level_name";

//+------------------------------------------------------------------+
union ScalpDblBits { double d; long l; };
double NaN() { ScalpDblBits u; u.l = 0x7FF8000000000000; return u.d; }
bool   IsNum(const double v) { return MathIsValidNumber(v); }
string Num(const double v) { if(!MathIsValidNumber(v)) return ""; return DoubleToString(v, 10); }
string TimeStr(const long t) { string s = TimeToString((datetime)t, TIME_DATE | TIME_SECONDS); StringReplace(s, ".", "-"); return s; }

void AddReason(string &list, const string r)
{
   string parts[];
   int k = (StringLen(list) > 0) ? StringSplit(list, ',', parts) : 0;
   for(int i = 0; i < k; i++) if(parts[i] == r) return;
   list = (StringLen(list) > 0) ? list + "," + r : r;
}
void AddReasons(string &list, const string more)
{
   if(StringLen(more) == 0) return;
   string parts[];
   int k = StringSplit(more, ',', parts);
   for(int i = 0; i < k; i++) AddReason(list, parts[i]);
}

//+------------------------------------------------------------------+
//| Decimal emulation: floor/ceil of Decimal(str(x)) / tick          |
//+------------------------------------------------------------------+
long TickFloor(const double x)
{
   double q = x / g_tick, r = MathRound(q);
   if(MathAbs(q - r) <= 1e-13 * MathMax(1.0, MathAbs(q))) return (long)r;
   return (long)MathFloor(q);
}
long TickCeil(const double x)
{
   double q = x / g_tick, r = MathRound(q);
   if(MathAbs(q - r) <= 1e-13 * MathMax(1.0, MathAbs(q))) return (long)r;
   return (long)MathCeil(q);
}
double TickPrice(const long n) { return StringToDouble(DoubleToString((double)n * g_tick, g_tick_digits)); }
int TickDigits(const double tick)
{
   int d = 0;
   while(d < 10 && MathAbs(tick * MathPow(10.0, d) - MathRound(tick * MathPow(10.0, d))) > 1e-9) d++;
   return d;
}

//+------------------------------------------------------------------+
//| loading                                                          |
//+------------------------------------------------------------------+
void ResizeBars(const int n)
{
   ArrayResize(g_t, n, 65536); ArrayResize(g_o, n, 65536); ArrayResize(g_h, n, 65536);
   ArrayResize(g_l, n, 65536); ArrayResize(g_c, n, 65536); ArrayResize(g_v, n, 65536);
}

bool InWindow(const long t)
{
   long mod = (t % 86400) / 60;
   return mod >= InpSessionStartMin && mod < InpSessionEndMin;
}

bool LoadFixture(const string path)
{
   int h = FileOpen(path, FILE_READ | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) { PrintFormat("%s: cannot open fixture %s (error %d)", SCANNER_ID, path, GetLastError()); return false; }
   g_n = 0;
   bool header = true;
   while(!FileIsEnding(h))
   {
      string line = FileReadString(h);
      StringTrimLeft(line); StringTrimRight(line);
      if(StringLen(line) == 0) continue;
      if(header)
      {
         header = false;
         if(StringFind(line, "time") == 0) continue;
      }
      string f[];
      int nf = StringSplit(line, ',', f);
      if(nf < 5) continue;
      string ts = f[0];
      StringReplace(ts, "-", ".");
      long t = (long)StringToTime(ts);
      if(!InWindow(t)) continue;
      ResizeBars(g_n + 1);
      g_t[g_n] = t;
      g_o[g_n] = StringToDouble(f[1]);
      g_h[g_n] = StringToDouble(f[2]);
      g_l[g_n] = StringToDouble(f[3]);
      g_c[g_n] = StringToDouble(f[4]);
      g_v[g_n] = (nf > 5 && StringLen(f[5]) > 0) ? StringToDouble(f[5]) : NaN();
      g_n++;
   }
   FileClose(h);
   if(g_n == 0) PrintFormat("%s: fixture %s has no bars inside the session window", SCANNER_ID, path);
   return g_n > 0;
}

bool LoadLive()
{
   MqlRates r[];
   int got = CopyRates(_Symbol, PERIOD_M1, 1, InpLiveBars, r);   // closed bars only, oldest first
   if(got <= 0) { PrintFormat("%s: CopyRates M1 failed on %s (error %d)", SCANNER_ID, _Symbol, GetLastError()); return false; }
   long offset = (InpLiveServerOffsetMin >= 0) ? (long)InpLiveServerOffsetMin * 60
                 : (long)MathRound((double)((long)TimeTradeServer() - (long)TimeGMT()) / 1800.0) * 1800;
   g_n = 0;
   for(int i = 0; i < got; i++)
   {
      long t = (long)r[i].time - offset;
      if(!InWindow(t)) continue;
      ResizeBars(g_n + 1);
      g_t[g_n] = t; g_o[g_n] = r[i].open; g_h[g_n] = r[i].high; g_l[g_n] = r[i].low; g_c[g_n] = r[i].close;
      g_v[g_n] = (double)r[i].tick_volume;
      g_n++;
   }
   if(g_n == 0) PrintFormat("%s: no M1 bars inside the session window", SCANNER_ID);
   return g_n > 0;
}

//+------------------------------------------------------------------+
//| sessions, 1m missing_before (data.py load_bars)                  |
//+------------------------------------------------------------------+
void BuildSessions()
{
   ArrayResize(g_sess, g_n); ArrayResize(g_miss1, g_n);
   g_ns = 0;
   for(int i = 0; i < g_n; i++)
   {
      long day = g_t[i] / 86400;
      long st = day * 86400 + (long)InpSessionStartMin * 60;
      if(g_ns == 0 || g_s_start[g_ns - 1] != st)
      {
         ArrayResize(g_s_start, g_ns + 1, 256); ArrayResize(g_s_end, g_ns + 1, 256);
         g_s_start[g_ns] = st; g_s_end[g_ns] = day * 86400 + (long)InpSessionEndMin * 60;
         g_ns++;
      }
      g_sess[i] = g_ns - 1;
   }
   for(int i = 0; i < g_n; i++)
   {
      g_miss1[i] = false;
      if(i == 0) continue;
      long lo = MathMax(g_s_start[g_sess[i]], g_t[i - 1] + 60);
      g_miss1[i] = (lo < g_t[i]);
   }
}

//+------------------------------------------------------------------+
//| data.py closed_resample(bars, '5min', as_of, calendar)           |
//+------------------------------------------------------------------+
void ResizeSetup(const int n)
{
   ArrayResize(s_t, n, 16384); ArrayResize(s_o, n, 16384); ArrayResize(s_h, n, 16384); ArrayResize(s_l, n, 16384);
   ArrayResize(s_c, n, 16384); ArrayResize(s_v, n, 16384); ArrayResize(s_sess, n, 16384); ArrayResize(s_bucket, n, 16384);
   ArrayResize(s_miss, n, 16384);
}

void Resample()
{
   g_m = 0;
   long as_of = g_t[g_n - 1] + 60;
   long prev_close = 0;
   int  prev_sess = -1;
   int i = 0;
   while(i < g_n)
   {
      int ss = g_sess[i];
      if(ss != prev_sess) { prev_sess = ss; prev_close = g_s_start[ss]; }
      long off = (g_t[i] - g_s_start[ss]) / 300;
      int j = i;
      while(j + 1 < g_n && g_sess[j + 1] == ss && (g_t[j + 1] - g_s_start[ss]) / 300 == off) j++;
      long opening = g_s_start[ss] + off * 300, closing = opening + 300;
      bool ok = (j - i + 1) == 5 && closing <= as_of && closing <= g_s_end[ss];
      if(ok) for(int q = 0; q < 5; q++) if(g_t[i + q] != opening + 60 * q) ok = false;
      if(ok)
      {
         long need = (opening - prev_close) / 60;
         long have = 0;
         int q = i - 1;
         while(q >= 0 && g_sess[q] == ss && g_t[q] >= prev_close) { have++; q--; }
         bool gap = (have != need);
         double vol = 0.0;
         bool vnan = false;
         double hi = g_h[i], lo = g_l[i];
         bool miss = gap;
         for(int x = 0; x < 5; x++)
         {
            if(!IsNum(g_v[i + x])) vnan = true; else vol += g_v[i + x];
            if(g_h[i + x] > hi) hi = g_h[i + x];
            if(g_l[i + x] < lo) lo = g_l[i + x];
            if(g_miss1[i + x]) miss = true;
         }
         ResizeSetup(g_m + 1);
         s_t[g_m] = closing; s_o[g_m] = g_o[i]; s_h[g_m] = hi; s_l[g_m] = lo; s_c[g_m] = g_c[i + 4];
         s_v[g_m] = vnan ? NaN() : vol; s_sess[g_m] = ss; s_bucket[g_m] = (int)((opening - g_s_start[ss]) / 1800);
         s_miss[g_m] = miss;
         g_m++;
         prev_close = closing;
      }
      i = j + 1;
   }
}

//+------------------------------------------------------------------+
//| indicators.py                                                    |
//+------------------------------------------------------------------+
void EmaPandas(const double &x[], const int n, double &out[])      // ewm(span=n, adjust=False, min_periods=n)
{
   int size = ArraySize(x);
   ArrayResize(out, size);
   ArrayInitialize(out, NaN());
   if(size == 0) return;
   double a = 2.0 / (n + 1.0);
   double w = x[0];
   int nobs = 1;
   if(nobs >= n) out[0] = w;
   for(int i = 1; i < size; i++)
   {
      double v = x[i];
      if(w != v) w = ((1.0 - a) * w + a * v) / ((1.0 - a) + a);
      nobs++;
      if(nobs >= n) out[i] = w;
   }
}

void Wilder(const double &x[], const int n, double &out[])
{
   int size = ArraySize(x);
   ArrayResize(out, size);
   ArrayInitialize(out, NaN());
   double seed = 0.0, prior = 0.0;
   int cnt = 0;
   bool have = false;
   for(int i = 0; i < size; i++)
   {
      double v = x[i];
      if(!IsNum(v)) { cnt = 0; seed = 0.0; have = false; }
      else if(!have)
      {
         seed += v; cnt++;
         if(cnt == n) { prior = seed / n; have = true; out[i] = prior; }
      }
      else { prior = (prior * (n - 1) + v) / n; out[i] = prior; }
   }
}

void RollKahan(const double &x[], const int w, const bool mean, double &out[])   // pandas roll_sum / roll_mean, min_periods = w
{
   int size = ArraySize(x);
   ArrayResize(out, size);
   ArrayInitialize(out, NaN());
   double sx = 0.0, ca = 0.0, cr = 0.0, prev = NaN(), y, t;
   int nobs = 0, ncs = 0, neg = 0;
   for(int i = 0; i < size; i++)
   {
      int s = MathMax(0, i + 1 - w);
      if(i > 0)
      {
         int ps = MathMax(0, i - w);
         for(int j = ps; j < s; j++)
         {
            double v = x[j];
            if(!IsNum(v)) continue;
            nobs--; y = -v - cr; t = sx + y; cr = t - sx - y; sx = t;
            if(v < 0) neg--;
         }
      }
      else prev = x[0];
      double v = x[i];
      if(IsNum(v))
      {
         nobs++; y = v - ca; t = sx + y; ca = t - sx - y; sx = t;
         if(v < 0) neg++;
         if(IsNum(prev) && v == prev) ncs++; else ncs = 1;
         prev = v;
      }
      if(nobs >= w && nobs > 0)
      {
         if(!mean) out[i] = (ncs >= nobs) ? prev * nobs : sx;
         else
         {
            double r = sx / nobs;
            if(ncs >= nobs) r = prev;
            else if(neg == 0 && r < 0) r = 0.0;
            else if(neg == nobs && r > 0) r = 0.0;
            out[i] = r;
         }
      }
   }
}

void Indicators()
{
   int m = g_m;
   EmaPandas(s_c, 9, i_e9); EmaPandas(s_c, 15, i_e15); EmaPandas(s_c, 30, i_e30);
   EmaPandas(s_c, 65, i_e65); EmaPandas(s_c, 200, i_e200);
   double tr[], gain[], loss[], g[], l[], raw[], absd[], denom[];
   ArrayResize(tr, m); ArrayResize(gain, m); ArrayResize(loss, m); ArrayResize(raw, m); ArrayResize(absd, m);
   for(int q = 0; q < m; q++)
   {
      if(q == 0) { tr[q] = s_h[q] - s_l[q]; gain[q] = NaN(); loss[q] = NaN(); absd[q] = NaN(); }
      else
      {
         double pc = s_c[q - 1];
         tr[q] = MathMax(s_h[q] - s_l[q], MathMax(MathAbs(s_h[q] - pc), MathAbs(s_l[q] - pc)));
         double ch = s_c[q] - s_c[q - 1];
         gain[q] = MathMax(ch, 0.0); loss[q] = -MathMin(ch, 0.0); absd[q] = MathAbs(ch);
      }
   }
   Wilder(tr, 14, i_atr);
   Wilder(gain, 14, g); Wilder(loss, 14, l);
   ArrayResize(i_rsi, m);
   for(int q = 0; q < m; q++)
   {
      double gq = g[q], lq = l[q];
      if(!IsNum(gq) || !IsNum(lq)) { i_rsi[q] = NaN(); continue; }
      if(lq == 0) i_rsi[q] = (gq > 0) ? 100.0 : 50.0;
      else i_rsi[q] = 100.0 - 100.0 / (1.0 + gq / lq);
   }
   for(int q = 0; q < m; q++)
   {
      if(q < 13) { raw[q] = NaN(); continue; }
      double lo = s_l[q], hi = s_h[q];
      for(int x = q - 13; x <= q; x++) { if(s_l[x] < lo) lo = s_l[x]; if(s_h[x] > hi) hi = s_h[x]; }
      double rng = hi - lo;
      raw[q] = (rng == 0) ? 50.0 : 100.0 * (s_c[q] - lo) / rng;
   }
   RollKahan(raw, 3, true, i_stoch);
   ArrayResize(i_vwap, m);
   ArrayInitialize(i_vwap, NaN());
   if(InpVolumeKind == SCALP_VOLUME_TRADED)
   {
      double nu = 0, de = 0, cn = 0, cd = 0, y, t;
      bool known = true;
      int cur = -1;
      for(int q = 0; q < m; q++)
      {
         if(s_sess[q] != cur) { cur = s_sess[q]; nu = 0; de = 0; cn = 0; cd = 0; known = true; }
         double v = s_v[q];
         if(!IsNum(v)) known = false;
         double vv = IsNum(v) ? v : 0.0;
         double typ = (s_h[q] + s_l[q] + s_c[q]) / 3.0;
         y = typ * vv - cn; t = nu + y; cn = t - nu - y; nu = t;
         y = vv - cd; t = de + y; cd = t - de - y; de = t;
         i_vwap[q] = (known && de != 0) ? nu / de : NaN();
      }
   }
   RollKahan(absd, 20, false, denom);
   ArrayResize(i_er, m); ArrayResize(i_slope, m);
   ArrayInitialize(i_er, NaN()); ArrayInitialize(i_slope, NaN());
   for(int q = 0; q < m; q++)
   {
      double dn = denom[q];
      if(IsNum(dn))
      {
         if(dn == 0) i_er[q] = 0.0;
         else if(q >= 20) i_er[q] = MathAbs(s_c[q] - s_c[q - 20]) / dn;
      }
      if(q >= 5 && IsNum(i_atr[q]) && i_atr[q] != 0 && IsNum(i_e65[q]) && IsNum(i_e65[q - 5]))
         i_slope[q] = (i_e65[q] - i_e65[q - 5]) / (5.0 * i_atr[q]);
   }
}

//+------------------------------------------------------------------+
//| adaptation/profile.py build_profile (ATR baseline part)          |
//+------------------------------------------------------------------+
double Median(const double &v[], const int n)
{
   if(n == 0) return NaN();
   double w[];
   ArrayResize(w, n);
   for(int i = 0; i < n; i++) w[i] = v[i];
   ArraySort(w);
   if(n % 2 == 1) return w[n / 2];
   return (w[n / 2 - 1] + w[n / 2]) / 2.0;
}

void BuildProfile(const long cutoff)
{
   int    cnt[];  bool bad[];  int first[];
   ArrayResize(cnt, g_ns); ArrayResize(bad, g_ns); ArrayResize(first, g_ns);
   ArrayInitialize(cnt, 0); ArrayInitialize(first, -1);
   for(int s = 0; s < g_ns; s++) bad[s] = false;
   for(int q = 0; q < g_m; q++)
   {
      int s = s_sess[q];
      if(first[s] < 0) first[s] = q;
      cnt[s]++;
      if(s_miss[q]) bad[s] = true;
   }
   int completed[];
   int nc = 0;
   for(int s = 0; s < g_ns; s++)
   {
      if(cnt[s] == 0) continue;
      long expected = (g_s_end[s] - g_s_start[s]) / 300;
      if(g_s_end[s] <= cutoff && !bad[s] && cnt[s] == expected) { ArrayResize(completed, nc + 1, 64); completed[nc++] = s; }
   }
   int from = MathMax(0, nc - InpProfileSessions);
   int used = nc - from;
   for(int b = 0; b < 48; b++) { pr_has[b] = false; pr_bucket_ready[b] = false; pr_atr[b] = NaN(); }
   double meds[];
   ArrayResize(meds, MathMax(1, used));
   bool any = false, all_ready = true;
   for(int b = 0; b < 48; b++)
   {
      int nm = 0, nvalid = 0;
      double valid[];
      ArrayResize(valid, MathMax(1, used));
      for(int c = from; c < nc; c++)
      {
         int s = completed[c];
         double vals[];
         int nv = 0;
         bool present = false;
         for(int q = first[s]; q < g_m && s_sess[q] == s; q++)
         {
            if(s_bucket[q] != b) continue;
            present = true;
            if(IsNum(i_atr[q])) { ArrayResize(vals, nv + 1, 16); vals[nv++] = i_atr[q]; }
         }
         if(!present) continue;
         nm++;
         double md = Median(vals, nv);
         if(IsNum(md) && md > 0) valid[nvalid++] = md;
      }
      if(nm == 0) continue;
      any = true;
      pr_has[b] = true;
      pr_atr[b] = (nvalid > 0) ? Median(valid, nvalid) : NaN();
      pr_bucket_ready[b] = nvalid >= InpMinBucketObs;
      if(!pr_bucket_ready[b]) all_ready = false;
   }
   pr_ready = any && used == InpProfileSessions && all_ready;
}

//+------------------------------------------------------------------+
//| features.py compute_behavior_features + regime.py update_regime  |
//+------------------------------------------------------------------+
void Features(const int q)
{
   double at = i_atr[q];
   int b = s_bucket[q];
   f_has_baseline = (b >= 0 && b < 48 && pr_has[b] && pr_bucket_ready[b] && pr_ready);
   f_baseline = f_has_baseline ? pr_atr[b] : NaN();
   f_volratio = f_has_baseline ? at / f_baseline : NaN();
   f_atr = at; f_er = i_er[q]; f_slope = i_slope[q];
   f_spread_atr = (IsNum(at) && at > 0) ? InpSpread / at : NaN();
   f_reasons = "";
   if(!IsNum(at) || !IsNum(f_er) || !IsNum(f_slope) || !IsNum(s_c[q]) || at <= 0) AddReason(f_reasons, "INVALID_FEATURES");
   if(s_miss[q]) f_reasons = (StringLen(f_reasons) > 0) ? f_reasons + ",MISSING_BAR" : "MISSING_BAR";
   f_bid = s_c[q] - InpSpread / 2.0;
   f_ask = s_c[q] + InpSpread / 2.0;
}

void UpdateRegime()
{
   r_init = true;
   string reasons = f_reasons;
   double ratio = f_spread_atr;
   if(!IsNum(ratio) || ratio < 0) reasons = (StringLen(reasons) > 0) ? reasons + ",UNKNOWN_COSTS" : "UNKNOWN_COSTS";
   else if(ratio > InpMaxSpreadRatio) reasons = (StringLen(reasons) > 0) ? reasons + ",ABNORMAL_SPREAD" : "ABNORMAL_SPREAD";
   string vol = "unknown";
   if(f_has_baseline)
   {
      double v = f_volratio;
      if(IsNum(v) && v > InpVolatilityExtreme) vol = "extreme";
      else if(IsNum(v) && v > InpVolatilityElevated) vol = "elevated";
      else if(IsNum(v) && v < InpVolatilityLow) vol = "low";
      else vol = "normal";
   }
   if(vol == "extreme") reasons = (StringLen(reasons) > 0) ? reasons + ",EXTREME_VOLATILITY" : "EXTREME_VOLATILITY";
   if(StringLen(reasons) > 0)
   {
      r_reasons = reasons; r_vol = vol; r_count = 0; r_cand = r_label;
      return;
   }
   double er = f_er, sl = MathAbs(f_slope);
   string cand;
   if(r_label == "directional")
      cand = (er < InpDirExitEr || sl < InpDirExitSlope || (r_sign != 0 && f_slope * r_sign <= 0)) ? "transition" : "directional";
   else if(r_label == "range")
      cand = (er > InpRangeExitEr || sl > InpRangeExitSlope) ? "transition" : "range";
   else
      cand = (er >= InpDirEnterEr && sl >= InpDirEnterSlope) ? "directional"
             : ((er <= InpRangeEnterEr && sl <= InpRangeEnterSlope) ? "range" : "transition");
   int count = (cand != r_label) ? ((cand == r_cand) ? r_count + 1 : 1) : 0;
   string label = (count >= InpPersistence) ? cand : r_label;
   int sign = 0;
   if(label == "directional")
      sign = (r_label == "directional" && r_sign != 0) ? r_sign : ((f_slope > 0) ? 1 : ((f_slope < 0) ? -1 : 0));
   r_sign = sign; r_label = label; r_cand = cand; r_count = (label == cand) ? 0 : count; r_vol = vol; r_reasons = "";
}

//+------------------------------------------------------------------+
//| policy.py resolve_policy                                         |
//+------------------------------------------------------------------+
void ResolvePolicy(const bool missing_1m)
{
   string reasons = "";
   AddReasons(reasons, r_reasons);
   AddReasons(reasons, f_reasons);
   if(missing_1m) AddReason(reasons, "MISSING_BAR");
   double eff = NaN();
   bool has = false;
   if(InpDistanceMode == DIST_LEGACY_STATIC) { eff = InpLegacyDistanceUnit; has = true; }
   else if(InpDistanceMode == DIST_FIXED_ATR) { eff = f_atr; has = true; }
   else if(f_has_baseline && pr_ready && f_atr != 0 && IsNum(f_atr))
   {
      eff = f_baseline * MathMin(InpScaleMax, MathMax(InpScaleMin, f_atr / f_baseline));
      has = true;
   }
   else AddReason(reasons, "NOT_READY_PROFILE");
   if(!has || !IsNum(eff) || eff <= 0) { AddReason(reasons, "NOT_READY_ATR"); has = false; eff = NaN(); }
   if(has && IsNum(InpSpread)) { if(InpSpread / eff > InpMaxSpreadRatio) AddReason(reasons, "SPREAD_EFFECTIVE_ATR"); }
   else AddReason(reasons, "UNKNOWN_COSTS");
   if(METHOD_ID == "trend" && r_label == "range") AddReason(reasons, "RANGE_TREND_PAUSE");
   p_restrict = (r_label == "directional");
   p_allowed = p_restrict ? r_sign : 0;
   p_has_eff = has; p_eff = eff;
   ArrayResize(p_dist, g_ncoef);
   for(int k = 0; k < g_ncoef; k++) p_dist[k] = has ? MathMax((long)1, TickCeil(g_coef_val[k] * eff)) : 0;
   p_conf = (r_label == "transition") ? InpStrongConfirmBars : InpConfirmationBars;
   p_hold = MathMin(InpMaxHold, (r_vol == "elevated") ? 10 : 15);
   p_reasons = reasons;
   p_ready = (StringLen(reasons) == 0);
   p_regime = r_label;
}

bool Allowed(const int side) { return !p_restrict || side == p_allowed; }
double DistPrice(const int k) { return TickPrice(p_dist[k]); }

//+------------------------------------------------------------------+
//| strategy_support.py                                              |
//+------------------------------------------------------------------+
void Rej(const string reason, const string status)
{
   d_status = status; d_reasons = reason; StringReplace(d_reasons, ",", "|"); d_prop = false;
}
void Rej(const string reason) { Rej(reason, "rejected"); }
void ClearCand() { c_has = false; c_extra_s = ""; c_last_conf = -1; }

string Preflight(const int k, const long asof, const long sclose)
{
   if(asof >= sclose)
   {
      st_phase = c_has ? "EXPIRED" : "IDLE"; ClearCand(); st_count = 0;
      return "SESSION_CLOSED";
   }
   if(st_phase == "EXPIRED" || st_phase == "INVALIDATED" || st_phase == "ORDER_PROPOSED")
   {
      st_phase = "IDLE"; ClearCand(); st_count = 0;
   }
   if(c_has)
   {
      if(asof >= c_expiry) { st_phase = "EXPIRED"; ClearCand(); st_count = 0; return "EXPIRED"; }
      bool hit = (c_side == 1) ? (g_l[k] <= c_stop) : (g_h[k] >= c_stop);
      if(hit) { st_phase = "INVALIDATED"; ClearCand(); st_count = 0; return "STRUCTURAL_INVALIDATION"; }
   }
   if(!p_ready)
   {
      st_phase = c_has ? "INVALIDATED" : "IDLE"; ClearCand(); st_count = 0;
      return p_reasons;
   }
   if(c_has && !Allowed(c_side)) { st_phase = "INVALIDATED"; ClearCand(); st_count = 0; return "REGIME_CANCELLED"; }
   return "";
}

string Arm(const int side, const double entry, const double structure, const int kind, const long asof, const long sclose,
           const int q, const double extra, const string extra_s)
{
   if(!Allowed(side)) return "REGIME_DIRECTION";
   if(p_regime == "directional" && (METHOD_ID == "trend" || METHOD_ID == "regular_ma" || METHOD_ID == "base"))
   {
      if(!(side * (i_e9[q] - i_e15[q]) > 0 && side * (i_e15[q] - i_e30[q]) > 0 && side * f_slope > 0))
         return "REGIME_STACK_ALIGNMENT";
   }
   if(side < 0 && !InpShortAllowed) return "SHORT_UNAVAILABLE";
   long sn = (side == 1) ? TickFloor(structure) - p_dist[I_STOP] : TickCeil(structure) + p_dist[I_STOP];
   c_has = true; c_side = side; c_entry = entry; c_structure = structure; c_stop_n = sn; c_stop = TickPrice(sn);
   c_kind = kind; c_armed_at = asof; c_expiry = MathMin(asof + (long)InpExpiry * 60, sclose);
   c_extra = extra; c_extra_s = extra_s; c_last_conf = -1;
   st_phase = "ARMED"; st_count = 0;
   fz_eff = p_eff; fz_conf = p_conf;
   ArrayResize(fz_dist, g_ncoef);
   for(int x = 0; x < g_ncoef; x++) fz_dist[x] = p_dist[x];
   return "";
}

bool Confirm(const bool execution, const int k, const int q, const bool has_boundary, const double boundary)
{
   long avail = execution ? g_t[k] + 60 : s_t[q];
   double cl = execution ? g_c[k] : s_c[q], op = execution ? g_o[k] : s_o[q];
   if(avail <= c_armed_at) return false;
   if(c_last_conf == avail) return false;
   bool valid = c_side * (cl - op) > 0;
   if(has_boundary) valid = valid && c_side * (cl - boundary) > 0;
   st_count = valid ? st_count + 1 : 0;
   c_last_conf = avail;
   st_phase = "CONFIRMING";
   return st_count >= fz_conf;
}

bool Emit(const bool has_entry, const double entry_in)
{
   int s = c_side;
   double x = has_entry ? entry_in : c_entry;
   bool down = ((s == 1) == (c_kind == KIND_LIMIT));
   long en = down ? TickFloor(x) : TickCeil(x);
   long sn = c_stop_n;
   double ep = TickPrice(en), sp = TickPrice(sn);
   long gap = en - sn;
   if(s * gap < 1 || TickPrice(gap < 0 ? -gap : gap) > InpMaxStopAtr * fz_eff)
   { st_phase = "INVALIDATED"; Rej("INVALID_OR_DISTANT_STOP"); return false; }
   if(c_kind == KIND_LIMIT)
   {
      double quote = (s == 1) ? f_ask : f_bid;
      if(!(s * (quote - ep) > 0)) { st_phase = "INVALIDATED"; Rej("NO_PULLBACK_LIMIT"); return false; }
   }
   long t1 = en + s * fz_dist[I_TARGET1], t2 = en + s * fz_dist[I_TARGET2];
   double lhs = TickPrice(fz_dist[I_TARGET1]), rhs = InpMinTargetCostRatio * g_cost;
   if(lhs <= rhs || MathAbs(lhs - rhs) <= 1e-12 * MathMax(MathAbs(lhs), MathAbs(rhs)))
   { st_phase = "INVALIDATED"; Rej("TARGET_COST_FILTER"); return false; }
   if(METHOD_ID == "far_ma" && s * (c_extra - ep) < lhs + g_cost)
   { st_phase = "INVALIDATED"; Rej("TARGET_MEAN_FILTER"); return false; }
   st_phase = "ORDER_PROPOSED";
   d_status = "accepted"; d_reasons = ""; d_prop = true;
   d_side = s; d_entry = ep; d_stop = sp; d_t1 = TickPrice(t1); d_t2 = TickPrice(t2);
   return true;
}

//+------------------------------------------------------------------+
//| strategies/regular_ma/strategy.py                                 |
//+------------------------------------------------------------------+
void SetupCoefficients()
{
   g_ncoef = 5;
   ArrayResize(g_coef_name, g_ncoef); ArrayResize(g_coef_val, g_ncoef);
   g_coef_name[0] = "approach_min"; g_coef_val[0] = InpCoefApproachMin;
   g_coef_name[1] = "approach_max"; g_coef_val[1] = InpCoefApproachMax;
   g_coef_name[2] = "stop"; g_coef_val[2] = InpCoefStop;
   g_coef_name[3] = "target1"; g_coef_val[3] = InpCoefTarget1;
   g_coef_name[4] = "target2"; g_coef_val[4] = InpCoefTarget2;
}

bool SelectLevel(const int q, const int side, const double mn, const double mx, const string regime, string &name, double &level)
{
   double sto = i_stoch[q];
   if(!IsNum(sto)) return false;
   if(regime != "range" && !(IsNum(i_e15[q]) && IsNum(i_e30[q]))) return false;
   if((side == 1) ? (sto >= 50) : (sto <= 50)) return false;
   if(regime != "range" && side * (i_e15[q] - i_e30[q]) <= 0) return false;
   bool found = false;
   double best = 0.0;
   for(int rank = 0; rank < 3; rank++)
   {
      double v = (rank == 0) ? i_e65[q] : ((rank == 1) ? i_e200[q] : i_vwap[q]);
      if(!IsNum(v)) continue;
      double dd = side * (s_c[q] - v);
      if(!(mn <= dd && dd <= mx)) continue;
      double ad = MathAbs(s_c[q] - v);
      if(!found || ad < best)
      {
         found = true; best = ad; level = v;
         name = (rank == 0) ? "ema65" : ((rank == 1) ? "ema200" : "vwap");
      }
   }
   return found;
}

void Evaluate(const int k, const int q, const long asof, const long sclose)
{
   string err = Preflight(k, asof, sclose);
   if(StringLen(err) > 0) { Rej(err, p_ready ? "rejected" : "not_ready"); return; }
   if(c_has)
   {
      if(Confirm(true, k, q, false, 0.0)) Emit(false, 0.0); else Rej("AWAIT_CONFIRMATION");
      return;
   }
   double mn = DistPrice(I_APPROACH_MIN), mx = DistPrice(I_APPROACH_MAX);
   for(int side = 1; side >= -1; side -= 2)
   {
      string name = "";
      double level = 0.0;
      if(SelectLevel(q, side, mn, mx, p_regime, name, level))
      {
         string e = Arm(side, level, level, KIND_LIMIT, asof, sclose, q, NaN(), name);
         Rej(StringLen(e) > 0 ? e : "ARMED");
         return;
      }
   }
   Rej("NO_LEVEL_INTERACTION");
}

//+------------------------------------------------------------------+
//| cli.py run(): decision loop without the simulator                |
//+------------------------------------------------------------------+
#define NUMCOLS 20
void Compute()
{
   ArrayResize(o_dir, g_n); ArrayResize(o_status, g_n); ArrayResize(o_phase, g_n); ArrayResize(o_reasons, g_n);
   ArrayResize(o_regime, g_n); ArrayResize(o_setup_time, g_n); ArrayResize(o_cexp, g_n); ArrayResize(o_cextra_s, g_n);
   ArrayResize(o_ind, g_n * 11); ArrayResize(o_num, g_n * NUMCOLS);
   ArrayInitialize(o_ind, NaN()); ArrayInitialize(o_num, NaN());
   int q_last = -1, cur_sess = -1, last_setup = -1;
   for(int k = 0; k < g_n; k++)
   {
      long asof = g_t[k] + 60;
      while(q_last + 1 < g_m && s_t[q_last + 1] <= asof) q_last++;
      int q = q_last;
      o_dir[k] = "NO_SIGNAL"; o_status[k] = ""; o_reasons[k] = ""; o_setup_time[k] = ""; o_cexp[k] = ""; o_cextra_s[k] = "";
      if(q >= 0)
      {
         o_setup_time[k] = TimeStr(s_t[q]);
         o_ind[k * 11 + 0] = i_e9[q];  o_ind[k * 11 + 1] = i_e15[q]; o_ind[k * 11 + 2] = i_e30[q];
         o_ind[k * 11 + 3] = i_e65[q]; o_ind[k * 11 + 4] = i_e200[q]; o_ind[k * 11 + 5] = i_atr[q];
         o_ind[k * 11 + 6] = i_rsi[q]; o_ind[k * 11 + 7] = i_stoch[q]; o_ind[k * 11 + 8] = i_vwap[q];
         o_ind[k * 11 + 9] = i_er[q];  o_ind[k * 11 + 10] = i_slope[q];
      }
      bool evaluated = false;
      int base = k * NUMCOLS;
      if(q >= 0 && s_sess[q] == g_sess[k])
      {
         if(cur_sess != g_sess[k]) { cur_sess = g_sess[k]; BuildProfile(g_s_start[cur_sess]); }
         bool new_setup = (q != last_setup);
         if(new_setup) { Features(q); UpdateRegime(); last_setup = q; }
         if(new_setup || st_phase == "ARMED" || st_phase == "CONFIRMING")
         {
            ResolvePolicy(g_miss1[k]);
            d_status = ""; d_reasons = ""; d_prop = false;
            Evaluate(k, q, asof, g_s_end[g_sess[k]]);
            evaluated = true;
            o_num[base + 0] = f_baseline;
            o_num[base + 1] = f_volratio;
         }
      }
      o_regime[k] = r_init ? r_label : "";
      if(evaluated)
      {
         o_status[k] = d_status; o_reasons[k] = d_reasons;
         o_num[base + 2] = p_eff;
         o_num[base + 3] = p_conf;
         o_num[base + 4] = p_hold;
         for(int x = 0; x < g_ncoef; x++) o_num[base + 5 + x] = p_has_eff ? (double)p_dist[x] : NaN();
         if(d_prop)
         {
            o_dir[k] = (d_side == 1) ? "LONG" : "SHORT";
            int sb = 5 + g_ncoef + 5 + EXTRA_NUM;
            o_num[base + sb + 0] = d_side; o_num[base + sb + 1] = d_entry; o_num[base + sb + 2] = d_stop;
            o_num[base + sb + 3] = d_t1;   o_num[base + sb + 4] = d_t2;
         }
         else o_dir[k] = "NEUTRAL";
      }
      o_phase[k] = st_phase;
      int cb = 5 + g_ncoef;
      if(c_has)
      {
         o_num[base + cb + 0] = c_side; o_num[base + cb + 1] = c_entry; o_num[base + cb + 2] = c_structure;
         o_num[base + cb + 3] = c_stop;
         o_cexp[k] = TimeStr(c_expiry);
         if(EXTRA_NUM == 1) o_num[base + cb + 5] = c_extra;
         o_cextra_s[k] = c_extra_s;
      }
      o_num[base + cb + 4] = st_count;
   }
}

string Header()
{
   string h = "time,direction,status,phase,reasons,regime,setup_time,ema9,ema15,ema30,ema65,ema200,atr,rsi,stoch,vwap,er,slope,"
              "baseline,volatility_ratio,effective_atr,confirmations,hold_timeout";
   for(int x = 0; x < g_ncoef; x++) h += ",dist_" + g_coef_name[x];
   h += ",cand_side,cand_entry,cand_structure,cand_stop,confirmation_count,cand_expiry";
   if(StringLen(EXTRA_COL) > 0) h += "," + EXTRA_COL;
   h += ",signal_side,signal_entry,signal_stop,target1,target2";
   return h;
}

string Row(const int k)
{
   int base = k * NUMCOLS;
   string r = TimeStr(g_t[k]) + "," + o_dir[k] + "," + o_status[k] + "," + o_phase[k] + "," + o_reasons[k] + "," +
              o_regime[k] + "," + o_setup_time[k];
   for(int x = 0; x < 11; x++) r += "," + Num(o_ind[k * 11 + x]);
   for(int x = 0; x < 5 + g_ncoef; x++) r += "," + Num(o_num[base + x]);
   int cb = 5 + g_ncoef;
   for(int x = 0; x < 5; x++) r += "," + Num(o_num[base + cb + x]);
   r += "," + o_cexp[k];
   if(EXTRA_NUM == 1) r += "," + Num(o_num[base + cb + 5]);
   else if(StringLen(EXTRA_COL) > 0) r += "," + o_cextra_s[k];
   int sb = cb + 5 + EXTRA_NUM;
   for(int x = 0; x < 5; x++) r += "," + Num(o_num[base + sb + x]);
   return r;
}

bool ValidInputs()
{
   if(InpSessionStartMin < 0 || InpSessionEndMin > 1440 || InpSessionStartMin >= InpSessionEndMin)
   { PrintFormat("%s: session window must satisfy 0 <= start < end <= 1440", SCANNER_ID); return false; }
   if(InpMode == MODE_FIXTURE && !(InpTickSize > 0)) { PrintFormat("%s: tick size must be > 0", SCANNER_ID); return false; }
   if(InpSpread < 0 || InpSlippageTicks < 0 || InpFeePerUnitPerSide < 0 || !(InpCashPerPriceUnit > 0))
   { PrintFormat("%s: cost model values must be >= 0 and cash per price unit > 0", SCANNER_ID); return false; }
   if(InpConfirmationBars != 1 || InpStrongConfirmBars != 2) { PrintFormat("%s: versioned confirmation counts 1 and 2 required", SCANNER_ID); return false; }
   if(InpExpiry < 1 || InpExpiry > 15 || InpMaxHold < 1 || InpMaxHold > 15) { PrintFormat("%s: expiry and max_hold must be 1..15", SCANNER_ID); return false; }
   if(!(InpLegacyDistanceUnit > 0) || !(InpMaxStopAtr > 0)) { PrintFormat("%s: legacy_distance_unit and max_stop_atr must be > 0", SCANNER_ID); return false; }
   for(int k = 0; k < g_ncoef; k++) if(!(g_coef_val[k] > 0)) { PrintFormat("%s: coefficient %s must be > 0", SCANNER_ID, g_coef_name[k]); return false; }
   if(g_coef_val[I_TARGET2] <= g_coef_val[I_TARGET1]) { PrintFormat("%s: target2 must exceed target1", SCANNER_ID); return false; }
   if(!(InpRangeEnterEr < InpDirExitEr && InpDirExitEr <= InpRangeExitEr && InpRangeExitEr < InpDirEnterEr && InpDirEnterEr <= 1 &&
        InpRangeEnterSlope < InpDirExitSlope && InpDirExitSlope < InpRangeExitSlope && InpRangeExitSlope < InpDirEnterSlope &&
        InpVolatilityLow < InpVolatilityElevated && InpVolatilityElevated < InpVolatilityExtreme && InpScaleMin <= 1 && 1 <= InpScaleMax))
   { PrintFormat("%s: overlapping or invalid adaptation thresholds", SCANNER_ID); return false; }
   if(InpScaleMin < 0.5 || InpScaleMax > 2.0) { PrintFormat("%s: scale bounds must stay within [0.5, 2]", SCANNER_ID); return false; }
   if(InpProfileSessions < 1 || InpMinBucketObs < 1 || InpMinBucketObs > InpProfileSessions || InpPersistence < 1)
   { PrintFormat("%s: invalid profile_sessions / min_bucket_observations / persistence", SCANNER_ID); return false; }
   if(!(InpRangeEnterEr > 0) || !(InpMaxSpreadRatio > 0) || !(InpMinTargetCostRatio > 0) || !(InpVolatilityLow > 0))
   { PrintFormat("%s: adaptation values must be > 0", SCANNER_ID); return false; }
   if(g_coef_val[I_APPROACH_MIN] > g_coef_val[I_APPROACH_MAX]) { PrintFormat("%s: invalid approach zone", SCANNER_ID); return false; }
   return true;
}

bool WriteRows(const string path, const int from)
{
   int h = FileOpen(path, FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) { PrintFormat("%s: cannot write %s (error %d)", SCANNER_ID, path, GetLastError()); return false; }
   FileWriteString(h, Header() + "\n");
   for(int t = from; t < g_n; t++) FileWriteString(h, Row(t) + "\n");
   FileClose(h);
   return true;
}

//+------------------------------------------------------------------+
void OnStart()
{
   SetupCoefficients();
   if(!ValidInputs()) return;
   g_tick = InpTickSize;
   if(InpMode == MODE_LIVE && !(g_tick > 0)) g_tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(!(g_tick > 0)) { PrintFormat("%s: no valid tick size", SCANNER_ID); return; }
   g_tick_digits = TickDigits(g_tick);
   g_cost = InpSpread + 2.0 * (g_tick * InpSlippageTicks) + 2.0 * InpFeePerUnitPerSide / InpCashPerPriceUnit;
   bool ok = (InpMode == MODE_FIXTURE) ? LoadFixture(InpFixtureIn) : LoadLive();
   if(!ok) return;
   BuildSessions();
   Resample();
   Indicators();
   Compute();
   if(InpMode == MODE_FIXTURE)
   {
      if(WriteRows(InpFixtureOut, 0)) PrintFormat("%s: wrote %d rows (%d setup bars) to %s", SCANNER_ID, g_n, g_m, InpFixtureOut);
      return;
   }
   string out = "native_signals/" + SCANNER_ID + "_" + _Symbol + "_M1.csv";
   Print(SCANNER_ID, " ", _Symbol, " M1: ", Header());
   Print(SCANNER_ID, " ", _Symbol, " M1: ", Row(g_n - 1));
   WriteRows(out, g_n - 1);
}
//+------------------------------------------------------------------+
