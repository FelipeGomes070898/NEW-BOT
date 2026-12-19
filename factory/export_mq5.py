"""Exporta robos da fabrica para EAs MQL5 (M5, XAUUSD). Uso: python export_mq5.py <spec.json> [<spec.json> ...]  ou  python export_mq5.py --hall (le /api/state).
Gera MQL5\\Include\\FactoryCore.mqh (motor de sinais) e MQL5\\Experts\\Fab_<id>.mq5 (parametros do robo). Entrada na abertura da barra seguinte ao sinal, TP/SL em ATR14, saida por tempo 48 barras."""
import os, sys, json, urllib.request
MT5 = os.environ.get("FAB_MT5") or (os.path.expandvars(r"%APPDATA%\MetaQuotes\Terminal\E3E3B02889D32F38295D39BF94B6AD4A\MQL5") if os.name == "nt" else os.path.join(os.path.dirname(os.path.abspath(__file__)), "mt5_out", "MQL5"))
for _d in ("Experts", "Include"): os.makedirs(os.path.join(MT5, _d), exist_ok=True)
FAM_ID = ["rsi_rev", "rsi_mom", "stoch_rev", "cci_rev", "cci_mom", "macd_hist", "macd_zero", "ema_cross", "price_ema", "pullback_ema", "donch_break", "donch_false", "bb_rev", "bb_break",
          "roc_cont", "roc_fade", "engolfo", "pin_bar", "inside_break", "tres_cont", "tres_fade", "big_cont", "big_fade", "di_cross", "keltner_break", "keltner_rev", "dia_abertura", "asia_break", "asia_false", "fib_bounce", "sr_bounce", "sr_break", "chan_rev", "chan_break", "chan_trend", "hora_exata", "hora_orb", "sess_orb", "news_cont", "news_fade", "gridrsi"]
FILT_ID = ["sem filtro", "tendencia EMA288", "contra EMA288", "tendencia EMA2400", "contra EMA2400", "EMA50 inclinada", "ADX>20", "ADX<20", "vol alta", "vol baixa", "hora 7-12", "hora 13-17", "hora 7-17", "hora 0-6", "hora 13-20", "custo<0.12ATR"] + [f"janela {a}-{a + 2}" for a in range(0, 24, 2)] + ["abertura Tóquio 2h", "abertura Londres 1h", "abertura Londres 2h", "pré-NY", "abertura NY dados 1h", "abertura NYSE 2h", "pós-notícia", "evitar notícias", "dia NFP", "sem NFP", "segunda", "sexta", "ter-qui"]
import fam_extra
FAM_ID += list(fam_extra.NOVAS)
PNAMES = ["n", "lvl", "f", "s", "g", "a", "b", "k", "thr", "adx"]

CORE = r'''//+------------------------------------------------------------------+
//| FactoryCore.mqh - motor de sinais da Fabrica de Robos (XAUUSD M5)|
//| Indicadores calculados sobre barras fechadas (shift>=1).         |
//+------------------------------------------------------------------+
#property strict
#define NB 2600
MqlRates R[];            // R[0]=mais antiga ... R[NB-1]=barra fechada mais recente (shift 1)
double   gClose[], gOpen[], gHigh[], gLow[], gAtr[];
int      hAtr = INVALID_HANDLE;

double gAtr_core() { return gAtr[NB - 1]; }
bool LoadBars()
{
   ArraySetAsSeries(R, false);
   if(CopyRates(_Symbol, PERIOD_M5, 1, NB, R) < NB) return false;
   ArrayResize(gClose, NB); ArrayResize(gOpen, NB); ArrayResize(gHigh, NB); ArrayResize(gLow, NB);
   for(int i = 0; i < NB; i++) { gClose[i] = R[i].close; gOpen[i] = R[i].open; gHigh[i] = R[i].high; gLow[i] = R[i].low; }
   if(hAtr == INVALID_HANDLE) hAtr = iATR(_Symbol, PERIOD_M5, 14);
   double a[]; ArraySetAsSeries(a, false);
   if(CopyBuffer(hAtr, 0, 1, NB, a) < NB) return false;
   ArrayResize(gAtr, NB); ArrayCopy(gAtr, a);
   return true;
}
// ---- series de indicadores (arrays de NB posicoes, mesma indexacao de R) ----
void EmaArr(const double &x[], int n, double &out[])
{ ArrayResize(out, NB); double k = 2.0 / (n + 1.0); out[0] = x[0]; for(int i = 1; i < NB; i++) out[i] = x[i] * k + out[i - 1] * (1 - k); }
void WilderArr(const double &x[], int n, double &out[])
{ ArrayResize(out, NB); double k = 1.0 / n; out[0] = x[0]; for(int i = 1; i < NB; i++) out[i] = x[i] * k + out[i - 1] * (1 - k); }
void RsiArr(int n, double &out[])
{ double u[], d[], ua[], da[]; ArrayResize(u, NB); ArrayResize(d, NB); u[0] = 0; d[0] = 0;
  for(int i = 1; i < NB; i++) { double df = gClose[i] - gClose[i - 1]; u[i] = df > 0 ? df : 0; d[i] = df < 0 ? -df : 0; }
  WilderArr(u, n, ua); WilderArr(d, n, da); ArrayResize(out, NB); for(int i = 0; i < NB; i++) out[i] = da[i] == 0 ? 100 : 100 - 100 / (1 + ua[i] / da[i]); }
void StochArr(int n, double &out[])
{ double raw[]; ArrayResize(raw, NB); ArrayResize(out, NB); ArrayInitialize(out, EMPTY_VALUE);
  for(int i = 0; i < NB; i++) { if(i < n - 1) { raw[i] = EMPTY_VALUE; continue; } double hh = -1e18, ll = 1e18;
    for(int j = i - n + 1; j <= i; j++) { hh = MathMax(hh, gHigh[j]); ll = MathMin(ll, gLow[j]); } raw[i] = hh == ll ? 50 : (gClose[i] - ll) / (hh - ll) * 100; }
  for(int i = n + 1; i < NB; i++) out[i] = (raw[i] + raw[i - 1] + raw[i - 2]) / 3.0; }
void CciArr(int n, double &out[])
{ double tp[]; ArrayResize(tp, NB); ArrayResize(out, NB); ArrayInitialize(out, EMPTY_VALUE);
  for(int i = 0; i < NB; i++) tp[i] = (gHigh[i] + gLow[i] + gClose[i]) / 3.0;
  for(int i = n - 1; i < NB; i++) { double s = 0; for(int j = i - n + 1; j <= i; j++) s += tp[j]; double m = s / n, md = 0; for(int j = i - n + 1; j <= i; j++) md += MathAbs(tp[j] - m); md /= n; out[i] = md == 0 ? 0 : (tp[i] - m) / (0.015 * md); } }
void SmaStd(int n, double &mean[], double &sd[])
{ ArrayResize(mean, NB); ArrayResize(sd, NB); ArrayInitialize(mean, EMPTY_VALUE); ArrayInitialize(sd, EMPTY_VALUE);
  for(int i = n - 1; i < NB; i++) { double s = 0; for(int j = i - n + 1; j <= i; j++) s += gClose[j]; double m = s / n, v = 0; for(int j = i - n + 1; j <= i; j++) v += (gClose[j] - m) * (gClose[j] - m); mean[i] = m; sd[i] = MathSqrt(v / (n - 1)); } }
void DonchArr(int n, double &hh[], double &ll[])
{ ArrayResize(hh, NB); ArrayResize(ll, NB); ArrayInitialize(hh, EMPTY_VALUE); ArrayInitialize(ll, EMPTY_VALUE);
  for(int i = n; i < NB; i++) { double h = -1e18, l = 1e18; for(int j = i - n; j < i; j++) { h = MathMax(h, gHigh[j]); l = MathMin(l, gLow[j]); } hh[i] = h; ll[i] = l; } }
void DiArr(double &pdi[], double &ndi[], double &adx[])
{ double pdm[], ndm[], dx[], pa[], na[]; ArrayResize(pdm, NB); ArrayResize(ndm, NB); ArrayResize(dx, NB); pdm[0] = 0; ndm[0] = 0;
  for(int i = 1; i < NB; i++) { double up = gHigh[i] - gHigh[i - 1], dn = gLow[i - 1] - gLow[i]; pdm[i] = (up > dn && up > 0) ? up : 0; ndm[i] = (dn > up && dn > 0) ? dn : 0; }
  WilderArr(pdm, 14, pa); WilderArr(ndm, 14, na); ArrayResize(pdi, NB); ArrayResize(ndi, NB);
  for(int i = 0; i < NB; i++) { pdi[i] = gAtr[i] > 0 ? 100 * pa[i] / gAtr[i] : 0; ndi[i] = gAtr[i] > 0 ? 100 * na[i] / gAtr[i] : 0; double s = pdi[i] + ndi[i]; dx[i] = s == 0 ? 0 : 100 * MathAbs(pdi[i] - ndi[i]) / s; }
  WilderArr(dx, 14, adx); }
bool CUp(const double &x[], int i, double lv) { return x[i] != EMPTY_VALUE && x[i - 1] != EMPTY_VALUE && x[i] > lv && x[i - 1] <= lv; }
bool CDn(const double &x[], int i, double lv) { return x[i] != EMPTY_VALUE && x[i - 1] != EMPTY_VALUE && x[i] < lv && x[i - 1] >= lv; }

double LevelAt(int idx, int k, bool isHigh)
{ for(int j = idx - k; j >= k && j > idx - 600; j--) { bool piv = true; double v = isHigh ? gHigh[j] : gLow[j];
    for(int q = j - k; q <= j + k; q++) { if(isHigh ? gHigh[q] > v : gLow[q] < v) { piv = false; break; } }
    if(piv) return v; }
  return EMPTY_VALUE; }
void ChanAt(int n, int idx, double &fit, double &sd, double &slope)
{ double sy = 0, sxy = 0; for(int i = 0; i < n; i++) { double y = gClose[idx - n + 1 + i]; sy += y; sxy += i * y; }
  double my = sy / n, mx = (n - 1) / 2.0, vx = ((double)n * n - 1) / 12.0; slope = (sxy / n - mx * my) / vx; fit = my + slope * (n - 1) / 2.0;
  double r = 0; for(int i = 0; i < n; i++) { double e = gClose[idx - n + 1 + i] - (my + slope * (i - mx)); r += e * e; } sd = MathSqrt(r / n); }

#ifdef FACTORY_EXTRA
int SignalExtra(int fam, double n, double lvl, double f, double s, double g, double a, double b, double k, double thr, double adxmin);
#endif
// ---- sinal: +1 compra, -1 venda, 0 nada (barra fechada mais recente = NB-1) ----
int Signal(int fam, double n, double lvl, double f, double s, double g, double a, double b, double k, double thr, double adxmin)
{
   int i = NB - 1; double arr[], arr2[], arr3[];
   double o = gOpen[i], h = gHigh[i], l = gLow[i], c = gClose[i], atr = gAtr[i], rng = h - l, body = MathAbs(c - o);
   switch(fam)
   {
      case 0: case 1: { RsiArr((int)n, arr); double L = lvl; if(CUp(arr, i, L)) return 1; if(CDn(arr, i, 100 - L)) return -1; return 0; }
      case 2: { StochArr((int)n, arr); if(CUp(arr, i, lvl)) return 1; if(CDn(arr, i, 100 - lvl)) return -1; return 0; }
      case 3: { CciArr((int)n, arr); if(CUp(arr, i, -lvl)) return 1; if(CDn(arr, i, lvl)) return -1; return 0; }
      case 4: { CciArr((int)n, arr); if(CUp(arr, i, lvl)) return 1; if(CDn(arr, i, -lvl)) return -1; return 0; }
      case 5: case 6: { double ef[], es[], m[], sg[], hs[]; EmaArr(gClose, (int)f, ef); EmaArr(gClose, (int)s, es); ArrayResize(m, NB); for(int j = 0; j < NB; j++) m[j] = ef[j] - es[j];
         EmaArr(m, (int)g, sg); ArrayResize(hs, NB); for(int j = 0; j < NB; j++) hs[j] = m[j] - sg[j];
         if(fam == 5) { if(CUp(hs, i, 0)) return 1; if(CDn(hs, i, 0)) return -1; } else { if(CUp(m, i, 0)) return 1; if(CDn(m, i, 0)) return -1; } return 0; }
      case 7: { double ea[], eb[], d[]; EmaArr(gClose, (int)a, ea); EmaArr(gClose, (int)b, eb); ArrayResize(d, NB); for(int j = 0; j < NB; j++) d[j] = ea[j] - eb[j]; if(CUp(d, i, 0)) return 1; if(CDn(d, i, 0)) return -1; return 0; }
      case 8: { EmaArr(gClose, (int)n, arr); double d0 = c - arr[i], d1 = gClose[i - 1] - arr[i - 1]; if(d0 > 0 && d1 <= 0) return 1; if(d0 < 0 && d1 >= 0) return -1; return 0; }
      case 9: { EmaArr(gClose, (int)n, arr); double d0 = c - arr[i], d1 = gClose[i - 1] - arr[i - 1]; bool up = arr[i] > arr[i - 6]; if(d0 > 0 && d1 <= 0 && up) return 1; if(d0 < 0 && d1 >= 0 && !up) return -1; return 0; }
      case 10: { DonchArr((int)n, arr, arr2); if(arr[i] == EMPTY_VALUE || arr[i - 1] == EMPTY_VALUE) return 0;
         if(c > arr[i] && gClose[i - 1] <= arr[i - 1]) return 1; if(c < arr2[i] && gClose[i - 1] >= arr2[i - 1]) return -1; return 0; }
      case 11: { DonchArr((int)n, arr, arr2); if(arr[i] == EMPTY_VALUE) return 0; if(l < arr2[i] && c > arr2[i]) return 1; if(h > arr[i] && c < arr[i]) return -1; return 0; }
      case 12: case 13: { SmaStd((int)n, arr, arr2); if(arr[i] == EMPTY_VALUE || arr[i - 1] == EMPTY_VALUE) return 0; double up0 = arr[i] + k * arr2[i], lo0 = arr[i] - k * arr2[i], up1 = arr[i - 1] + k * arr2[i - 1], lo1 = arr[i - 1] - k * arr2[i - 1];
         double c1 = gClose[i - 1];
         if(fam == 12) { if(c - lo0 > 0 && c1 - lo1 <= 0) return 1; if(c - up0 < 0 && c1 - up1 >= 0) return -1; } else { if(c - up0 > 0 && c1 - up1 <= 0) return 1; if(c - lo0 < 0 && c1 - lo1 >= 0) return -1; } return 0; }
      case 14: case 15: { double roc0 = (c - gClose[i - (int)n]) / atr, roc1 = (gClose[i - 1] - gClose[i - 1 - (int)n]) / gAtr[i - 1]; int u = 0;
         if(roc0 > thr && roc1 <= thr) u = 1; else if(roc0 < -thr && roc1 >= -thr) u = -1; return fam == 14 ? u : -u; }
      case 16: { if(c > o && gClose[i - 1] < gOpen[i - 1] && c >= gOpen[i - 1] && o <= gClose[i - 1]) return 1; if(c < o && gClose[i - 1] > gOpen[i - 1] && c <= gOpen[i - 1] && o >= gClose[i - 1]) return -1; return 0; }
      case 17: { double lw = MathMin(o, c) - l, uw = h - MathMax(o, c); if(rng > 0 && lw > 2 * body && lw > 0.5 * rng) return 1; if(rng > 0 && uw > 2 * body && uw > 0.5 * rng) return -1; return 0; }
      case 18: { bool ins = gHigh[i - 1] < gHigh[i - 2] && gLow[i - 1] > gLow[i - 2]; if(ins && c > gHigh[i - 1]) return 1; if(ins && c < gLow[i - 1]) return -1; return 0; }
      case 19: case 20: { bool u3 = c > o && gClose[i - 1] > gOpen[i - 1] && gClose[i - 2] > gOpen[i - 2], d3 = c < o && gClose[i - 1] < gOpen[i - 1] && gClose[i - 2] < gOpen[i - 2]; int u = u3 ? 1 : (d3 ? -1 : 0); return fam == 19 ? u : -u; }
      case 21: case 22: { bool big = rng > thr * gAtr[i - 1]; int u = (big && c > o) ? 1 : ((big && c < o) ? -1 : 0); return fam == 21 ? u : -u; }
      case 23: { double pdi[], ndi[], adx[], x[]; DiArr(pdi, ndi, adx); if(adx[i] <= adxmin) return 0; ArrayResize(x, NB); for(int j = 0; j < NB; j++) x[j] = pdi[j] - ndi[j]; if(CUp(x, i, 0)) return 1; if(CDn(x, i, 0)) return -1; return 0; }
      case 24: case 25: { EmaArr(gClose, 20, arr); double up0 = arr[i] + k * atr, lo0 = arr[i] - k * atr, up1 = arr[i - 1] + k * gAtr[i - 1], lo1 = arr[i - 1] - k * gAtr[i - 1], c1 = gClose[i - 1];
         if(fam == 24) { if(c - up0 > 0 && c1 - up1 <= 0) return 1; if(c - lo0 < 0 && c1 - lo1 >= 0) return -1; } else { if(c - lo0 > 0 && c1 - lo1 <= 0) return 1; if(c - up0 < 0 && c1 - up1 >= 0) return -1; } return 0; }
      case 26: { MqlDateTime t; TimeToStruct(R[i].time, t); datetime d0 = R[i].time - (t.hour * 3600 + t.min * 60 + t.sec); double dop = c; for(int j = i; j >= 0 && R[j].time >= d0; j--) dop = R[j].open;
         double dopPrev = dop; // abertura do dia vigente
         double c1 = gClose[i - 1]; if(c - dop > 0 && c1 - dop <= 0 && R[i - 1].time >= d0) return 1; if(c - dop < 0 && c1 - dop >= 0 && R[i - 1].time >= d0) return -1; return 0; }
      case 27: case 28: { MqlDateTime t; TimeToStruct(R[i].time, t); if(t.hour < 7 || t.hour >= 12) return 0; datetime d0 = R[i].time - (t.hour * 3600 + t.min * 60 + t.sec); double ah = -1e18, al = 1e18;
         for(int j = i; j >= 0 && R[j].time >= d0; j--) { MqlDateTime tj; TimeToStruct(R[j].time, tj); if(tj.hour < 7) { ah = MathMax(ah, gHigh[j]); al = MathMin(al, gLow[j]); } }
         if(ah < -1e17) return 0; double c1 = gClose[i - 1];
         if(fam == 27) { if(c > ah && c1 <= ah) return 1; if(c < al && c1 >= al) return -1; } else { if(l < al && c > al) return 1; if(h > ah && c < ah) return -1; } return 0; }
      case 29: { int nn = (int)n; double e20[], e50[]; EmaArr(gClose, 20, e20); EmaArr(gClose, 50, e50); double hh = -1e18, ll = 1e18;
         for(int j = i - nn; j < i; j++) { hh = MathMax(hh, gHigh[j]); ll = MathMin(ll, gLow[j]); }
         if(e20[i] > e50[i]) { double lv = hh - k * (hh - ll); if(l <= lv && c > lv) return 1; } else { double lv = ll + k * (hh - ll); if(h >= lv && c < lv) return -1; } return 0; }
      case 30: { double sup = LevelAt(i, (int)n, false), res = LevelAt(i, (int)n, true);
         if(sup != EMPTY_VALUE && l <= sup + thr * atr && c > sup) return 1; if(res != EMPTY_VALUE && h >= res - thr * atr && c < res) return -1; return 0; }
      case 31: { double res = LevelAt(i, (int)n, true), res1 = LevelAt(i - 1, (int)n, true), sup = LevelAt(i, (int)n, false), sup1 = LevelAt(i - 1, (int)n, false);
         if(res != EMPTY_VALUE && res1 != EMPTY_VALUE && c > res && gClose[i - 1] <= res1) return 1; if(sup != EMPTY_VALUE && sup1 != EMPTY_VALUE && c < sup && gClose[i - 1] >= sup1) return -1; return 0; }
      case 32: case 33: case 34: { int nn = (int)n; double f0, s0, sl0, f1, s1, sl1; ChanAt(nn, i, f0, s0, sl0); ChanAt(nn, i - 1, f1, s1, sl1);
         double u0 = f0 + k * s0, lo0 = f0 - k * s0, u1 = f1 + k * s1, lo1 = f1 - k * s1, c1 = gClose[i - 1];
         if(fam == 32) { if(c - lo0 > 0 && c1 - lo1 <= 0) return 1; if(c - u0 < 0 && c1 - u1 >= 0) return -1; }
         else if(fam == 33) { if(c - u0 > 0 && c1 - u1 <= 0) return 1; if(c - lo0 < 0 && c1 - lo1 >= 0) return -1; }
         else { if(c - lo0 > 0 && c1 - lo1 <= 0 && sl0 > 0) return 1; if(c - u0 < 0 && c1 - u1 >= 0 && sl0 < 0) return -1; } return 0; }
      case 35: { MqlDateTime t; TimeToStruct(R[i].time, t); if(t.hour != (int)lvl || t.min != (int)f) return 0; double e50[]; EmaArr(gClose, 50, e50); bool up = c > e50[i];
         if((int)g == 0) return up ? 1 : -1; return up ? -1 : 1; }
      case 37: { MqlDateTime t; TimeToStruct(R[i].time, t); int tod = t.hour * 60 + t.min, st0 = (lvl < 0.5 ? 120 : (lvl < 1.5 ? 600 : (lvl < 2.5 ? 930 : 990))), mm = (int)f;
         if(tod < st0 + mm || tod >= st0 + mm + 120) return 0;
         datetime d0 = R[i].time - (t.hour * 3600 + t.min * 60 + t.sec); double hi = -1e18, lo = 1e18; bool any = false;
         for(int j = i; j >= 0 && R[j].time >= d0; j--) { MqlDateTime tj; TimeToStruct(R[j].time, tj); int tt = tj.hour * 60 + tj.min; if(tt >= st0 && tt < st0 + mm) { hi = MathMax(hi, gHigh[j]); lo = MathMin(lo, gLow[j]); any = true; } }
         if(!any) return 0; double c1 = gClose[i - 1];
         if((int)g == 0) { if(c > hi && c1 <= hi) return 1; if(c < lo && c1 >= lo) return -1; }
         else { if(l < lo && c > lo) return 1; if(h > hi && c < hi) return -1; } return 0; }
      case 40: { int nn = (int)n, rr = (int)lvl; if(i < nn + 2) return 0; RsiArr(rr, arr);
         double b0 = 0, b1 = 0; for(int j = i - nn + 1; j <= i; j++) if(gClose[j] > gOpen[j]) b0++; for(int j = i - nn; j <= i - 1; j++) if(gClose[j] > gOpen[j]) b1++;
         double f0 = b0 / nn, f1 = b1 / nn, th = thr / 100.0, ob = f;
         bool up0 = f0 >= th && arr[i] < ob, up1 = f1 >= th && arr[i - 1] < ob, dn0 = f0 <= 1 - th && arr[i] > 100 - ob, dn1 = f1 <= 1 - th && arr[i - 1] > 100 - ob;
         if(up0 && !up1) return 1; if(dn0 && !dn1) return -1; return 0; }
      case 38: case 39: { MqlDateTime t; int tT = (lvl < 0.5 ? 930 : (lvl < 1.5 ? 1020 : 1260)), dl = (int)g, j = i - dl; if(j < 1) return 0; TimeToStruct(R[j].time, t);
         if(t.hour * 60 + t.min != tT) return 0; if((gHigh[j] - gLow[j]) < k * gAtr[j - 1]) return 0;
         int dir = gClose[j] > R[j].open ? 1 : (gClose[j] < R[j].open ? -1 : 0); if(dir == 0) return 0; return fam == 38 ? dir : -dir; }
      case 36: { MqlDateTime t; TimeToStruct(R[i].time, t); int tod = t.hour * 60 + t.min, h0 = (int)lvl * 60; if(tod < h0 + 30 || tod >= h0 + 150) return 0;
         datetime d0 = R[i].time - (t.hour * 3600 + t.min * 60 + t.sec); double hi = -1e18, lo = 1e18; bool any = false;
         for(int j = i; j >= 0 && R[j].time >= d0; j--) { MqlDateTime tj; TimeToStruct(R[j].time, tj); if(tj.hour == (int)lvl && tj.min < 30) { hi = MathMax(hi, gHigh[j]); lo = MathMin(lo, gLow[j]); any = true; } }
         if(!any) return 0; double c1 = gClose[i - 1]; if(c > hi && c1 <= hi) return 1; if(c < lo && c1 >= lo) return -1; return 0; }
#ifdef FACTORY_EXTRA
      default: return SignalExtra(fam, n, lvl, f, s, g, a, b, k, thr, adxmin);
#endif
   }
   return 0;
}
// ---- filtros (ids na ordem de FILT_ID do exportador) ----
bool FilterOk(int fid, int side)
{
   if(fid == 0) return true; int i = NB - 1; double arr[]; MqlDateTime t; TimeToStruct(R[i].time, t); int hr = t.hour, tod = t.hour * 60 + t.min, dw = t.day_of_week; bool nfp = (dw == 5 && t.day <= 7);
   switch(fid)
   {
      case 1: EmaArr(gClose, 288, arr); return side == 1 ? gClose[i] > arr[i] : gClose[i] < arr[i];
      case 2: EmaArr(gClose, 288, arr); return side == 1 ? gClose[i] < arr[i] : gClose[i] > arr[i];
      case 3: EmaArr(gClose, 2400, arr); return side == 1 ? gClose[i] > arr[i] : gClose[i] < arr[i];
      case 4: EmaArr(gClose, 2400, arr); return side == 1 ? gClose[i] < arr[i] : gClose[i] > arr[i];
      case 5: EmaArr(gClose, 50, arr); return side == 1 ? arr[i] > arr[i - 12] : arr[i] < arr[i - 12];
      case 6: case 7: { double p[], n[], ad[]; DiArr(p, n, ad); return fid == 6 ? ad[i] > 20 : ad[i] < 20; }
      case 8: case 9: { double tmp[]; ArrayResize(tmp, 2000); for(int j = 0; j < 2000; j++) tmp[j] = gAtr[NB - 2000 + j]; ArraySort(tmp); double med = (tmp[999] + tmp[1000]) / 2.0; return fid == 8 ? gAtr[i] / med > 1 : gAtr[i] / med < 1; }
      case 10: return hr >= 7 && hr < 12;
      case 11: return hr >= 13 && hr < 17;
      case 12: return hr >= 7 && hr < 17;
      case 13: return hr < 7;
      case 14: return hr >= 13 && hr < 20;
      case 16: case 17: case 18: case 19: case 20: case 21: case 22: case 23: case 24: case 25: case 26: case 27: { int a0 = (fid - 16) * 2; return hr >= a0 && hr < a0 + 2; }
      case 28: return tod >= 120 && tod < 240;
      case 29: return tod >= 600 && tod < 660;
      case 30: return tod >= 600 && tod < 720;
      case 31: return tod >= 840 && tod < 930;
      case 32: return tod >= 930 && tod < 990;
      case 33: return tod >= 990 && tod < 1110;
      case 34: return tod >= 935 && tod < 1020;
      case 35: return !((tod >= 900 && tod < 960) || (tod >= 1255 && tod < 1290));
      case 36: return nfp;
      case 37: return !nfp;
      case 38: return dw == 1;
      case 39: return dw == 5;
      case 40: return dw >= 2 && dw <= 4;
      case 15: { double sp = (double)SymbolInfoInteger(_Symbol, SYMBOL_SPREAD) * _Point; return sp / gAtr[i] < 0.12; }
   }
   return true;
}

bool DayBlocked(long magic, double gainPct, double lossPct)
{  // gestor do dia: para de operar quando o resultado fechado do dia (hora do servidor) bate o ganho ou a perda maxima (% do saldo do inicio do dia)
   if(gainPct <= 0 && lossPct <= 0) return false;
   datetime now = TimeCurrent(), d0 = now - (now % 86400); if(!HistorySelect(d0, now)) return false;
   double s = 0; for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
   { ulong tk = HistoryDealGetTicket(i); if(HistoryDealGetInteger(tk, DEAL_MAGIC) != magic || HistoryDealGetInteger(tk, DEAL_ENTRY) != DEAL_ENTRY_OUT) continue;
     s += HistoryDealGetDouble(tk, DEAL_PROFIT) + HistoryDealGetDouble(tk, DEAL_SWAP) + HistoryDealGetDouble(tk, DEAL_COMMISSION); }
   double b0 = AccountInfoDouble(ACCOUNT_BALANCE) - s;
   if(gainPct > 0 && s >= gainPct / 100.0 * b0) return true; if(lossPct > 0 && s <= -lossPct / 100.0 * b0) return true; return false;
}
'''

EXTRA = r'''//+------------------------------------------------------------------+
//| FactoryExtra.mqh - familias remodeladas de robos abertos          |
//| score_trend(41) ema_rsi_macd(42) vwap_dev(43) fvg_retest(44)      |
//| So e usado por robos dessas familias (#define FACTORY_EXTRA).     |
//+------------------------------------------------------------------+
double ClipD(double x, double lo, double hi) { return x < lo ? lo : (x > hi ? hi : x); }
double ScoreAt(int idx, int n, const double &ema[])
{
   if(idx < n + 2) return EMPTY_VALUE;
   double hh = -1e18, ll = 1e18;
   for(int j = idx - n + 1; j <= idx; j++) { hh = MathMax(hh, gHigh[j]); ll = MathMin(ll, gLow[j]); }
   double c = gClose[idx], at = gAtr[idx];
   double r1 = hh > ll ? 2.0 * (c - ll) / (hh - ll) - 1.0 : 0.0;
   double r2 = ClipD((c - ema[idx]) / (3.0 * at), -1.0, 1.0);
   int m = MathMax(10, n / 2); double st = 0;
   for(int j = idx - m + 1; j <= idx; j++) st += MathAbs(gClose[j] - gClose[j - 1]);
   double r3 = st > 0 ? (c - gClose[idx - m]) / st : 0.0;
   double r4 = ClipD((c - gClose[idx - n]) / (8.0 * at), -1.0, 1.0);
   return 5.0 + 5.0 * (r1 + r2 + r3 + r4) / 4.0;
}
double VwapAt(int idx)
{
   MqlDateTime t; TimeToStruct(R[idx].time, t); datetime d0 = R[idx].time - (t.hour * 3600 + t.min * 60 + t.sec);
   double s = 0; int cnt = 0;
   for(int j = idx; j >= 0 && R[j].time >= d0; j--) { s += (gHigh[j] + gLow[j] + gClose[j]) / 3.0; cnt++; }
   return cnt > 0 ? s / cnt : EMPTY_VALUE;
}
int SignalExtra(int fam, double n, double lvl, double f, double s, double g, double a, double b, double k, double thr, double adxmin)
{
   int i = NB - 1;
   double o = gOpen[i], h = gHigh[i], l = gLow[i], c = gClose[i], atr = gAtr[i];
   switch(fam)
   {
      case 41: {
         double ema[]; EmaArr(gClose, (int)a, ema); int nn = (int)n;
         double s0 = ScoreAt(i, nn, ema), s1 = ScoreAt(i - 1, nn, ema);
         if(s0 == EMPTY_VALUE || s1 == EMPTY_VALUE) return 0;
         if(s0 > thr && s1 <= thr) return 1;
         if(s0 < 10.0 - thr && s1 >= 10.0 - thr) return -1;
         return 0; }
      case 42: {
         double ea[], eb[], x[], rs[], ef[], es[], mm[], sg[];
         EmaArr(gClose, (int)a, ea); EmaArr(gClose, (int)b, eb); ArrayResize(x, NB);
         for(int j = 0; j < NB; j++) x[j] = ea[j] - eb[j];
         RsiArr(14, rs); EmaArr(gClose, 12, ef); EmaArr(gClose, 26, es); ArrayResize(mm, NB);
         for(int j = 0; j < NB; j++) mm[j] = ef[j] - es[j];
         EmaArr(mm, 9, sg); double hs = mm[i] - sg[i];
         if(CUp(x, i, 0) && rs[i] < lvl && hs > 0) return 1;
         if(CDn(x, i, 0) && rs[i] > 100 - lvl && hs < 0) return -1;
         return 0; }
      case 43: {
         double v0 = VwapAt(i), v1 = VwapAt(i - 1); if(v0 == EMPTY_VALUE || v1 == EMPTY_VALUE) return 0;
         double c1 = gClose[i - 1], a1 = gAtr[i - 1];
         if((int)g == 0)
         {
            double x0 = c - (v0 - k * atr), x1 = c1 - (v1 - k * a1); if(x0 > 0 && x1 <= 0) return 1;
            x0 = c - (v0 + k * atr); x1 = c1 - (v1 + k * a1); if(x0 < 0 && x1 >= 0) return -1;
            return 0;
         }
         double e50[]; EmaArr(gClose, 50, e50); bool rising = e50[i] > e50[i - 12];
         double y0 = c - v0, y1 = c1 - v1;
         if(y0 > 0 && y1 <= 0 && rising) return 1;
         if(y0 < 0 && y1 >= 0 && !rising) return -1;
         return 0; }
      case 44: {
         int nn = (int)n; double cmL = 1e18, cmH = -1e18;
         for(int m = 1; m <= nn; m++)
         {
            int t = i - m; if(t - 2 < 0) break;
            if(m >= 2) { cmL = MathMin(cmL, gLow[i - m + 1]); cmH = MathMax(cmH, gHigh[i - m + 1]); }
            if(gLow[t] > gHigh[t - 2] && gLow[t] - gHigh[t - 2] >= k * gAtr[t] && l <= gLow[t] && c > gLow[t] && c > o && cmL > gLow[t]) return 1;
            if(gHigh[t] < gLow[t - 2] && gLow[t - 2] - gHigh[t] >= k * gAtr[t] && h >= gHigh[t] && c < gHigh[t] && c < o && cmH < gHigh[t]) return -1;
         }
         return 0; }
   }
   return 0;
}
'''

EA = r'''//+------------------------------------------------------------------+
//| {name}
//| Gerado pela Fabrica de Robos. XAUUSD M5. Lote fixo, SL/TP em ATR14.
//| {desc}
//+------------------------------------------------------------------+
#property strict
#include <Trade\Trade.mqh>
#include <FactoryCore.mqh>
input double InpLot       = {lot};      // lote (fixo)
input long   InpMagic     = {magic};
input int    InpFam       = {fam};     // familia: {famname}
input double InpN = {n}; input double InpLvl = {lvl}; input double InpF = {f}; input double InpS = {s}; input double InpG = {g};
input double InpA = {a}; input double InpB = {b}; input double InpK = {k}; input double InpThr = {thr}; input double InpAdx = {adx};
input int    InpHoursMask = {hmask};   // horas permitidas (bits 0-23, aprendidas)
input double InpDayGain   = {dgain};   // GESTOR DO DIA: para de operar ao ganhar X% do saldo no dia (0 = desligado)
input double InpDayLoss   = {dloss};   // para de operar ao perder X% no dia (0 = desligado)
input int    InpFam2      = {fam2};    // 2o gatilho (confluencia, -1 = nenhum): {fam2name}
input double InpN2 = {q_n}; input double InpLvl2 = {q_lvl}; input double InpF2 = {q_f}; input double InpS2 = {q_s}; input double InpG2 = {q_g};
input double InpA2 = {q_a}; input double InpB2 = {q_b}; input double InpK2 = {q_k}; input double InpThr2 = {q_thr}; input double InpAdx2 = {q_adx};
input int    InpFilter1   = {f1};      // filtro 1: {f1name}
input int    InpFilter2   = {f2};      // filtro 2: {f2name}
input double InpTpAtr     = {tp};
input double InpSlAtr     = {sl};
input int    InpMaxBars   = 48;        // saida por tempo (barras M5)
input double InpMaxSpreadAtr = 0.6;   // nao entra se o spread for maior que X x ATR (0 = sem limite; antes era em pontos e travava corretoras com 3 digitos)
input bool   InpAllowReal = false;     // so conta DEMO por padrao
CTrade trade; datetime lastBar = 0;
int OnInit()
{
   if(!InpAllowReal && AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO) { Print("Robo da fabrica: so roda em conta DEMO (InpAllowReal=false)"); return INIT_FAILED; }
   if(_Period != PERIOD_M5) Print("FAB-DIAG: aviso - o robo usa velas M5 por dentro, entao funciona em qualquer timeframe do grafico/testador.");
   trade.SetExpertMagicNumber(InpMagic); return INIT_SUCCEEDED;
}
void CloseOld()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   { ulong tk = PositionGetTicket(i); if(!PositionSelectByTicket(tk) || PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
     if(TimeCurrent() - (datetime)PositionGetInteger(POSITION_TIME) >= InpMaxBars * 300) trade.PositionClose(tk); }
}
bool HasPos() { for(int i = 0; i < PositionsTotal(); i++) { ulong tk = PositionGetTicket(i); if(PositionSelectByTicket(tk) && PositionGetInteger(POSITION_MAGIC) == InpMagic && PositionGetString(POSITION_SYMBOL) == _Symbol) return true; } return false; }
int dgBars = 0, dgNoHist = 0, dgSpread = 0, dgHour = 0, dgDay = 0, dgNoSig = 0, dgFilt = 0, dgRisk = 0, dgOrders = 0; datetime dgLast = 0;
void DiagPrint()
{  // resumo a cada 24h no diario (aba Experts): mostra POR QUE o robo nao operou
   if(dgLast == 0) dgLast = TimeCurrent();
   if(TimeCurrent() - dgLast < 86400) return;
   dgLast = TimeCurrent();
   PrintFormat("FAB-DIAG 24h: barras=%d sem_historico=%d spread_alto=%d hora_bloqueada=%d dia_bloqueado=%d sem_sinal=%d filtro_bloqueou=%d risco_bloqueou=%d ordens=%d", dgBars, dgNoHist, dgSpread, dgHour, dgDay, dgNoSig, dgFilt, dgRisk, dgOrders);
   dgBars = 0; dgNoHist = 0; dgSpread = 0; dgHour = 0; dgDay = 0; dgNoSig = 0; dgFilt = 0; dgRisk = 0; dgOrders = 0;
}
void OnTick()
{
   CloseOld();
   datetime bar = iTime(_Symbol, PERIOD_M5, 0); if(bar == lastBar) return; lastBar = bar; dgBars++; DiagPrint();
   if(HasPos()) return;
   if(!LoadBars()) { dgNoHist++; if(dgNoHist == 1 || dgNoHist % 288 == 0) Print("FAB-DIAG: historico M5 insuficiente (precisa de ", NB, " barras M5, ~9 dias). No testador comece 10+ dias antes do periodo e baixe o historico do XAUUSD."); return; }
   if(InpMaxSpreadAtr > 0 && (double)SymbolInfoInteger(_Symbol, SYMBOL_SPREAD) * _Point > InpMaxSpreadAtr * gAtr[NB - 1]) { dgSpread++; return; }
   { MqlDateTime tt; TimeToStruct(R[NB - 1].time, tt); if(((InpHoursMask >> tt.hour) & 1) == 0) { dgHour++; return; } }
   if(DayBlocked(InpMagic, InpDayGain, InpDayLoss)) { dgDay++; return; }
   int sg = Signal(InpFam, InpN, InpLvl, InpF, InpS, InpG, InpA, InpB, InpK, InpThr, InpAdx); if(sg == 0) { dgNoSig++; return; }
   if(InpFam2 >= 0 && Signal(InpFam2, InpN2, InpLvl2, InpF2, InpS2, InpG2, InpA2, InpB2, InpK2, InpThr2, InpAdx2) != sg) { dgNoSig++; return; }
   if(!FilterOk(InpFilter1, sg) || !FilterOk(InpFilter2, sg)) { dgFilt++; return; }
   double atr = gAtr[NB - 1], ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK), bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double tpd = InpTpAtr * atr, sld = InpSlAtr * atr;
   double bal = AccountInfoDouble(ACCOUNT_BALANCE); double tv = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE_LOSS), ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tv > 0 && ts > 0 && sld / ts * tv * InpLot > bal) { Print("Saldo menor que a perda no stop: nao opera"); return; }
   dgOrders++;
   if(sg > 0) trade.Buy(InpLot, _Symbol, ask, NormalizeDouble(ask - sld, _Digits), NormalizeDouble(ask + tpd, _Digits), "FAB");
   else       trade.Sell(InpLot, _Symbol, bid, NormalizeDouble(bid + sld, _Digits), NormalizeDouble(bid - tpd, _Digits), "FAB");
}
'''

GRID_EA = r"""//+------------------------------------------------------------------+
//| {name}  (GRID com stop de cesta + trailing)
//| Gerado pela Fabrica de Robos. XAUUSD M5. {desc}
//+------------------------------------------------------------------+
#property strict
#include <Trade\Trade.mqh>
#include <FactoryCore.mqh>
input double InpLot       = {lot};      // lote base (1 unidade)
input long   InpMagic     = {magic};
input int    InpFam       = {fam};     // gatilho: {famname}
input double InpN = {n}; input double InpLvl = {lvl}; input double InpF = {f}; input double InpS = {s}; input double InpG = {g};
input double InpA = {a}; input double InpB = {b}; input double InpK = {k}; input double InpThr = {thr}; input double InpAdx = {adx};
input int    InpHoursMask = {hmask};   // horas permitidas (bits 0-23, aprendidas)
input double InpDayGain   = {dgain};   // GESTOR DO DIA: para de operar ao ganhar X% do saldo no dia (0 = desligado)
input double InpDayLoss   = {dloss};   // para de operar ao perder X% no dia (0 = desligado)
input int    InpFam2      = {fam2};    // 2o gatilho (confluencia, -1 = nenhum): {fam2name}
input double InpN2 = {q_n}; input double InpLvl2 = {q_lvl}; input double InpF2 = {q_f}; input double InpS2 = {q_s}; input double InpG2 = {q_g};
input double InpA2 = {q_a}; input double InpB2 = {q_b}; input double InpK2 = {q_k}; input double InpThr2 = {q_thr}; input double InpAdx2 = {q_adx};
input int    InpFilter1   = {f1};      // filtro 1: {f1name}
input int    InpFilter2   = {f2};      // filtro 2: {f2name}
input double InpStepAtr   = {gstep};   // distancia entre ordens (x ATR)
input int    InpLevels    = {glevels}; // niveis maximos
input double InpMult      = {gmult};   // multiplicador de unidades por nivel
input double InpBasketTp  = {ggtp};    // alvo da cesta acima do preco medio (x ATR); com trailing = ativacao
input double InpBasketSl  = {ggsl};    // STOP DA CESTA: abaixo do ultimo nivel (x ATR)
input double InpTrailDist = {gtdist};  // TRAILING STOP da cesta (x ATR); 0 = desligado
input double InpStepGrow  = {gsmult};  // passo CRESCENTE: cada distancia = anterior x este valor (1 = fixo)
input double InpTpShrink  = {gshrink};  // alvo da cesta encolhe a cada nivel (x este valor)
input bool   InpLinear    = {glin};     // unidades 1,2,3,4... por nivel (em vez de multiplicador)
input bool   InpBreakeven = {gbe};      // a partir do 2o nivel sai no 0x0 (+0.1 ATR)
input bool   InpPyramid   = {gpir};     // PIRAMIDE: soma ordens A FAVOR do preco; o stop da cesta acompanha o preco
input int    InpMaxBars   = {gmb};      // saida por tempo (barras M5)
input bool   InpV2        = {gv2};      // MODO GridRSI v2: cada ordem com TP e SL proprios (SL = InpBasketSl x TP); InpBasketTp = TP da ordem (x ATR)
input double InpBasketStopPct = {gbs};  // v2: fecha TUDO se a perda flutuante passar X% do saldo
input int    InpPauseHours = {gpause};  // v2: horas de pausa apos o stop de cesta
input double InpMaxSpreadAtr = 0.6;   // nao entra se o spread for maior que X x ATR (0 = sem limite)
input double InpMaxRiskPct = 0.0;     // limite de RISCO por cesta (% do saldo): 0 = desligado (antes 3% bloqueava TODAS as entradas em silencio quando o lote era alto)
input bool   InpAllowReal = false;     // so conta DEMO por padrao
CTrade trade; datetime gPause = 0; datetime lastBar = 0, gStart = 0; double gE0 = 0, gbAtr = 0; int gDir = 0, gNext = 0; bool gTrail = false; double gRun = 0;
int Units(int j) { if(InpLinear) return j + 1; return (int)MathMax(1, MathRound(MathPow(InpMult, j))); }
double Off(int j, double atr) { double s = 0; for(int q = 0; q < j; q++) s += MathPow(InpStepGrow, q); return s * InpStepAtr * atr; }
double TpK(int k) { if(k < 0) k = 0; if(InpBreakeven && k >= 1) return 0.1; return MathMax(0.15, InpBasketTp * MathPow(InpTpShrink, k)); }
double Vol(int j) { double st = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP), v = Units(j) * InpLot; return MathMax(SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN), MathFloor(v / st) * st); }
int OnInit()
{
   if(!InpAllowReal && AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO) { Print("Robo da fabrica: so roda em conta DEMO"); return INIT_FAILED; }
   if(_Period != PERIOD_M5) Print("FAB-DIAG: aviso - o robo usa velas M5 por dentro, entao funciona em qualquer timeframe do grafico/testador.");
   trade.SetExpertMagicNumber(InpMagic); string k = "FAB" + (string)InpMagic;
   if(GlobalVariableCheck(k + "dir")) { gDir = (int)GlobalVariableGet(k + "dir"); gE0 = GlobalVariableGet(k + "e0"); gbAtr = GlobalVariableGet(k + "atr"); gStart = (datetime)GlobalVariableGet(k + "t0"); gNext = (int)GlobalVariableGet(k + "nx"); gTrail = GlobalVariableGet(k + "tr") > 0; gRun = GlobalVariableGet(k + "run"); }
   return INIT_SUCCEEDED;
}
void Save() { string k = "FAB" + (string)InpMagic; GlobalVariableSet(k + "dir", gDir); GlobalVariableSet(k + "e0", gE0); GlobalVariableSet(k + "atr", gbAtr); GlobalVariableSet(k + "t0", (double)gStart); GlobalVariableSet(k + "nx", gNext); GlobalVariableSet(k + "tr", gTrail ? 1 : 0); GlobalVariableSet(k + "run", gRun); }
int Basket(double &avg, double &vol)
{
   int n = 0; double sv = 0, sp = 0;
   for(int i = 0; i < PositionsTotal(); i++) { ulong tk = PositionGetTicket(i); if(!PositionSelectByTicket(tk) || PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      double v = PositionGetDouble(POSITION_VOLUME); sv += v; sp += v * PositionGetDouble(POSITION_PRICE_OPEN); n++; }
   vol = sv; avg = sv > 0 ? sp / sv : 0; return n;
}
void CloseAll()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--) { ulong tk = PositionGetTicket(i); if(PositionSelectByTicket(tk) && PositionGetInteger(POSITION_MAGIC) == InpMagic) trade.PositionClose(tk); }
   gDir = 0; gNext = 0; gTrail = false; Save();
}
int dgBars = 0, dgNoHist = 0, dgSpread = 0, dgHour = 0, dgDay = 0, dgNoSig = 0, dgFilt = 0, dgRisk = 0, dgOrders = 0; datetime dgLast = 0;
void DiagPrint()
{  // resumo a cada 24h no diario (aba Experts): mostra POR QUE o robo nao operou
   if(dgLast == 0) dgLast = TimeCurrent();
   if(TimeCurrent() - dgLast < 86400) return;
   dgLast = TimeCurrent();
   PrintFormat("FAB-DIAG 24h: barras=%d sem_historico=%d spread_alto=%d hora_bloqueada=%d dia_bloqueado=%d sem_sinal=%d filtro_bloqueou=%d risco_bloqueou=%d ordens=%d", dgBars, dgNoHist, dgSpread, dgHour, dgDay, dgNoSig, dgFilt, dgRisk, dgOrders);
   dgBars = 0; dgNoHist = 0; dgSpread = 0; dgHour = 0; dgDay = 0; dgNoSig = 0; dgFilt = 0; dgRisk = 0; dgOrders = 0;
}
void OnTick()
{
   double avg, vol; int np = Basket(avg, vol);
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK), bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(np == 0 && gDir != 0) { gDir = 0; gNext = 0; gTrail = false; Save(); }
   if(np > 0 && gDir != 0)
   {
      if(InpV2)
      {
         double fl = 0; for(int q = 0; q < PositionsTotal(); q++) { ulong tq = PositionGetTicket(q); if(PositionSelectByTicket(tq) && PositionGetInteger(POSITION_MAGIC) == InpMagic && PositionGetString(POSITION_SYMBOL) == _Symbol) fl += PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP); }
         if(fl <= -AccountInfoDouble(ACCOUNT_BALANCE) * InpBasketStopPct / 100.0) { CloseAll(); gPause = TimeCurrent() + InpPauseHours * 3600; Print("STOP DE CESTA v2: ", DoubleToString(fl, 2)); return; }
         double tpd = InpBasketTp * gbAtr, sld = InpBasketSl * tpd;
         if(gNext < InpLevels)
         {
            if(gDir > 0 && ask <= gE0 - Off(gNext, gbAtr)) { if(trade.Buy(Vol(gNext), _Symbol, ask, NormalizeDouble(ask - sld, _Digits), NormalizeDouble(ask + tpd, _Digits), "FABG")) { gNext++; Save(); } return; }
            if(gDir < 0 && bid >= gE0 + Off(gNext, gbAtr)) { if(trade.Sell(Vol(gNext), _Symbol, bid, NormalizeDouble(bid + sld, _Digits), NormalizeDouble(bid - tpd, _Digits), "FABG")) { gNext++; Save(); } return; }
         }
         if(TimeCurrent() - gStart >= InpMaxBars * 300) CloseAll();
         return;
      }
      if(InpPyramid)
      {
         double tr = InpBasketSl * gbAtr;
         if(gDir > 0)
         {
            gRun = MathMax(gRun, bid); if(bid <= gRun - tr) { CloseAll(); return; }
            if(gNext < InpLevels && ask >= gE0 + Off(gNext, gbAtr)) { if(trade.Buy(Vol(gNext), _Symbol, ask, 0, 0, "FABG")) { gNext++; Save(); } return; }
         }
         else
         {
            gRun = MathMin(gRun, ask); if(ask >= gRun + tr) { CloseAll(); return; }
            if(gNext < InpLevels && bid <= gE0 - Off(gNext, gbAtr)) { if(trade.Sell(Vol(gNext), _Symbol, bid, 0, 0, "FABG")) { gNext++; Save(); } return; }
         }
      }
      else
      {
         double slp, tpp, tk = TpK(gNext - 1), td = MathMin(InpTrailDist, 0.8 * tk) * gbAtr;
         if(gDir > 0)
         {
            slp = gE0 - Off(InpLevels - 1, gbAtr) - InpBasketSl * gbAtr; tpp = avg + tk * gbAtr;
            if(bid <= slp) { CloseAll(); return; }
            if(gNext < InpLevels && ask <= gE0 - Off(gNext, gbAtr)) { if(trade.Buy(Vol(gNext), _Symbol, ask, 0, 0, "FABG")) { gNext++; Save(); } return; }
            if(!gTrail && bid >= tpp) { if(td <= 0) { CloseAll(); return; } gTrail = true; gRun = bid; Save(); }
            if(gTrail) { gRun = MathMax(gRun, bid); if(bid <= gRun - td) { CloseAll(); return; } }
         }
         else
         {
            slp = gE0 + Off(InpLevels - 1, gbAtr) + InpBasketSl * gbAtr; tpp = avg - tk * gbAtr;
            if(ask >= slp) { CloseAll(); return; }
            if(gNext < InpLevels && bid >= gE0 + Off(gNext, gbAtr)) { if(trade.Sell(Vol(gNext), _Symbol, bid, 0, 0, "FABG")) { gNext++; Save(); } return; }
            if(!gTrail && ask <= tpp) { if(td <= 0) { CloseAll(); return; } gTrail = true; gRun = ask; Save(); }
            if(gTrail) { gRun = MathMin(gRun, ask); if(ask >= gRun + td) { CloseAll(); return; } }
         }
      }
      if(TimeCurrent() - gStart >= InpMaxBars * 300) CloseAll();
      return;
   }
   datetime bar = iTime(_Symbol, PERIOD_M5, 0); if(bar == lastBar) return; lastBar = bar; dgBars++; DiagPrint();
   if(!LoadBars()) { dgNoHist++; if(dgNoHist == 1 || dgNoHist % 288 == 0) Print("FAB-DIAG: historico M5 insuficiente (precisa de ", NB, " barras M5, ~9 dias). No testador comece 10+ dias antes do periodo e baixe o historico do XAUUSD."); return; }
   if(InpMaxSpreadAtr > 0 && (double)SymbolInfoInteger(_Symbol, SYMBOL_SPREAD) * _Point > InpMaxSpreadAtr * gAtr[NB - 1]) { dgSpread++; return; }
   { MqlDateTime tt; TimeToStruct(R[NB - 1].time, tt); if(((InpHoursMask >> tt.hour) & 1) == 0) { dgHour++; return; } }
   if(DayBlocked(InpMagic, InpDayGain, InpDayLoss)) { dgDay++; return; }
   int sg = Signal(InpFam, InpN, InpLvl, InpF, InpS, InpG, InpA, InpB, InpK, InpThr, InpAdx); if(sg == 0) { dgNoSig++; return; }
   if(InpFam2 >= 0 && Signal(InpFam2, InpN2, InpLvl2, InpF2, InpS2, InpG2, InpA2, InpB2, InpK2, InpThr2, InpAdx2) != sg) { dgNoSig++; return; }
   if(!FilterOk(InpFilter1, sg) || !FilterOk(InpFilter2, sg)) { dgFilt++; return; }
   double atr = gAtr_Last();
   if(TimeCurrent() < gPause) return;
   double risk = 0; for(int j = 0; j < InpLevels; j++) risk += Units(j) * (InpV2 ? InpBasketSl * InpBasketTp * atr : InpPyramid ? Off(j, atr) + InpBasketSl * atr : Off(InpLevels - 1, atr) - Off(j, atr) + InpBasketSl * atr);
   double tv = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE_LOSS), ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(InpMaxRiskPct > 0 && tv > 0 && ts > 0 && risk / ts * tv * InpLot > AccountInfoDouble(ACCOUNT_BALANCE) * InpMaxRiskPct / 100.0) { dgRisk++; if(dgRisk == 1) Print("FAB-DIAG: risco da cesta acima de InpMaxRiskPct; aumente InpMaxRiskPct (0 desliga) ou reduza o lote"); return; }
   double tpd0 = InpBasketTp * atr, sld0 = InpBasketSl * tpd0;
   dgOrders++;
   bool ok = InpV2 ? (sg > 0 ? trade.Buy(Vol(0), _Symbol, ask, NormalizeDouble(ask - sld0, _Digits), NormalizeDouble(ask + tpd0, _Digits), "FABG") : trade.Sell(Vol(0), _Symbol, bid, NormalizeDouble(bid + sld0, _Digits), NormalizeDouble(bid - tpd0, _Digits), "FABG"))
                   : (sg > 0 ? trade.Buy(Vol(0), _Symbol, ask, 0, 0, "FABG") : trade.Sell(Vol(0), _Symbol, bid, 0, 0, "FABG"));
   if(ok) { gDir = sg; gE0 = sg > 0 ? ask : bid; gbAtr = atr; gStart = TimeCurrent(); gNext = 1; gTrail = false; gRun = InpPyramid ? (sg > 0 ? bid : ask) : 0; Save(); }
}
double gAtr_Last() { return gAtr_core(); }
"""

def gen(spec, rid, desc=""):
    p = dict(spec["p"])
    if spec["fam"] == "gridrsi": p = dict(n=p["n"], thr=p["thr"], lvl=p["r"], f=p["ob"])
    fl = (spec["filters"] + ["sem filtro", "sem filtro"])[:2]
    v = {k: p.get(k, 0) for k in PNAMES}
    name = f"Fab_{rid}"; vals = dict(name=name, desc=desc[:150], magic=71000 + int(rid), fam=FAM_ID.index(spec["fam"]), famname=spec["fam"], n=v["n"], lvl=v["lvl"], f=v["f"], s=v["s"], g=v["g"], a=v["a"], b=v["b"], k=v["k"], thr=v["thr"], adx=v["adx"],
        hmask=(sum(1 << h for h in spec["hours"]) if spec.get("hours") else 16777215), lot=spec.get("lot", 0.01), f1=FILT_ID.index(fl[0]), f1name=fl[0], f2=FILT_ID.index(fl[1]), f2name=fl[1], tp=spec["tp"], sl=spec["sl"])
    dy = spec.get("day") or {}; vals.update(dgain=dy.get("g", 0), dloss=dy.get("l", 0), fam2=(FAM_ID.index(spec["fam2"]) if spec.get("fam2") else -1), fam2name=spec.get("fam2", "nenhum"))
    p2 = spec.get("p2", {}); vals.update({"q_" + k: p2.get(k, 0) for k in PNAMES})
    txt = EA
    if "grid" in spec:
        g = spec["grid"]; vals.update(gstep=g["step"], glevels=g["levels"], gmult=g["mult"], ggtp=g["gtp"], ggsl=g["gsl"], gtdist=g.get("tdist", 0.0), gsmult=g.get("smult", 1.0), gshrink=g.get("shrink", 1.0), glin=str(bool(g.get("lin"))).lower(), gbe=str(bool(g.get("be"))).lower(), gpir=str(g.get("mode") == "pir").lower(), gmb=g.get("mb", 288), gv2=str(g.get("mode") == "v2").lower(), gbs=g.get("bs", 4), gpause=g.get("pause", 24)); txt = GRID_EA
    if spec["fam"] in fam_extra.NOVAS or spec.get("fam2") in fam_extra.NOVAS:      # familias remodeladas: motor extra isolado (os outros robos nao mudam)
        txt = txt.replace("#include <FactoryCore.mqh>", "#define FACTORY_EXTRA\n#include <FactoryCore.mqh>\n#include <FactoryExtra.mqh>")
        open(os.path.join(MT5, "Include", "FactoryExtra.mqh"), "w", encoding="utf-8-sig").write(EXTRA)
    for k_, v_ in vals.items(): txt = txt.replace("{" + k_ + "}", str(v_))
    open(os.path.join(MT5, "Experts", name + ".mq5"), "w", encoding="utf-8-sig").write(txt); return name

if __name__ == "__main__":
    open(os.path.join(MT5, "Include", "FactoryCore.mqh"), "w", encoding="utf-8-sig").write(CORE)
    specs = []
    if "--hall" in sys.argv:
        st = json.load(urllib.request.urlopen("http://localhost:8765/api/state")); specs = [(h["rid"], h["spec"], h["name"] + " | " + h["verdict"]) for h in st["hall"]]
    else:
        for a in sys.argv[1:]: d = json.load(open(a)); specs.append((d.get("rid", 0), d["spec"], d.get("name", "")))
    for rid, spec, desc in specs: print(gen(spec, rid, desc))
