//+------------------------------------------------------------------+
//| GridAgendado_v2.mq5 — Grid agendado com REGIME + FIBONACCI       |
//| XAUUSD / EURUSD — MT5 Hedging — v2.0 (2026-12-20)                |
//| Regime (ADX/DI/EMA): ALTA | BAIXA | LATERAL | TRANSICAO(nao opera)|
//| Inicio de pregao: swing anterior vira a Fibonacci do dia.        |
//| Alvo US$ fecha a cesta inteira e apaga as pendentes.             |
//| VALIDACAO PENDENTE: Strategy Tester HFM ticks reais ano completo |
//+------------------------------------------------------------------+
#property copyright "Felipe — uso pessoal"
#property version   "2.00"
#property strict

#include <Trade\Trade.mqh>
#include <Trade\PositionInfo.mqh>
#include <Trade\OrderInfo.mqh>

enum ENUM_FORCAR_REGIME { REG_AUTO=0, REG_ALTA=1, REG_BAIXA=2, REG_LATERAL=3 };

//--- Cesta / risco (herdado da v1)
input string InpDistancias = "100,200,300,400,500";     // Distancias em pontos (modo SEM fibo)
input string InpLotes      = "0.01,0.02,0.03,0.04,0.05"; // Lote por nivel
input double InpAlvoLucroUSD   = 3.0;                   // Alvo da cesta (US$)
input double InpPerdaMaxUSD    = 15.0;                  // Stop da cesta (US$)
input int    InpExpiracaoMin   = 60;                    // Expiracao das pendentes (min, 0=GTC)
input int    InpCooldownSeg    = 60;                    // Pausa entre ciclos (s)
input int    InpMaxSpreadPontos= 60;                    // Spread maximo em pontos (0=ignora)
input int    InpHoraInicio     = 8;                     // Inicio do pregao (hora servidor)
input int    InpHoraFim        = 20;                    // Fim do pregao (hora servidor)
input long   InpMagic          = 20261220;              // Magic Number
input string InpComentario     = "GridAgendadoV2";
//--- Regime de mercado
input bool   InpUsarRegime     = true;                  // Ligar detector de regime (ADX/DI/EMA)
input ENUM_FORCAR_REGIME InpForcarRegime = REG_AUTO;    // AUTO ou forcar (p/ TESTE A/B no Tester)
input int    InpADXPeriodo     = 14;                    // ADX periodo
input double InpADXTendencia   = 25.0;                  // ADX >= : tendencia
input double InpADXLateral     = 20.0;                  // ADX < : lateral
input int    InpEMAPeriodo     = 50;                    // EMA de direcao
//--- Fibonacci no inicio do pregao
input bool   InpUsarFibo       = true;                  // Usar niveis de Fibonacci (senao usa distancias)
input string InpFiboNiveis     = "0.236,0.382,0.500,0.618,0.786"; // Niveis Fibo (1 lote por nivel, na ordem)
input int    InpFiboBarras     = 288;                   // Barras do swing de referencia (288 M5 = 24h)
input bool   InpSoNaJanelaPregao = true;                // Armar so na janela inicial do pregao
input int    InpJanelaPregaoHoras = 3;                  // Duracao da janela inicial (h)

CTrade trade; CPositionInfo pos; COrderInfo ord;
double g_dist[]; double g_lots[]; double g_fibo[];
datetime g_cooldownUntil = 0; datetime g_lastBar = 0;
int hADX, hEMA;

bool ParseList(string s, double &out[]) {
   string parts[]; int n = StringSplit(s, ',', parts);
   if(n<=0) return false;
   ArrayResize(out, n);
   for(int i=0;i<n;i++) out[i]=StringToDouble(parts[i]);
   return true;
}
bool IsMyPosition() { return pos.Symbol()==_Symbol && pos.Magic()==InpMagic; }
bool IsMyOrder()    { return ord.Symbol()==_Symbol && ord.Magic()==InpMagic; }
int CountMy(bool positions) {
   int c=0;
   if(positions){ for(int i=PositionsTotal()-1;i>=0;i--) if(pos.SelectByIndex(i)&&IsMyPosition()) c++; }
   else { for(int i=OrdersTotal()-1;i>=0;i--) if(ord.SelectByIndex(i)&&IsMyOrder()) c++; }
   return c;
}
double BasketProfit() {
   double p=0;
   for(int i=PositionsTotal()-1;i>=0;i--) if(pos.SelectByIndex(i)&&IsMyPosition()) p+=pos.Profit()+pos.Swap();
   return p;
}
void DeleteAllPending() {
   for(int i=OrdersTotal()-1;i>=0;i--) if(ord.SelectByIndex(i)&&IsMyOrder()) trade.OrderDelete(ord.Ticket());
}
void CloseAll() {
   for(int i=PositionsTotal()-1;i>=0;i--) if(pos.SelectByIndex(i)&&IsMyPosition()) trade.PositionClose(pos.Ticket());
   DeleteAllPending();
}
bool InSession() {
   MqlDateTime t; TimeToStruct(TimeTradeServer(), t);
   if(t.hour<InpHoraInicio || t.hour>=InpHoraFim) return false;
   if(InpSoNaJanelaPregao && t.hour>=InpHoraInicio+InpJanelaPregaoHoras) return false;
   return true;
}
double NormPrice(double p){ return NormalizeDouble(p, (int)SymbolInfoInteger(_Symbol,SYMBOL_DIGITS)); }
double NormLot(double v){
   double mn=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN), mx=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MAX),
          st=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP);
   v=MathFloor(v/st)*st; return NormalizeDouble(MathMax(mn,MathMin(mx,v)),2);
}
//--- Regime: 1=ALTA 2=BAIXA 3=LATERAL 0=TRANSICAO (nao opera)
int DetectRegime() {
   if(InpForcarRegime!=REG_AUTO) return (int)InpForcarRegime;
   if(!InpUsarRegime) return 3;
   double adx[1], dip[1], dim[1], ema[1];
   if(CopyBuffer(hADX,0,1,1,adx)<1||CopyBuffer(hADX,1,1,1,dip)<1||
      CopyBuffer(hADX,2,1,1,dim)<1||CopyBuffer(hEMA,0,1,1,ema)<1) return 0;
   double c1=iClose(_Symbol,PERIOD_CURRENT,1);
   if(adx[0]<InpADXLateral) return 3;                                   // LATERAL
   if(adx[0]>=InpADXTendencia && dip[0]>dim[0] && c1>ema[0]) return 1;  // ALTA
   if(adx[0]>=InpADXTendencia && dim[0]>dip[0] && c1<ema[0]) return 2;  // BAIXA
   return 0; // TRANSICAO 20-25 ou sinais mistos: nao arma
}
bool SwingLevels(double &hi, double &lo) {
   int ih=iHighest(_Symbol,PERIOD_CURRENT,MODE_HIGH,InpFiboBarras,1);
   int il=iLowest (_Symbol,PERIOD_CURRENT,MODE_LOW, InpFiboBarras,1);
   if(ih<0||il<0) return false;
   hi=iHigh(_Symbol,PERIOD_CURRENT,ih); lo=iLow(_Symbol,PERIOD_CURRENT,il);
   return (hi>lo);
}
void PlacePending(bool isBuy, double price, double lot, datetime exp, ENUM_ORDER_TYPE_TIME tt) {
   trade.SetExpertMagicNumber(InpMagic);
   bool ok = isBuy ? trade.BuyLimit(lot,NormPrice(price),_Symbol,0,0,tt,exp,InpComentario)
                   : trade.SellLimit(lot,NormPrice(price),_Symbol,0,0,tt,exp,InpComentario);
   if(!ok) Print("Ordem rejeitada retcode=",trade.ResultRetcode()," preco=",DoubleToString(price,_Digits));
}
void PlaceGrid() {
   int regime = DetectRegime();
   if(regime==0){ Print("Regime TRANSICAO — nao arma neste ciclo."); return; }
   double ask=SymbolInfoDouble(_Symbol,SYMBOL_ASK), bid=SymbolInfoDouble(_Symbol,SYMBOL_BID);
   double pt=SymbolInfoDouble(_Symbol,SYMBOL_POINT);
   long stopsLvl=SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL);
   double minDist=(stopsLvl+1)*pt;
   datetime exp = InpExpiracaoMin>0 ? TimeTradeServer()+InpExpiracaoMin*60 : 0;
   ENUM_ORDER_TYPE_TIME tt = InpExpiracaoMin>0 ? ORDER_TIME_SPECIFIED : ORDER_TIME_GTC;
   string rname = regime==1?"ALTA":(regime==2?"BAIXA":"LATERAL");

   if(InpUsarFibo) {
      double hi, lo;
      if(!SwingLevels(hi,lo)){ Print("Swing invalido — nao arma."); return; }
      double range=hi-lo;
      int n=MathMin(ArraySize(g_fibo), ArraySize(g_lots));
      Print("ARMOU regime=",rname," swing High=",DoubleToString(hi,_Digits)," Low=",DoubleToString(lo,_Digits));
      for(int i=0;i<n;i++){
         double f=g_fibo[i]; double lot=NormLot(g_lots[i]);
         if(regime==1){ // ALTA: compra o retrocesso (pullback) nos Fibo abaixo da maxima
            double p=hi-range*f; if(p<ask-minDist) PlacePending(true, p, lot, exp, tt);
         } else if(regime==2){ // BAIXA: vende o retrocesso (repique) nos Fibo acima da minima
            double p=lo+range*f; if(p>bid+minDist) PlacePending(false, p, lot, exp, tt);
         } else { // LATERAL: compra na zona baixa do range e vende na zona alta
            double pb=lo+range*(1.0-f); if(pb<ask-minDist) PlacePending(true,  pb, lot, exp, tt);
            double ps=lo+range*f;       if(ps>bid+minDist) PlacePending(false, ps, lot, exp, tt);
         }
      }
   } else {
      int n=MathMin(ArraySize(g_dist), ArraySize(g_lots));
      Print("ARMOU (sem fibo) regime=",rname);
      for(int i=0;i<n;i++){
         double d=MathMax(g_dist[i],(double)stopsLvl+1)*pt; double lot=NormLot(g_lots[i]);
         if(regime==1 || regime==3) PlacePending(true,  bid-d, lot, exp, tt); // Buy Limit abaixo
         if(regime==2 || regime==3) PlacePending(false, ask+d, lot, exp, tt); // Sell Limit acima
      }
   }
}
int OnInit() {
   if(AccountInfoInteger(ACCOUNT_MARGIN_MODE)!=ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
      Print("AVISO: conta nao e hedging — a cesta se funde em netting.");
   if(!ParseList(InpDistancias,g_dist)||!ParseList(InpLotes,g_lots)||!ParseList(InpFiboNiveis,g_fibo))
      return INIT_PARAMETERS_INCORRECT;
   hADX=iADX(_Symbol,PERIOD_CURRENT,InpADXPeriodo);
   hEMA=iMA(_Symbol,PERIOD_CURRENT,InpEMAPeriodo,0,MODE_EMA,PRICE_CLOSE);
   return INIT_SUCCEEDED;
}
void OnTick() {
   if(CountMy(true)>0){
      double p=BasketProfit();
      if(p>=InpAlvoLucroUSD || p<=-InpPerdaMaxUSD){
         CloseAll(); g_cooldownUntil=TimeCurrent()+InpCooldownSeg;
         Print("Cesta fechada. Resultado do ciclo: ", DoubleToString(p,2));
      }
      return;
   }
   if(CountMy(false)>0) return;
   if(TimeCurrent()<g_cooldownUntil) return;
   if(!InSession()) return;
   if(InpMaxSpreadPontos>0 && SymbolInfoInteger(_Symbol,SYMBOL_SPREAD)>InpMaxSpreadPontos) return;
   datetime bar=iTime(_Symbol,PERIOD_CURRENT,0);
   if(bar==g_lastBar) return;
   g_lastBar=bar;
   PlaceGrid();
}
void OnDeinit(const int reason){ IndicatorRelease(hADX); IndicatorRelease(hEMA); }
