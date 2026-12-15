//+------------------------------------------------------------------+
//| ExportTicks.mq5 - exporta ticks REAIS (bid/ask) do terminal HFM  |
//| Coloque em MQL5/Scripts, compile (F7) e arraste ao grafico XAUUSD|
//| O terminal so exporta o que a corretora entrega: confira o       |
//| relatorio final para ver o primeiro tick realmente disponivel.   |
//| time_msc sai em HORA DO SERVIDOR; o Python converte para UTC.    |
//+------------------------------------------------------------------+
#property script_show_inputs
input datetime InpFrom = D'2021.01.01 00:00';
input datetime InpTo   = D'2026.01.01 00:00';
input string   InpFile = "HFM_XAUUSD_ticks.csv";   // sai em MQL5/Files

void OnStart()
{
   int h = FileOpen(InpFile, FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
   if(h == INVALID_HANDLE) { Print("Erro ao abrir arquivo: ", GetLastError()); return; }
   FileWrite(h, "time_msc", "bid", "ask", "flags");
   long total = 0;
   long first_msc = 0, last_msc = 0;
   for(datetime d = InpFrom; d < InpTo; d += 86400)
   {
      MqlTick ticks[];
      ulong a = (ulong)d * 1000;
      ulong b = (ulong)(d + 86400) * 1000 - 1;
      int n = CopyTicksRange(_Symbol, ticks, COPY_TICKS_INFO, a, b);
      if(n <= 0) continue;
      for(int i = 0; i < n; i++)
      {
         if(ticks[i].bid <= 0 || ticks[i].ask <= 0) continue;
         FileWrite(h, (long)ticks[i].time_msc,
                   DoubleToString(ticks[i].bid, _Digits),
                   DoubleToString(ticks[i].ask, _Digits),
                   (int)ticks[i].flags);
         if(first_msc == 0) first_msc = (long)ticks[i].time_msc;
         last_msc = (long)ticks[i].time_msc;
         total++;
      }
   }
   FileClose(h);
   PrintFormat("Exportados %I64d ticks. Primeiro=%s Ultimo=%s",
               total, TimeToString((datetime)(first_msc/1000)), TimeToString((datetime)(last_msc/1000)));
}
