"""Gera o codigo-fonte MQL5 de um genoma. A logica espelha o Python (decisao no fechamento da barra,
execucao na abertura da seguinte). NAO compilado aqui: compile no MetaEditor (F7) e valide no Strategy
Tester com 'Todos os ticks baseados em ticks reais' antes de qualquer uso."""
import os
import bootstrap  # noqa
import strategy_spec as ss

TF = {"M5": "PERIOD_M5", "M15": "PERIOD_M15", "M30": "PERIOD_M30", "H1": "PERIOD_H1"}

TEMPLATE = r'''//+------------------------------------------------------------------+
//| @@NAME@@
//| Gerado pelo XAU QUANT AI ENGINE. Hipotese:
//| @@HYP@@
//| Estrategia faixa @@TIER@@ - NAO operar sem validar no Strategy Tester (ticks reais HFM).
//+------------------------------------------------------------------+
#property strict
#property version "1.00"
#include <Trade/Trade.mqh>

input double InpRiskPercent = @@RISK@@;   // risco por operacao (% do saldo)
input double InpSlAtr       = @@SLATR@@;  // stop = ATR * fator
input double InpTpRR        = @@TPRR@@;   // alvo = stop * R
input int    InpAtrN        = @@ATRN@@;
input int    InpMaxHoldBars = @@MAXHOLD@@;
input int    InpHourFromUTC = @@H0@@;
input int    InpHourToUTC   = @@H1@@;
input int    InpMaxSpreadPts= @@MAXSPR@@;
input long   InpMagic       = @@MAGIC@@;
@@INPUTS@@
const ENUM_TIMEFRAMES TF = @@TF@@;
CTrade trade;
int hAtr@@HDECL@@;
datetime lastBar = 0;
datetime entryBar = 0;

bool Ok(double v) { return v != EMPTY_VALUE && MathIsValidNumber(v); }
double B(int h, int buf, int shift)
{
   double a[1];
   if(CopyBuffer(h, buf, shift, 1, a) != 1) return EMPTY_VALUE;
   return a[0];
}

int OnInit()
{
   hAtr = iATR(_Symbol, TF, InpAtrN);
@@HINIT@@
   if(hAtr == INVALID_HANDLE@@HCHK@@) return INIT_FAILED;
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(30);
   return INIT_SUCCEEDED;
}

int Signal()
{
   double c1 = iClose(_Symbol, TF, 1), o1 = iOpen(_Symbol, TF, 1);
   double c2 = iClose(_Symbol, TF, 2), o2 = iOpen(_Symbol, TF, 2);
@@SIGNAL@@
   return 0;
}

bool HasPosition()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong tk = PositionGetTicket(i);
      if(PositionSelectByTicket(tk) && PositionGetInteger(POSITION_MAGIC) == InpMagic
         && PositionGetString(POSITION_SYMBOL) == _Symbol) return true;
   }
   return false;
}

void CloseMine()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong tk = PositionGetTicket(i);
      if(PositionSelectByTicket(tk) && PositionGetInteger(POSITION_MAGIC) == InpMagic
         && PositionGetString(POSITION_SYMBOL) == _Symbol) trade.PositionClose(tk);
   }
}

double CalcLots(double slDist)
{
   double tickSize = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   double tickVal  = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double vmin = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN), vmax = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(tickSize <= 0 || tickVal <= 0 || slDist <= 0) return 0;
   double riskMoney = AccountInfoDouble(ACCOUNT_BALANCE) * InpRiskPercent / 100.0;
   double lots = MathFloor(riskMoney / (slDist / tickSize * tickVal) / step) * step;
   if(lots > vmax) lots = vmax;
   if(lots < vmin) return 0;   // igual ao motor: nao opera se o lote minimo excede o risco
   return lots;
}

void OnTick()
{
   datetime bar = iTime(_Symbol, TF, 0);
   if(bar == lastBar) return;
   lastBar = bar;

   bool has = HasPosition();
   if(has && entryBar > 0 && (int)((bar - entryBar) / PeriodSeconds(TF)) >= InpMaxHoldBars)
   { CloseMine(); has = false; }
   if(has) return;

   MqlDateTime g; TimeToStruct(TimeGMT(), g);
   if(g.hour < InpHourFromUTC || g.hour >= InpHourToUTC) return;
   if(SymbolInfoInteger(_Symbol, SYMBOL_SPREAD) > InpMaxSpreadPts) return;

   int s = Signal();
   if(s == 0) return;
   double atr = B(hAtr, 0, 1);
   if(!Ok(atr)) return;
   double sl = atr * InpSlAtr, tp = sl * InpTpRR;
   double lots = CalcLots(sl);
   if(lots <= 0) return;
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK), bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   int dg = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   bool ok = (s > 0)
      ? trade.Buy(lots, _Symbol, ask, NormalizeDouble(ask - sl, dg), NormalizeDouble(ask + tp, dg), "XQ")
      : trade.Sell(lots, _Symbol, bid, NormalizeDouble(bid + sl, dg), NormalizeDouble(bid - tp, dg), "XQ");
   if(ok) entryBar = bar;
}
'''


def _fam(g):
    p = g.p
    if g.family == "trend_pullback":
        return dict(
            inputs=f"input int InpEmaF={p['ema_f']}; input int InpEmaS={p['ema_s']}; input int InpRsiN={p['rsi_n']}; input int InpRsiLvl={p['rsi_lvl']};",
            hdecl=", hEF, hES, hRsi",
            hinit="   hEF = iMA(_Symbol, TF, InpEmaF, 0, MODE_EMA, PRICE_CLOSE);\n   hES = iMA(_Symbol, TF, InpEmaS, 0, MODE_EMA, PRICE_CLOSE);\n   hRsi = iRSI(_Symbol, TF, InpRsiN, PRICE_CLOSE);",
            hchk=" || hEF == INVALID_HANDLE || hES == INVALID_HANDLE || hRsi == INVALID_HANDLE",
            sig="""   double ef = B(hEF,0,1), es = B(hES,0,1), r1 = B(hRsi,0,1), r2 = B(hRsi,0,2);
   if(!Ok(ef)||!Ok(es)||!Ok(r1)||!Ok(r2)) return 0;
   if(ef > es && r2 < InpRsiLvl && r1 >= InpRsiLvl) return 1;
   if(ef < es && r2 > 100 - InpRsiLvl && r1 <= 100 - InpRsiLvl) return -1;""")
    if g.family == "breakout":
        et = p["ema_t"]
        return dict(
            inputs=f"input int InpN={p['n']}; input int InpEmaT={et};",
            hdecl=", hEt", hinit="   hEt = (InpEmaT > 0) ? iMA(_Symbol, TF, InpEmaT, 0, MODE_EMA, PRICE_CLOSE) : 0;",
            hchk=" || (InpEmaT > 0 && hEt == INVALID_HANDLE)",
            sig="""   int ih = iHighest(_Symbol, TF, MODE_HIGH, InpN, 2), il = iLowest(_Symbol, TF, MODE_LOW, InpN, 2);
   if(ih < 0 || il < 0) return 0;
   double hh = iHigh(_Symbol, TF, ih), ll = iLow(_Symbol, TF, il);
   double e = (InpEmaT > 0) ? B(hEt,0,1) : 0;
   if(InpEmaT > 0 && !Ok(e)) return 0;
   if(c1 > hh && (InpEmaT == 0 || c1 > e)) return 1;
   if(c1 < ll && (InpEmaT == 0 || c1 < e)) return -1;""")
    if g.family == "mean_reversion":
        return dict(
            inputs=f"input int InpN={p['n']}; input double InpK={p['k']}; input int InpRsiN={p['rsi_n']}; input int InpRsiX={p['rsi_x']};",
            hdecl=", hBb, hRsi",
            hinit="   hBb = iBands(_Symbol, TF, InpN, 0, InpK, PRICE_CLOSE);\n   hRsi = iRSI(_Symbol, TF, InpRsiN, PRICE_CLOSE);",
            hchk=" || hBb == INVALID_HANDLE || hRsi == INVALID_HANDLE",
            sig="""   double up = B(hBb,1,1), lo = B(hBb,2,1), r = B(hRsi,0,1);
   if(!Ok(up)||!Ok(lo)||!Ok(r)) return 0;
   if(c1 < lo && r < InpRsiX) return 1;
   if(c1 > up && r > 100 - InpRsiX) return -1;""")
    if g.family == "momentum":
        return dict(
            inputs=f"input int InpFast={p['fast']}; input int InpSlow={p['slow']}; input int InpSig={p['sig']}; input int InpEmaT={p['ema_t']};",
            hdecl=", hMacd, hEt",
            hinit="   hMacd = iMACD(_Symbol, TF, InpFast, InpSlow, InpSig, PRICE_CLOSE);\n   hEt = iMA(_Symbol, TF, InpEmaT, 0, MODE_EMA, PRICE_CLOSE);",
            hchk=" || hMacd == INVALID_HANDLE || hEt == INVALID_HANDLE",
            sig="""   double m1 = B(hMacd,0,1), s1 = B(hMacd,1,1), m2 = B(hMacd,0,2), s2 = B(hMacd,1,2), e = B(hEt,0,1);
   if(!Ok(m1)||!Ok(s1)||!Ok(m2)||!Ok(s2)||!Ok(e)) return 0;
   if(m2 <= s2 && m1 > s1 && c1 > e) return 1;
   if(m2 >= s2 && m1 < s1 && c1 < e) return -1;""")
    if g.family == "price_action":
        return dict(
            inputs=f"input int InpEmaT={p['ema_t']}; input double InpBody={p['body']};",
            hdecl=", hEt", hinit="   hEt = iMA(_Symbol, TF, InpEmaT, 0, MODE_EMA, PRICE_CLOSE);",
            hchk=" || hEt == INVALID_HANDLE",
            sig="""   double e = B(hEt,0,1), a = B(hAtr,0,1);
   if(!Ok(e)||!Ok(a)) return 0;
   bool big = MathAbs(c1 - o1) >= InpBody * a;
   if(c1 > o1 && c2 < o2 && c1 > o2 && o1 < c2 && big && c1 > e) return 1;
   if(c1 < o1 && c2 > o2 && c1 < o2 && o1 > c2 && big && c1 < e) return -1;""")
    raise ValueError(g.family)


def generate_ea_source(g, market, risk, tier="?"):
    f = _fam(g)
    h0, h1 = ss.SESSIONS[g.session]
    rep = {"NAME": f"XQ_{g.family}_{g.hash()}", "HYP": ss.HYPOTHESES[g.family], "TIER": tier,
           "RISK": risk["risk_per_trade_pct"], "SLATR": g.sl_atr, "TPRR": g.tp_rr, "ATRN": g.atr_n,
           "MAXHOLD": g.max_hold, "H0": h0, "H1": h1, "MAXSPR": int(market["max_spread_points"]),
           "MAGIC": int(g.hash()[:8], 16), "INPUTS": f["inputs"], "TF": TF[g.tf], "HDECL": f["hdecl"],
           "HINIT": f["hinit"], "HCHK": f["hchk"], "SIGNAL": f["sig"]}
    s = TEMPLATE
    for k, v in rep.items():
        s = s.replace(f"@@{k}@@", str(v))
    return s


def write_ea(g, market, risk, out_dir, tier):
    os.makedirs(out_dir, exist_ok=True)
    p = os.path.join(out_dir, f"{tier}_XQ_{g.family}_{g.hash()}.mq5")
    with open(p, "w", encoding="utf-8") as f:
        f.write(generate_ea_source(g, market, risk, tier))
    return p
