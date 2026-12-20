"""Gera o EA MQL5 (MT5) de um robo de POSICOES AGENDADAS achado pela fabrica (agenda.py). Mesma logica do simulador:
escada de ordens pendentes em volta de uma ancora, fechamento por cesta (alvo/stop em US$), tempo maximo, recolocar se ninguem foi tocado.
Indicadores (EMA, RSI, ATR) calculados no proprio EA com as MESMAS formulas do simulador (media exponencial), nao com o iATR do MT5 (que usa media simples)."""

FAM_ID = {"sempre": 0, "esticado": 1, "rsi": 2, "vela_grande": 3, "compressao": 4, "horario": 5}

EA = r'''//+------------------------------------------------------------------+
//| @@NOME@@  -  ROBO DE POSICOES AGENDADAS (gerado pela Fabrica)
//| @@DESC@@
//| SO DEMO. Grade de pendentes pode ter perda grande se o preco andar sem voltar.
//| Gera uma escada de ordens pendentes acima/abaixo de uma ancora; quando o lucro da CESTA
//| chega no alvo (US$) fecha tudo e apaga as pendentes; depois acha outra ancora e refaz.
//+------------------------------------------------------------------+
#property strict
#property version "1.00"
#include <Trade/Trade.mqh>
input long   InpMagic      = @@MAGIC@@;
input bool   InpAllowReal  = false;       // false = recusa rodar em conta REAL
input double InpLotMult    = @@ESC@@;     // multiplicador de lote (a fabrica sugere conforme a banca)
input group "=== escada ==="
input int    InpMode       = @@MODE@@;    // 0 = STOP (compra acima / venda abaixo, rompe)  1 = LIMIT (venda acima / compra abaixo, retrai)  2 = FIBONACCI (retracoes + extensoes da ultima oscilacao)  3 = PIVOT do dia anterior (R1-R3 / S1-S3)
input int    InpFw         = @@FW@@;      // modo 2: janela da oscilacao em minutos (maxima e minima das ultimas N velas M1)
input int    InpN          = @@N@@;       // degraus por lado
input int    InpUnit       = @@UN@@;      // 0 = distancias em PONTOS   1 = distancias em multiplos do ATR(60) de M1
input double InpD1         = @@D1@@;      // distancia do 1o degrau
input double InpDs         = @@DS@@;      // aumento a cada degrau (100, 200, 300 = 100 e 100)
input double InpGr         = @@GR@@;      // crescimento do aumento (1.0 = linear)
input double InpLot0       = @@LOT0@@;    // lote do 1o degrau (antes do multiplicador)
input double InpLotInc     = @@LINC@@;    // soma por degrau: lote = Lot0*(1+k*LotInc)
input double InpLotMul     = @@LMUL@@;    // e multiplica por LotMul^k
input double InpLotMax     = @@LOTMAX@@;  // lote maximo de um degrau (antes do multiplicador)
input int    InpSide       = @@SIDE@@;    // 0 = os dois lados  1 = so acima  2 = so abaixo
input group "=== cesta ==="
input double InpTP         = @@TP@@;      // alvo da cesta em US$ (antes do multiplicador)
input double InpSL         = @@SL@@;      // stop da cesta em US$ (0 = desligado)  <- recomendado ligado
input int    InpMaxMin     = @@MB@@;      // tempo maximo do ciclo em minutos (fecha tudo)
input int    InpRebar      = @@REBAR@@;   // minutos sem nenhuma ordem tocada -> apaga e recoloca
input int    InpCool       = @@COOL@@;    // minutos de pausa depois de fechar a cesta
input group "=== sinal (onde colocar a escada) ==="
input int    InpFam        = @@FAM@@;     // 0 sempre 1 esticado(EMA) 2 RSI 3 vela grande 4 compressao 5 horario
input int    InpEmaN       = @@EMAN@@;
input double InpK          = @@K@@;       // esticado: |preco-EMA| > K*ATR60 ; vela grande: faixa > K*ATR14
input int    InpRsiN       = @@RSIN@@;
input double InpRsiLo      = @@RSILO@@;
input double InpRsiHi      = @@RSIHI@@;
input double InpCompR      = @@COMPR@@;   // compressao: ATR14/ATR300 < R
input int    InpHora       = @@HORA@@;    // horario: minuto 0 desta hora (hora do servidor)
input int    InpAnc        = @@ANC@@;     // ancora: 0 fechamento  1 meio da vela  2 EMA60
input group "=== filtros ==="
input int    InpH0         = @@H0@@;
input int    InpH1         = @@H1@@;      // janela de horas [H0,H1)  (0 e 24 = o dia todo)
input int    InpVol        = @@VOL@@;     // 0 qualquer  1 so volatilidade alta  2 so baixa (ATR14/ATR300)
input int    InpReg        = @@REG@@;     // 0 qualquer  1 so mercado em ALTA  2 so em BAIXA  3 so LATERAL (inclinacao da EMA240)
input int    InpSexta      = @@SEXTA@@;   // 1 = nao abre ciclo na sexta depois das 18h
input int    InpSpreadF    = @@SPREADF@@; // 1 = so abre com spread < 0,3*ATR60

CTrade trade;
const int NB = 3200;
MqlRates rt[];
double gAtr14, gAtr60, gAtr300, gEmaN, gEma60, gRsi, gH, gL, gC, gO, gSwH, gSwL, gReg; datetime gBarT = 0, gLastBar = 0, gStart = 0, gPlaced = 0, gClosedAt = 0; bool gActive = false;
int dgBars = 0, dgSignal = 0, dgFilt = 0, dgPlaced = 0, dgTP = 0, dgSL = 0, dgTime = 0, dgReb = 0, dgNoMargin = 0, dgNoHist = 0, dgSpread = 0; datetime dgLast = 0;

int OnInit()
{
   if(!InpAllowReal && AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_REAL) { Print("FAB: conta REAL recusada (InpAllowReal=false)."); return INIT_FAILED; }
   trade.SetExpertMagicNumber(InpMagic); trade.SetDeviationInPoints(50); ArraySetAsSeries(rt, false);
   if(StringFind(_Symbol, "@@SIMB3@@") < 0) Print("FAB: aviso - este robo foi gerado para @@SIMB@@ e o grafico e ", _Symbol, ".");
   if(CountMine(true) + CountMine(false) > 0) { gActive = true; gStart = TimeCurrent(); gPlaced = gStart; Print("FAB: retomando ciclo existente (", CountMine(true), " posicoes, ", CountMine(false), " pendentes)."); }
   Print("FAB: pronto. Alvo da cesta US$", DoubleToString(InpTP * InpLotMult, 2), " | stop US$", DoubleToString(InpSL * InpLotMult, 2));
   return INIT_SUCCEEDED;
}

int CountMine(bool pos)
{
   int n = 0;
   if(pos) { for(int i = PositionsTotal() - 1; i >= 0; i--) { ulong t = PositionGetTicket(i); if(t > 0 && PositionGetString(POSITION_SYMBOL) == _Symbol && PositionGetInteger(POSITION_MAGIC) == InpMagic) n++; } }
   else { for(int i = OrdersTotal() - 1; i >= 0; i--) { ulong t = OrderGetTicket(i); if(t > 0 && OrderGetString(ORDER_SYMBOL) == _Symbol && OrderGetInteger(ORDER_MAGIC) == InpMagic) n++; } }
   return n;
}
double BasketProfit()
{
   double p = 0; for(int i = PositionsTotal() - 1; i >= 0; i--) { ulong t = PositionGetTicket(i); if(t > 0 && PositionGetString(POSITION_SYMBOL) == _Symbol && PositionGetInteger(POSITION_MAGIC) == InpMagic) p += PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP); }
   return p;
}
void DeletePendings()
{
   for(int i = OrdersTotal() - 1; i >= 0; i--) { ulong t = OrderGetTicket(i); if(t > 0 && OrderGetString(ORDER_SYMBOL) == _Symbol && OrderGetInteger(ORDER_MAGIC) == InpMagic) trade.OrderDelete(t); }
}
void CloseAll(string why)
{
   DeletePendings();
   for(int tries = 0; tries < 3; tries++)
   {
      for(int i = PositionsTotal() - 1; i >= 0; i--) { ulong t = PositionGetTicket(i); if(t > 0 && PositionGetString(POSITION_SYMBOL) == _Symbol && PositionGetInteger(POSITION_MAGIC) == InpMagic) trade.PositionClose(t); }
      if(CountMine(true) == 0) break; Sleep(300);
   }
   DeletePendings(); gActive = false; gClosedAt = TimeCurrent(); Print("FAB: cesta fechada (", why, ").");
}

//--- indicadores no mesmo formato do simulador (medias exponenciais, semente = 1o valor)
bool CalcInd()
{
   int got = CopyRates(_Symbol, PERIOD_M1, 0, NB, rt); if(got < 1500) { dgNoHist++; return false; }
   int s = got - 2;      // ultima vela FECHADA (a de indice got-1 ainda esta se formando)
   double atr14 = rt[0].high - rt[0].low, atr60 = atr14, atr300 = atr14, emaN = rt[0].close, ema60 = rt[0].close, au = 0, ad = 0;
   double aN = 2.0 / (InpEmaN + 1.0), a60 = 2.0 / 61.0, e240 = rt[0].close, e240p = rt[0].close, a240 = 2.0 / 241.0;
   for(int i = 1; i <= s; i++)
   {
      double hl = rt[i].high - rt[i].low, hc = MathAbs(rt[i].high - rt[i - 1].close), lc = MathAbs(rt[i].low - rt[i - 1].close), tr = MathMax(hl, MathMax(hc, lc));
      atr14 += (tr - atr14) / 14.0; atr60 += (tr - atr60) / 60.0; atr300 += (tr - atr300) / 300.0;
      emaN += aN * (rt[i].close - emaN); ema60 += a60 * (rt[i].close - ema60); e240 += a240 * (rt[i].close - e240); if(i == s - 60) e240p = e240;
      double d = rt[i].close - rt[i - 1].close; au += (MathMax(d, 0) - au) / InpRsiN; ad += (MathMax(-d, 0) - ad) / InpRsiN;
   }
   gAtr14 = atr14; gAtr60 = atr60; gAtr300 = atr300; gEmaN = emaN; gEma60 = ema60; gRsi = 100.0 - 100.0 / (1.0 + au / MathMax(ad, 1e-12));
   double slope = (e240 - e240p) / MathMax(atr60, 1e-12); gReg = 0; if(slope > 0.4 && rt[s].close > e240) gReg = 1; if(slope < -0.4 && rt[s].close < e240) gReg = 2; if(MathAbs(slope) < 0.25) gReg = 3;
   gSwH = rt[s].high; gSwL = rt[s].low; int w0 = MathMax(0, s - InpFw + 1); for(int i = w0; i <= s; i++) { if(rt[i].high > gSwH) gSwH = rt[i].high; if(rt[i].low < gSwL) gSwL = rt[i].low; }
   gH = rt[s].high; gL = rt[s].low; gC = rt[s].close; gO = rt[s].open; gBarT = rt[s].time; return true;
}
bool Sinal()
{
   switch(InpFam)
   {
      case 0: return true;
      case 1: return MathAbs(gC - gEmaN) > InpK * gAtr60;
      case 2: return gRsi < InpRsiLo || gRsi > InpRsiHi;
      case 3: return (gH - gL) > InpK * gAtr14;
      case 4: return gAtr14 / MathMax(gAtr300, 1e-12) < InpCompR;
      case 5: { MqlDateTime mt; TimeToStruct(gBarT, mt); return mt.hour == InpHora && mt.min == 0; }
   }
   return true;
}
bool Filtros()
{
   MqlDateTime mt; TimeToStruct(gBarT, mt);
   if(InpH0 != 0 || InpH1 != 24) { bool dentro = (InpH0 < InpH1) ? (mt.hour >= InpH0 && mt.hour < InpH1) : (mt.hour >= InpH0 || mt.hour < InpH1); if(!dentro) return false; }
   if(InpVol != 0) { double r = gAtr14 / MathMax(gAtr300, 1e-12); if(InpVol == 1 && !(r > 1)) return false; if(InpVol == 2 && !(r < 1)) return false; }
   if(InpReg != 0 && (int)gReg != InpReg) return false;
   if(InpSexta == 1 && mt.day_of_week == 5 && mt.hour >= 18) return false;
   if(InpSpreadF == 1) { double sp = (double)SymbolInfoInteger(_Symbol, SYMBOL_SPREAD) * _Point; if(!(sp < 0.3 * gAtr60)) { dgSpread++; return false; } }
   return true;
}
double NormVol(double v)
{
   double st = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP), mn = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN), mx = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(st <= 0) st = 0.01; v = MathFloor(v / st + 0.5) * st; if(v < mn) v = mn; if(v > mx) v = mx; return NormalizeDouble(v, 2);
}
void PlaceLadder()
{
   double anchor = (InpAnc == 0) ? gC : (InpAnc == 1 ? (gH + gL) / 2.0 : gEma60);
   double unit = (InpUnit == 0) ? _Point : gAtr60;
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK), bid = SymbolInfoDouble(_Symbol, SYMBOL_BID); double minst = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   double Hs = gSwH, Ls = gSwL, Rg = gSwH - gSwL, PH = 0, PL = 0, PC = 0, PP = 0; bool upsw = (gC - Ls) >= 0.5 * Rg;
   double FIB[6] = {0.236, 0.382, 0.5, 0.618, 0.786, 1.0}, EXT[6] = {0.272, 0.618, 1.0, 1.272, 1.618, 2.0};
   int nn = InpN; if(InpMode == 2 && nn > 6) nn = 6; if(InpMode == 3 && nn > 3) nn = 3;
   if(InpMode == 2 && !(Rg >= 2.0 * gAtr60)) { dgFilt++; return; }
   if(InpMode == 3) { PH = iHigh(_Symbol, PERIOD_D1, 1); PL = iLow(_Symbol, PERIOD_D1, 1); PC = iClose(_Symbol, PERIOD_D1, 1); PP = (PH + PL + PC) / 3.0; if(PH <= 0 || !((PH - PL) >= 2.0 * gAtr60)) { dgFilt++; return; } }
   double dist = 0, sumLots = 0; double lots[]; double dd[]; ArrayResize(lots, nn); ArrayResize(dd, nn);
   for(int k = 0; k < nn; k++)
   {
      double w = InpLot0 * (1.0 + k * InpLotInc) * MathPow(InpLotMul, k); w = MathFloor(w * 100.0 + 0.5) / 100.0; if(w < 0.01) w = 0.01; if(w > InpLotMax) w = InpLotMax;
      lots[k] = NormVol(w * InpLotMult); dd[k] = (k == 0) ? InpD1 : dd[k - 1] + InpDs * MathPow(InpGr, k - 1); sumLots += lots[k];
   }
   double mg = 0; if(OrderCalcMargin(ORDER_TYPE_BUY, _Symbol, sumLots, ask, mg) && mg > AccountInfoDouble(ACCOUNT_MARGIN_FREE) * 0.8) { dgNoMargin++; Print("FAB: margem livre insuficiente para a escada (", DoubleToString(mg, 2), "); ciclo nao aberto."); return; }
   int ok = 0;
   for(int k = 0; k < nn; k++)
      for(int q = 0; q < 2; q++)
      {
         bool up = (q == 0); if(InpSide == 1 && !up) continue; if(InpSide == 2 && up) continue;
         double lev;
         if(InpMode <= 1) lev = up ? anchor + dd[k] * unit : anchor - dd[k] * unit;
         else if(InpMode == 2) lev = up ? (upsw ? Hs + EXT[k] * Rg : Ls + FIB[k] * Rg) : (upsw ? Hs - FIB[k] * Rg : Ls - EXT[k] * Rg);
         else { double rg = PH - PL; if(up) lev = (k == 0) ? 2 * PP - PL : (k == 1 ? PP + rg : PH + 2 * (PP - PL)); else lev = (k == 0) ? 2 * PP - PH : (k == 1 ? PP - rg : PL - 2 * (PH - PP)); }
         lev = NormalizeDouble(lev, _Digits);
         if(up && !(lev > ask + MathMax(minst, 0) + _Point)) continue; if(!up && !(lev < bid - MathMax(minst, 0) - _Point)) continue;
         bool r;
         if(InpMode == 0) r = up ? trade.BuyStop(lots[k], lev, _Symbol, 0, 0, ORDER_TIME_GTC, 0, "AG") : trade.SellStop(lots[k], lev, _Symbol, 0, 0, ORDER_TIME_GTC, 0, "AG");
         else r = up ? trade.SellLimit(lots[k], lev, _Symbol, 0, 0, ORDER_TIME_GTC, 0, "AG") : trade.BuyLimit(lots[k], lev, _Symbol, 0, 0, ORDER_TIME_GTC, 0, "AG");
         if(r) ok++; else Print("FAB: ordem recusada (", trade.ResultRetcode(), " ", trade.ResultRetcodeDescription(), ") nivel ", DoubleToString(lev, _Digits));
      }
   if(ok > 0) { gActive = true; gStart = TimeCurrent(); gPlaced = gStart; dgPlaced++; Print("FAB: escada colocada: ", ok, " ordens, ancora ", DoubleToString(anchor, _Digits)); }
}
void DiagPrint()
{
   if(TimeCurrent() - dgLast < 86400) return; dgLast = TimeCurrent();
   Print("FAB-DIAG 24h: velas=", dgBars, " sinal=", dgSignal, " filtro_barrou=", dgFilt, " spread_barrou=", dgSpread, " escadas=", dgPlaced, " alvo=", dgTP, " stop=", dgSL, " tempo=", dgTime, " recolocou=", dgReb, " sem_margem=", dgNoMargin, " sem_historico=", dgNoHist);
   dgBars = dgSignal = dgFilt = dgPlaced = dgTP = dgSL = dgTime = dgReb = dgNoMargin = dgNoHist = dgSpread = 0;
}

void OnTick()
{
   DiagPrint();
   int np = CountMine(true), npend = CountMine(false);
   if(gActive || np > 0 || npend > 0)
   {
      if(np > 0)
      {
         double p = BasketProfit();
         if(p >= InpTP * InpLotMult) { dgTP++; CloseAll("alvo"); return; }
         if(InpSL > 0 && p <= -InpSL * InpLotMult) { dgSL++; CloseAll("stop da cesta"); return; }
      }
      if(TimeCurrent() - gStart >= InpMaxMin * 60) { dgTime++; CloseAll("tempo maximo"); return; }
      if(np == 0 && npend > 0 && TimeCurrent() - gPlaced >= InpRebar * 60) { dgReb++; DeletePendings(); gActive = false; gClosedAt = TimeCurrent(); Print("FAB: ninguem tocou: apagando e recolocando."); }
      if(np == 0 && npend == 0) { gActive = false; gClosedAt = TimeCurrent(); }
   }
   datetime bar = iTime(_Symbol, PERIOD_M1, 0); if(bar == gLastBar) return; gLastBar = bar; dgBars++;
   if(gActive || CountMine(true) > 0 || CountMine(false) > 0) return;
   if(gClosedAt > 0 && TimeCurrent() - gClosedAt < InpCool * 60) return;
   if(!CalcInd()) return;
   if(!Sinal()) return; dgSignal++;
   if(!Filtros()) { dgFilt++; return; }
   PlaceLadder();
}
'''

def gen(spec, rid, desc, esc=1):
    g = spec["lad"]; p = spec["p"]; f = spec["filt"]; fam = spec["fam"]
    d = {"NOME": f"Agenda_{spec['sim']}_{rid}", "DESC": desc.replace("\n", " "), "MAGIC": 8800000 + int(rid) % 99999, "ESC": max(1, int(esc)), "MODE": g["mode"], "N": g["N"], "UN": g["un"], "D1": g["d1"], "DS": g["ds"], "GR": g["gr"],
         "LOT0": g["lot0"], "LINC": g["linc"], "LMUL": g["lmul"], "LOTMAX": g["lotmax"], "SIDE": g.get("side", 0), "TP": g["tp"], "SL": g["sl"], "MB": g["mb"], "REBAR": min(int(g["rebar"]), 100000), "COOL": g["cool"],
         "FW": g.get("fw", 240), "REG": f.get("reg", 0), "FAM": FAM_ID[fam], "EMAN": p.get("n", 60) if fam == "esticado" else 60, "K": p.get("k", 2.0), "RSIN": p.get("n", 14) if fam == "rsi" else 14, "RSILO": p.get("lo", 30), "RSIHI": p.get("hi", 70), "COMPR": p.get("r", 0.7), "HORA": int(p.get("h", 8)),
         "ANC": spec["anc"], "H0": f.get("h0", 0), "H1": f.get("h1", 24), "VOL": f.get("vol", 0), "SEXTA": f.get("sexta", 0), "SPREADF": f.get("spread", 0), "SIMB": spec["sim"], "SIMB3": spec["sim"][:3]}
    out = EA
    for k, v in d.items(): out = out.replace("@@" + k + "@@", str(v))
    assert "@@" not in out, [x for x in out.split() if "@@" in x][:3]
    return out
