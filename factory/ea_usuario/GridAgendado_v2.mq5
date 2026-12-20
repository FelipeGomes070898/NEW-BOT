//+------------------------------------------------------------------+
//| GridAgendado_v2.mq5 — Grid agendado com REGIME + FIBONACCI       |
//| XAUUSD / EURUSD — MT5 Hedging — v2.0 (2026-12-20)                |
//| Regime (ADX/DI/EMA): ALTA | BAIXA | LATERAL | TRANSICAO(nao opera)|
//| Inicio de pregao: swing anterior vira a Fibonacci do dia.        |
//| Alvo US$ fecha a cesta inteira e apaga as pendentes.             |
//| VALIDACAO PENDENTE: Strategy Tester HFM ticks reais ano completo |
//+------------------------------------------------------------------+
#property copyright "Felipe — uso pessoal"
#property version   "2.13"
#property strict

#include <Trade\Trade.mqh>
#include <Trade\PositionInfo.mqh>
#include <Trade\OrderInfo.mqh>

enum ENUM_FORCAR_REGIME { REG_AUTO=0, REG_ALTA=1, REG_BAIXA=2, REG_LATERAL=3 };
enum ENUM_LADOS { LADOS_AMBOS=0, LADOS_SO_COMPRA=1, LADOS_SO_VENDA=2 };

//--- Cesta / risco (herdado da v1)
input string InpDistancias = "100,200,300,400,500";     // Distancias em pontos (modo SEM fibo)
input string InpLotes      = "0.01,0.02,0.03,0.04,0.05"; // Lote por nivel
input double InpAlvoLucroUSD   = 3.0;                   // Alvo da cesta (US$)
input double InpPerdaMaxUSD    = 15.0;                  // Stop da cesta (US$)
input int    InpExpiracaoMin   = 0;                     // Expiracao das pendentes (min; 0 = linhas ficam ate o fim do pregao/HoraFim)
input int    InpCooldownSeg    = 60;                    // Pausa entre ciclos (s)
input int    InpMaxSpreadPontos= 60;                    // Spread maximo em pontos (0=ignora)
input int    InpHoraInicio     = 8;                     // Inicio do pregao (hora servidor)
input int    InpHoraFim        = 20;                    // Fim do pregao (hora servidor)
input long   InpMagic          = 20261220;              // Magic Number
input string InpComentario     = "GridAgendadoV2";
input int    InpDesvioPontos   = 30;                    // Desvio max. ao fechar a mercado (pontos)
input bool   InpFecharNoFimPregao = false;              // Fechar TUDO ao fim do pregao (HoraFim)? padrao: nao, espera alvo/stop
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
input ENUM_LADOS InpLados = LADOS_AMBOS;                // REGRA DO FELIPE: AMBOS = Buy Limit embaixo + Sell Limit em cima, sempre

CTrade trade; CPositionInfo pos; COrderInfo ord;
double g_dist[]; double g_lots[]; double g_fibo[];
datetime g_cooldownUntil = 0; datetime g_lastBar = 0;
bool g_fechando = false; string g_motivoFecho = ""; // TRAVA de fechamento: bateu alvo/stop -> fecha TUDO ate zerar
ulong g_commIds[]; double g_commVals[]; // cache da comissao de abertura por posicao (evita ler historico a cada tick)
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
// Comissao ja cobrada na abertura da posicao (deal de entrada no historico).
// POSITION_PROFIT nao inclui comissao nem swap: sem isto o "US$ 3" seria bruto.
double OpenCommission(ulong positionId) {
   for(int i=0;i<ArraySize(g_commIds);i++) if(g_commIds[i]==positionId) return g_commVals[i];
   double comm=0;
   if(HistorySelectByPosition(positionId)) {
      for(int i=HistoryDealsTotal()-1;i>=0;i--) {
         ulong tk=HistoryDealGetTicket(i); if(tk==0) continue;
         if((ENUM_DEAL_ENTRY)HistoryDealGetInteger(tk,DEAL_ENTRY)==DEAL_ENTRY_IN)
            comm+=HistoryDealGetDouble(tk,DEAL_COMMISSION)+HistoryDealGetDouble(tk,DEAL_FEE);
      }
   }
   int n=ArraySize(g_commIds); ArrayResize(g_commIds,n+1); ArrayResize(g_commVals,n+1);
   g_commIds[n]=positionId; g_commVals[n]=comm;
   return comm;
}
double BasketProfit() {
   // LIQUIDO estimado: lucro + swap + comissao de abertura + reserva igual p/ a
   // comissao de fechamento (se o broker cobra round-turn na abertura, a reserva
   // so faz o alvo ser atingido um pouco depois — nunca abaixo dos US$ 3 liquidos).
   double p=0;
   for(int i=PositionsTotal()-1;i>=0;i--) if(pos.SelectByIndex(i)&&IsMyPosition()) {
      double comm=OpenCommission(pos.Identifier());
      p+=pos.Profit()+pos.Swap()+comm+MathMin(comm,0.0);
   }
   return p;
}
void DeleteAllPending() {
   for(int i=OrdersTotal()-1;i>=0;i--) if(ord.SelectByIndex(i)&&IsMyOrder()) {
      ulong tk=ord.Ticket();
      if(!trade.OrderDelete(tk)) Print("Falha ao apagar pendente ",tk," retcode=",trade.ResultRetcode());
   }
}
void CloseAll() {
   DeleteAllPending(); // 1o as pendentes: nenhuma ordem nova pode acionar durante o fechamento
   for(int i=PositionsTotal()-1;i>=0;i--) if(pos.SelectByIndex(i)&&IsMyPosition()) {
      ulong tk=pos.Ticket();
      if(!trade.PositionClose(tk)) Print("Falha ao fechar posicao ",tk," retcode=",trade.ResultRetcode()," — a trava retenta");
   }
   DeleteAllPending(); // 2a varredura: apaga qualquer pendente que tenha sobrado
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
   // REGRA DO FELIPE (2026-12-20): posiciona nos DOIS lados, sempre.
   // Nivel de Fibo ACIMA do preco atual = Sell Limit (pega em cima, retrocede p/ baixo).
   // Nivel de Fibo ABAIXO do preco atual = Buy Limit (pega embaixo, retrocede p/ cima).
   // Qualquer lado que acionar, se a cesta bater +US$ 3 liquidos, fecha TUDO.
   // O regime (ADX) agora e so REGISTRO no log p/ a analise dos testes — nao bloqueia
   // lado nenhum. InpLados=AMBOS e o padrao; SO_COMPRA/SO_VENDA existem so p/ teste A/B.
   int regime = DetectRegime();
   double ask=SymbolInfoDouble(_Symbol,SYMBOL_ASK), bid=SymbolInfoDouble(_Symbol,SYMBOL_BID);
   double pt=SymbolInfoDouble(_Symbol,SYMBOL_POINT);
   long stopsLvl=SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL);
   double minDist=(stopsLvl+1)*pt;
   // Linhas do grafico do Felipe: as pendentes ficam posicionadas o pregao inteiro,
   // esperando o preco chegar na 1a, na 2a linha... Expiracao padrao = HoraFim de hoje.
   datetime exp; ENUM_ORDER_TYPE_TIME tt;
   long emode = SymbolInfoInteger(_Symbol,SYMBOL_EXPIRATION_MODE);
   if(InpExpiracaoMin>0){ exp=TimeTradeServer()+InpExpiracaoMin*60; tt=ORDER_TIME_SPECIFIED; }
   else if((emode & 4)==4){
      MqlDateTime ts; TimeToStruct(TimeTradeServer(),ts); ts.hour=InpHoraFim; ts.min=0; ts.sec=0;
      exp=StructToTime(ts); if(exp<=TimeTradeServer()) exp+=86400; tt=ORDER_TIME_SPECIFIED;
   } else { exp=0; tt=ORDER_TIME_GTC; } // broker sem expiracao especificada: GTC (a trava/fim de pregao limpa)
   string rname = regime==1?"ALTA":(regime==2?"BAIXA":(regime==3?"LATERAL":"TRANSICAO"));
   bool querCompra = (InpLados!=LADOS_SO_VENDA);
   bool querVenda  = (InpLados!=LADOS_SO_COMPRA);
   int nLots = ArraySize(g_lots);

   if(InpUsarFibo) {
      double hi, lo;
      if(!SwingLevels(hi,lo)){ Print("Swing invalido — nao arma."); return; }
      double range=hi-lo;
      // Uniao dos niveis Fibo medidos dos dois extremos (sem duplicar)
      double lv[]; int nl=0;
      for(int i=0;i<ArraySize(g_fibo);i++){
         double cand[2]; cand[0]=hi-range*g_fibo[i]; cand[1]=lo+range*g_fibo[i];
         for(int k=0;k<2;k++){
            bool dup=false;
            for(int j=0;j<nl;j++) if(MathAbs(lv[j]-cand[k])<pt*0.6) dup=true;
            if(!dup){ ArrayResize(lv,nl+1); lv[nl]=cand[k]; nl++; }
         }
      }
      // Separa por lado em relacao ao preco atual e ordena do mais perto p/ o mais longe
      double buys[], sells[]; int nb=0, ns=0;
      for(int i=0;i<nl;i++){
         if(lv[i]<ask-minDist){ ArrayResize(buys,nb+1); buys[nb]=lv[i]; nb++; }
         else if(lv[i]>bid+minDist){ ArrayResize(sells,ns+1); sells[ns]=lv[i]; ns++; }
      }
      for(int i=0;i<nb;i++) for(int j=i+1;j<nb;j++) if(buys[j]>buys[i]){ double t=buys[i]; buys[i]=buys[j]; buys[j]=t; }
      for(int i=0;i<ns;i++) for(int j=i+1;j<ns;j++) if(sells[j]<sells[i]){ double t=sells[i]; sells[i]=sells[j]; sells[j]=t; }
      Print("ARMOU DOIS LADOS regime(info)=",rname," swing High=",DoubleToString(hi,_Digits),
            " Low=",DoubleToString(lo,_Digits)," buys=",nb," sells=",ns);
      if(querCompra) for(int i=0;i<MathMin(nb,nLots);i++) PlacePending(true,  buys[i],  NormLot(g_lots[i]), exp, tt);
      if(querVenda)  for(int i=0;i<MathMin(ns,nLots);i++) PlacePending(false, sells[i], NormLot(g_lots[i]), exp, tt);
   } else {
      int n=MathMin(ArraySize(g_dist), nLots);
      Print("ARMOU DOIS LADOS (sem fibo) regime(info)=",rname);
      for(int i=0;i<n;i++){
         double d=MathMax(g_dist[i],(double)stopsLvl+1)*pt; double lot=NormLot(g_lots[i]);
         if(querCompra) PlacePending(true,  bid-d, lot, exp, tt); // Buy Limit abaixo
         if(querVenda)  PlacePending(false, ask+d, lot, exp, tt); // Sell Limit acima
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
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpDesvioPontos);   // sem isto, desvio 0 = requote no ouro rapido
   trade.SetTypeFillingBySymbol(_Symbol);         // filling do broker p/ este simbolo (evita retcode 10030 ao fechar)
   trade.SetAsyncMode(false);
   if(!MQLInfoInteger(MQL_TESTER)) EventSetTimer(1); // live: retenta fechar mesmo sem tick (no Tester o tick e denso e o timer so pesaria)
   return INIT_SUCCEEDED;
}
// Retorna true se a cesta esta aberta/fechando (nada de armar grid novo).
bool CheckBasket() {
   // TRAVA DE FECHAMENTO: bateu o alvo (US$ 3 liquidos) ou o stop -> fecha TUDO ate
   // zerar, mesmo se o preco voltar no meio. Sem excecao e sem posicao parcial.
   if(g_fechando){
      CloseAll();
      if(CountMy(true)==0 && CountMy(false)==0){
         g_fechando=false; g_cooldownUntil=TimeCurrent()+InpCooldownSeg;
         Print("Cesta TOTALMENTE fechada. Motivo: ", g_motivoFecho);
      }
      return true;
   }
   if(CountMy(true)>0){
      double p=BasketProfit(); // soma LIQUIDA de TODAS as posicoes abertas do EA neste simbolo
      MqlDateTime t; TimeToStruct(TimeTradeServer(), t);
      bool fimPregao = InpFecharNoFimPregao && (t.hour>=InpHoraFim || t.hour<InpHoraInicio);
      if(p>=InpAlvoLucroUSD){
         g_fechando=true; g_motivoFecho="ALVO atingido: cesta liquida >= US$ "+DoubleToString(InpAlvoLucroUSD,2)+" (estava "+DoubleToString(p,2)+")";
         CloseAll();
      } else if(p<=-InpPerdaMaxUSD){
         g_fechando=true; g_motivoFecho="STOP da cesta: <= -US$ "+DoubleToString(InpPerdaMaxUSD,2)+" (estava "+DoubleToString(p,2)+")";
         CloseAll();
      } else if(fimPregao){
         g_fechando=true; g_motivoFecho="FIM DO PREGAO (InpFecharNoFimPregao) — cesta estava US$ "+DoubleToString(p,2);
         CloseAll();
      }
      return true;
   }
   // Sem posicao aberta, mas com pendentes fora do pregao: apaga se a opcao estiver ligada.
   if(InpFecharNoFimPregao && CountMy(false)>0) {
      MqlDateTime t; TimeToStruct(TimeTradeServer(), t);
      if(t.hour>=InpHoraFim || t.hour<InpHoraInicio) DeleteAllPending();
   }
   return false;
}
void OnTimer(){ CheckBasket(); } // 1s: fecha/retenta mesmo sem tick novo
void OnTick() {
   if(CheckBasket()) return;
   if(CountMy(false)>0) return;
   if(TimeCurrent()<g_cooldownUntil) return;
   if(!InSession()) return;
   if(InpMaxSpreadPontos>0 && SymbolInfoInteger(_Symbol,SYMBOL_SPREAD)>InpMaxSpreadPontos) return;
   datetime bar=iTime(_Symbol,PERIOD_CURRENT,0);
   if(bar==g_lastBar) return;
   g_lastBar=bar;
   PlaceGrid();
}
void OnDeinit(const int reason){ EventKillTimer(); IndicatorRelease(hADX); IndicatorRelease(hEMA); }
