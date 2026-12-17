//+------------------------------------------------------------------+
//| ExportarM1.mq5 - exporta velas M1 do simbolo do grafico para CSV |
//| Formato igual ao XAUUSD_M1.csv da fabrica:                       |
//| datetime,open,high,low,close,tickvol,spread                      |
//| Uso: arraste este script para o grafico de CADA par (EURUSD...), |
//| espere terminar e pegue o arquivo em MQL5/Files (Arquivo ->      |
//| Abrir pasta de dados). Antes, no grafico M1 aperte Home ate      |
//| carregar todo o historico (ou Ferramentas > Centro de Historico).|
//+------------------------------------------------------------------+
#property script_show_inputs
input int InpAnos = 4;   // quantos anos de historico exportar
void OnStart()
{
   string sym = _Symbol;
   datetime fim = TimeCurrent(), ini = fim - (datetime)InpAnos * 365 * 86400;
   MqlRates r[];
   int n = CopyRates(sym, PERIOD_M1, ini, fim, r);
   if(n <= 0) { Print("Sem dados M1 para ", sym, ". Abra o grafico M1 e role para o passado (Home)."); return; }
   string nome = sym + "_M1.csv";
   int h = FileOpen(nome, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(h == INVALID_HANDLE) { Print("Nao abriu ", nome); return; }
   FileWrite(h, "datetime", "open", "high", "low", "close", "tickvol", "spread");
   int dg = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   for(int i = 0; i < n; i++)
      FileWrite(h, TimeToString(r[i].time, TIME_DATE | TIME_MINUTES), DoubleToString(r[i].open, dg), DoubleToString(r[i].high, dg),
                DoubleToString(r[i].low, dg), DoubleToString(r[i].close, dg), (string)r[i].tick_volume, (string)r[i].spread);
   FileClose(h);
   PrintFormat("%s: %d velas M1 exportadas para MQL5/Files/%s | digitos=%d ponto=%g contrato=%g lote_min=%g", sym, n, nome, dg, SymbolInfoDouble(sym, SYMBOL_POINT), SymbolInfoDouble(sym, SYMBOL_TRADE_CONTRACT_SIZE), SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN));
}
