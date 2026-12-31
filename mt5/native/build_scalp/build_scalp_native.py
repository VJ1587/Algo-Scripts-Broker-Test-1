"""Assemble the five standalone Scalp_<method>_Native.mq5 files from scalp_template.mq5.txt + per-method blocks.

The Scalp_*_Native.mq5 files in ../Scripts are generated: edit here, then run
    python build_scalp_native.py ../Scripts   and recompile with mt5-compile.ps1 -Group algo_scalping.
"""
import sys
from pathlib import Path

HERE = Path(__file__).parent
OUT = Path(sys.argv[1])
TPL = (HERE / "scalp_template.mq5.txt").read_text(encoding="utf-8")

PREFLIGHT = '''   string err = Preflight(k, asof, sclose);
   if(StringLen(err) > 0) { Rej(err, p_ready ? "rejected" : "not_ready"); return; }'''


def coef_block(coefs, extra_col, extra_num):
    inputs, setup, defines = [], [], []
    for idx, (name, default, inp) in enumerate(coefs):
        inputs.append(f'input double          {inp:<23} = {default};{" " * max(1, 32 - len(str(default)))}// coefficients.{name}')
        defines.append(f'#define I_{name.upper()} {idx}')
        setup.append(f'   g_coef_name[{idx}] = "{name}"; g_coef_val[{idx}] = {inp};')
    setup_fn = (f"void SetupCoefficients()\n{{\n   g_ncoef = {len(coefs)};\n   ArrayResize(g_coef_name, g_ncoef); ArrayResize(g_coef_val, g_ncoef);\n"
                + "\n".join(setup) + "\n}")
    globals_ = "\n".join(defines) + f'\n#define EXTRA_NUM {extra_num}\nconst string EXTRA_COL = "{extra_col}";'
    return "\n".join(inputs), globals_, setup_fn


METHODS = {}

METHODS["trend"] = dict(
    summary="EMA 9/15/30 cross into an ordered stack on the closed 5m bar, stack width <= separation, nonmarketable\n"
            "//   pullback LIMIT at EMA9 with structure EMA30; armed and emitted at once unless the regime is 'transition' (2\n"
            "//   one-minute directional confirmations). Range regime pauses the method (RANGE_TREND_PAUSE).",
    coefs=[("separation", "0.5", "InpCoefSeparation"), ("stop", "0.5", "InpCoefStop"), ("target1", "1.0", "InpCoefTarget1"), ("target2", "2.0", "InpCoefTarget2")],
    extra=("", 0), method_inputs="", method_valid="", notrepro="",
    code='''void Evaluate(const int k, const int q, const long asof, const long sclose)
{
@@PREFLIGHT@@
   if(c_has)
   {
      if(Confirm(true, k, q, false, 0.0)) Emit(false, 0.0); else Rej("AWAIT_CONFIRMATION");
      return;
   }
   if(q + 1 < 2) { Rej("INSUFFICIENT_HISTORY"); return; }
   double e9 = i_e9[q], e15 = i_e15[q], e30 = i_e30[q], p9 = i_e9[q - 1], p15 = i_e15[q - 1];
   bool fin = IsNum(e9) && IsNum(e15) && IsNum(e30) && IsNum(p9) && IsNum(p15);
   int side = 0;
   if(fin && e9 > e15 && e15 > e30 && p9 <= p15) side = 1;
   else if(fin && e9 < e15 && e15 < e30 && p9 >= p15) side = -1;
   if(side == 0) { Rej("NO_CROSS_STACK"); return; }
   double mx = MathMax(e9, MathMax(e15, e30)), mn = MathMin(e9, MathMin(e15, e30));
   if(mx - mn > DistPrice(I_SEPARATION)) { Rej("EMA_SEPARATION"); return; }
   string e = Arm(side, e9, e30, KIND_LIMIT, asof, sclose, q, NaN(), "");
   if(StringLen(e) > 0) { Rej(e); return; }
   if(p_conf > 1) { Rej("ARMED"); return; }
   Emit(false, 0.0);
}''')

METHODS["regular_ma"] = dict(
    summary="closed 5m bar inside the approach zone [approach_min, approach_max] beyond the nearest of EMA65, EMA200,\n"
            "//   VWAP (ties by that order), stochastic on the pullback side of 50, EMA15/30 aligned unless the regime is\n"
            "//   'range'; LIMIT at the level (structure = level), emitted after 1 (transition: 2) one-minute directional bars.",
    coefs=[("approach_min", "1.0", "InpCoefApproachMin"), ("approach_max", "1.5", "InpCoefApproachMax"), ("stop", "0.5", "InpCoefStop"),
           ("target1", "0.5", "InpCoefTarget1"), ("target2", "1.5", "InpCoefTarget2")],
    extra=("cand_level_name", 0), method_inputs="",
    method_valid='''   if(g_coef_val[I_APPROACH_MIN] > g_coef_val[I_APPROACH_MAX]) { PrintFormat("%s: invalid approach zone", SCANNER_ID); return false; }''',
    notrepro="; version '1.0' only (the 15/30-minute setup variants need a named non-1.0 config)",
    code='''bool SelectLevel(const int q, const int side, const double mn, const double mx, const string regime, string &name, double &level)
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
@@PREFLIGHT@@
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
}''')

METHODS["far_ma"] = dict(
    summary="closed 5m bar at least 'extension' beyond the nearest of EMA 9/15/30/65/200 with RSI <= 20 and\n"
            "//   stochastic < 20 (long) or RSI >= 80 and stochastic > 80 (short); armed with structure = bar low (high); a\n"
            "//   one-minute bar touching that mean cancels (MEAN_TOUCHED); after 1 (transition: 2) directional one-minute\n"
            "//   bars a STOP entry one tick beyond that bar, rejected when the mean is closer than target1 + costs.",
    coefs=[("extension", "1.5", "InpCoefExtension"), ("stop", "0.5", "InpCoefStop"), ("target1", "0.5", "InpCoefTarget1"), ("target2", "1.5", "InpCoefTarget2")],
    extra=("cand_mean", 1), method_inputs="", method_valid="", notrepro="",
    code='''void Evaluate(const int k, const int q, const long asof, const long sclose)
{
@@PREFLIGHT@@
   if(c_has)
   {
      bool touched = (c_side == 1) ? (g_h[k] >= c_extra) : (g_l[k] <= c_extra);
      if(touched) { st_phase = "INVALIDATED"; ClearCand(); Rej("MEAN_TOUCHED"); return; }
      if(Confirm(true, k, q, false, 0.0))
      {
         double trig = (c_side == 1) ? g_h[k] + g_tick : g_l[k] - g_tick;
         Emit(true, trig);
      }
      else Rej("AWAIT_CONFIRMATION");
      return;
   }
   double means[5];
   means[0] = i_e9[q]; means[1] = i_e15[q]; means[2] = i_e30[q]; means[3] = i_e65[q]; means[4] = i_e200[q];
   bool fin = true;
   for(int x = 0; x < 5; x++) if(!IsNum(means[x])) fin = false;
   int side = 0;
   double mean = 0.0;
   if(fin)
   {
      double cl = s_c[q];
      mean = means[0];
      for(int x = 1; x < 5; x++) if(MathAbs(means[x] - cl) < MathAbs(mean - cl)) mean = means[x];
      double thr = DistPrice(I_EXTENSION);
      double rsi = i_rsi[q], sto = i_stoch[q];
      if(mean - cl >= thr && IsNum(rsi) && rsi <= 20 && IsNum(sto) && sto < 20) side = 1;
      else if(cl - mean >= thr && IsNum(rsi) && rsi >= 80 && IsNum(sto) && sto > 80) side = -1;
   }
   if(side == 0) { Rej("NO_EXTENSION_EXTREMES"); return; }
   string e = Arm(side, s_c[q], (side == 1) ? s_l[q] : s_h[q], KIND_STOP, asof, sclose, q, mean, "");
   Rej(StringLen(e) > 0 ? e : "ARMED");
}''')

METHODS["base"] = dict(
    summary="six completed prior 5m bars in one session spanning exactly 30 minutes with range <= width, then a\n"
            "//   closed 5m bar closing more than 'breakout' beyond the base in its own direction; MARKET at the setup close,\n"
            "//   structure = opposite base edge; emitted at once, or (transition) after the next directional 5m close beyond\n"
            "//   the base boundary.",
    coefs=[("width", "0.5", "InpCoefWidth"), ("breakout", "0.000001", "InpCoefBreakout"), ("stop", "0.5", "InpCoefStop"),
           ("target1", "0.5", "InpCoefTarget1"), ("target2", "1.5", "InpCoefTarget2")],
    extra=("cand_boundary", 1),
    method_inputs='input int             InpBaseMinutes          = 30;                              // base_minutes (validator: 30)',
    method_valid='''   if(InpBaseMinutes != 30) { PrintFormat("%s: base minimum is 30 minutes in this version", SCANNER_ID); return false; }''',
    notrepro="",
    code='''int BaseSetup(const int q, const double width, const double tick, double &boundary, double &structure)
{
   if(q + 1 < 7) return 0;
   int h0 = q - 6;
   for(int x = h0; x <= q; x++) if(s_sess[x] != s_sess[q]) return 0;
   if(s_t[q - 1] - (s_t[h0] - 300) != 1800) return 0;
   for(int x = h0 + 1; x < q; x++) if(s_t[x] - s_t[x - 1] != 300) return 0;
   double hi = s_h[h0], lo = s_l[h0];
   for(int x = h0 + 1; x < q; x++) { if(s_h[x] > hi) hi = s_h[x]; if(s_l[x] < lo) lo = s_l[x]; }
   if(hi - lo > width) return 0;
   if(s_c[q] > hi + tick && s_c[q] > s_o[q]) { boundary = hi; structure = lo; return 1; }
   if(s_c[q] < lo - tick && s_c[q] < s_o[q]) { boundary = lo; structure = hi; return -1; }
   return 0;
}

void Evaluate(const int k, const int q, const long asof, const long sclose)
{
@@PREFLIGHT@@
   if(c_has)
   {
      if(Confirm(false, k, q, true, c_extra)) Emit(true, s_c[q]); else Rej("AWAIT_BREAKOUT_CONFIRMATION");
      return;
   }
   double boundary = 0.0, structure = 0.0;
   int side = BaseSetup(q, DistPrice(I_WIDTH), DistPrice(I_BREAKOUT), boundary, structure);
   if(side == 0) { Rej("NO_NARROW_BASE_ESCAPE"); return; }
   string e = Arm(side, s_c[q], structure, KIND_MARKET, asof, sclose, q, boundary, "");
   if(StringLen(e) > 0) { Rej(e); return; }
   if(p_conf == 1) { Emit(false, 0.0); return; }
   st_count = 1;
   Rej("ARMED");
}''')

METHODS["double"] = dict(
    cfgver="1.1",
    vernote="// v1.1 (2026-11-08, structure msema-1, Work/dev/decisions/0004): the tops / bottoms are msema-1 swings\n"
            "//   (scalping/market_structure.py, a copy of Algo-Scripts-Broker-Test-1/market_structure.py; ported from\n"
            "//   mt5/templates/daily.mql Swings/CommitSwing/ConfDist) of InpSwingLevel (internal by default) instead of\n"
            "//   strict 3-bar pivots, computed on the setup bars of the current session (as Python's session slice),\n"
            "//   with ATR at the swing = setup ATR14 (i_atr). v1.0 is in Algo-Scripts-Broker-Test-1-v1-pre-msema-structure.\n"
            "//   Not run in the Strategy Tester.\n",
    summary="the latest closed 5m bar commits an msema-1 swing low (high) of InpSwingLevel in the current session,\n"
            "//   and an earlier swing low (high) of that session's sequence 30..120 minutes before it, no missing bars\n"
            "//   through the latest bar, lies within 'tolerance' with an intervening neckline at least 'excursion' away;\n"
            "//   MARKET at the setup close, structure = the more extreme swing; emitted when a closed 5m bar closes\n"
            "//   beyond the neckline in its own direction (immediately on the setup bar when the regime needs 1 bar).",
    coefs=[("tolerance", "0.5", "InpCoefTolerance"), ("excursion", "1.0", "InpCoefExcursion"), ("stop", "0.5", "InpCoefStop"),
           ("target1", "0.5", "InpCoefTarget1"), ("target2", "1.5", "InpCoefTarget2")],
    extra=("cand_neckline", 1),
    method_inputs='input int             InpSeparationMin        = 30;                              // separation_min minutes (>= 30)\n'
                  'input int             InpSeparationMax        = 120;                             // separation_max minutes (<= 120)\n'
                  '// Structure msema-1 (config.yaml swing_level + structure; ATR = setup ATR14, fixed by the Python validator)\n'
                  'enum ENUM_SCALP_SWING  { SWING_INTERNAL = 0, SWING_MAIN = 1 };\n'
                  'enum ENUM_SCALP_STRUCT { STRUCT_ATR_ONLY = 0, STRUCT_FIXED_ONLY = 1, STRUCT_MAX_ATR_FIXED = 2 };\n'
                  'input ENUM_SCALP_SWING InpSwingLevel       = SWING_INTERNAL;                  // swing_level (internal | main)\n'
                  'input int             InpIntLeft              = 2;                               // structure.internal.left_bars\n'
                  'input int             InpIntRight             = 2;                               // structure.internal.right_bars\n'
                  'input bool            InpIntUseATR            = true;                            // structure.internal.use_atr\n'
                  'input double          InpIntATRMult           = 1.0;                             // structure.internal.atr_mult\n'
                  'input int             InpIntFixedTicks        = 5;                               // structure.internal.fixed_ticks\n'
                  'input ENUM_SCALP_STRUCT InpIntMode            = STRUCT_MAX_ATR_FIXED;            // structure.internal.mode\n'
                  'input int             InpMainLeft             = 4;                               // structure.main.left_bars\n'
                  'input int             InpMainRight            = 4;                               // structure.main.right_bars\n'
                  'input bool            InpMainUseATR           = true;                            // structure.main.use_atr\n'
                  'input double          InpMainATRMult          = 1.5;                             // structure.main.atr_mult\n'
                  'input int             InpMainFixedTicks       = 10;                              // structure.main.fixed_ticks\n'
                  'input ENUM_SCALP_STRUCT InpMainMode           = STRUCT_MAX_ATR_FIXED;            // structure.main.mode',
    method_valid='''   if(InpSeparationMin < 30 || InpSeparationMax > 120 || InpSeparationMin > InpSeparationMax) { PrintFormat("%s: pivot timing bounds", SCANNER_ID); return false; }
   if(InpIntLeft < 1 || InpIntRight < 1 || InpMainLeft < 1 || InpMainRight < 1) { PrintFormat("%s: structure left/right bars must be >= 1", SCANNER_ID); return false; }''',
    notrepro="",
    code='''//--- structure msema-1 (market_structure.find_swings rules 1-4; port of mt5/templates/daily.mql Swings)
//    The session's alternating sequence at bar q: kind 1 high / -1 low, sw_k = setup index of the swing bar,
//    sw_conf = setup index of the bar that committed it.
int      sw_k[], sw_kind[], sw_conf[];
double   sw_p[];
int      sw_n = 0;

double SwingConfDist(const bool m, const double atr)
{
   double fixed = (m ? InpMainFixedTicks : InpIntFixedTicks) * g_tick;
   double ad = IsNum(atr) ? atr * (m ? InpMainATRMult : InpIntATRMult) : fixed;
   bool use = m ? InpMainUseATR : InpIntUseATR;
   ENUM_SCALP_STRUCT mode = m ? InpMainMode : InpIntMode;
   double r = (mode == STRUCT_ATR_ONLY) ? (use ? ad : fixed) : ((mode == STRUCT_FIXED_ONLY) ? fixed : (use ? MathMax(ad, fixed) : fixed));
   return MathMax(r, g_tick);
}

bool SwingCommit(const int k, const int kind, const double price, const int j, int &last_kind, double &last_price, int &last_k)
{
   // A same-side swing replaces the last one only when more extreme; otherwise it is dropped (add_alternating)
   if(last_kind == kind && kind * (price - last_price) <= 0) return false;
   if(sw_n > 0 && sw_kind[sw_n - 1] == kind) sw_n--;
   ArrayResize(sw_k, sw_n + 1, 256); ArrayResize(sw_kind, sw_n + 1, 256); ArrayResize(sw_p, sw_n + 1, 256); ArrayResize(sw_conf, sw_n + 1, 256);
   sw_k[sw_n] = k; sw_kind[sw_n] = kind; sw_p[sw_n] = price; sw_conf[sw_n] = j; sw_n++;
   last_kind = kind; last_price = price; last_k = k;
   return true;
}

void SessionSwings(const int q, const bool m)
{
   int s0 = q;
   while(s0 > 0 && s_sess[s0 - 1] == s_sess[q]) s0--;
   sw_n = 0;
   int L = m ? InpMainLeft : InpIntLeft, R = m ? InpMainRight : InpIntRight;
   bool hA = false, lA = false;
   double hP = 0, hD = 0, lP = 0, lD = 0;
   int hK = -1, lK = -1, last_kind = 0, last_k = -1;
   double last_price = 0;
   for(int j = s0; j <= q; j++)
   {
      // 1. candidate at k = j - R: strictly above the L bars before, at or above the R bars after
      if(j - s0 >= L + R)
      {
         int k = j - R;
         if(k > last_k)
         {
            bool ih = true, il = true;
            for(int x = 1; x <= L; x++) { if(!(s_h[k] > s_h[k - x])) ih = false; if(!(s_l[k] < s_l[k - x])) il = false; }
            for(int x = 1; x <= R; x++) { if(!(s_h[k] >= s_h[k + x])) ih = false; if(!(s_l[k] <= s_l[k + x])) il = false; }
            if(ih && (!hA || s_h[k] >= hP)) { hA = true; hP = s_h[k]; hK = k; hD = SwingConfDist(m, i_atr[k]); }
            if(il && (!lA || s_l[k] <= lP)) { lA = true; lP = s_l[k]; lK = k; lD = SwingConfDist(m, i_atr[k]); }
         }
      }
      // 2. high candidate: cancelled by a higher high, confirmed by a low hD below it
      if(hA)
      {
         if(s_h[j] > hP) hA = false;
         else if(s_l[j] <= hP - hD)
         {
            if(SwingCommit(hK, 1, hP, j, last_kind, last_price, last_k) && lA && lK <= hK) lA = false;
            hA = false;
         }
      }
      // 3. low candidate, after the high
      if(lA)
      {
         if(s_l[j] < lP) lA = false;
         else if(s_h[j] >= lP + lD)
         {
            if(SwingCommit(lK, -1, lP, j, last_kind, last_price, last_k) && hA && hK <= lK) hA = false;
            lA = false;
         }
      }
   }
}

bool PivotPair(const int q, const int side, const double tol, const double exc, double &neck, double &structure)
{
   SessionSwings(q, InpSwingLevel == SWING_MAIN);
   int kind = (side == 1) ? -1 : 1;
   int last = -1;
   for(int x = sw_n - 1; x >= 0; x--) if(sw_kind[x] == kind) { last = x; break; }
   if(last < 0 || sw_conf[last] != q) return false;
   int j = sw_k[last];
   double second = sw_p[last];
   for(int y = last - 1; y >= 0; y--)
   {
      if(sw_kind[y] != kind) continue;
      int k = sw_k[y];
      double elapsed = (double)(s_t[j] - s_t[k]) / 60.0;
      if(elapsed < InpSeparationMin) continue;
      if(elapsed > InpSeparationMax) break;
      bool bad = false;
      for(int x = k; x <= q; x++) if(s_miss[x]) { bad = true; break; }
      if(!bad) for(int x = k + 1; x <= q; x++) if(s_t[x] - s_t[x - 1] != 300) { bad = true; break; }
      if(bad) continue;
      double first = sw_p[y];
      double nk = (side == 1) ? s_h[k + 1] : s_l[k + 1];
      for(int x = k + 2; x < j; x++) nk = (side == 1) ? MathMax(nk, s_h[x]) : MathMin(nk, s_l[x]);
      if(MathAbs(first - second) <= tol && side * (nk - first) >= exc)
      {
         neck = nk;
         structure = (side == 1) ? MathMin(first, second) : MathMax(first, second);
         return true;
      }
   }
   return false;
}

void Evaluate(const int k, const int q, const long asof, const long sclose)
{
@@PREFLIGHT@@
   if(c_has)
   {
      if(Confirm(false, k, q, true, c_extra)) Emit(true, s_c[q]); else Rej("AWAIT_NECKLINE");
      return;
   }
   for(int side = 1; side >= -1; side -= 2)
   {
      double neck = 0.0, structure = 0.0;
      if(!PivotPair(q, side, DistPrice(I_TOLERANCE), DistPrice(I_EXCURSION), neck, structure)) continue;
      string e = Arm(side, s_c[q], structure, KIND_MARKET, asof, sclose, q, neck, "");
      if(StringLen(e) > 0) { Rej(e); return; }
      if(side * (s_c[q] - neck) > 0 && side * (s_c[q] - s_o[q]) > 0)
      {
         st_count = 1;
         if(p_conf == 1) { Emit(false, 0.0); return; }
      }
      Rej("ARMED_AWAIT_NECKLINE");
      return;
   }
   Rej("NO_CONFIRMED_PIVOT_PAIR");
}''')

for method, spec in METHODS.items():
    inputs, globals_, setup_fn = coef_block(spec["coefs"], *spec["extra"])
    ncoef = len(spec["coefs"])
    numcols = 5 + ncoef + 5 + spec["extra"][1] + 5
    s = TPL
    s = s.replace("@@COEF_INPUTS@@", inputs)
    s = s.replace("@@METHOD_INPUTS@@\n", (spec["method_inputs"] + "\n") if spec["method_inputs"] else "")
    s = s.replace("@@METHOD_GLOBALS@@", globals_)
    s = s.replace("@@METHOD_CODE@@", setup_fn + "\n\n" + spec["code"].replace("@@PREFLIGHT@@", PREFLIGHT))
    s = s.replace("@@METHOD_VALID@@\n", (spec["method_valid"] + "\n") if spec["method_valid"] else "")
    s = s.replace("@@CFGVER@@", spec.get("cfgver", "1.0"))
    s = s.replace("@@VERNOTE@@", spec.get("vernote", ""))
    s = s.replace("@@NUMCOLS@@", str(numcols))
    s = s.replace("@@SUMMARY@@", spec["summary"])
    s = s.replace("@@NOTREPRO@@", spec["notrepro"])
    s = s.replace("@@METHOD@@", method)
    assert "@@" not in s, (method, s[s.index("@@") - 40:s.index("@@") + 40])
    (OUT / f"Scalp_{method}_Native.mq5").write_bytes(s.replace(chr(13), "").encode("ascii"))
    print(method, "ok")
