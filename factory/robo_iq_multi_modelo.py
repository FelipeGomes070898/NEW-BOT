"""ROBÔ MULTI-ÂNGULO - EURUSD 1 minuto (opções binárias, expiração = próxima vela)  - gerado pela Fábrica
Vários 'analistas' (sequência de velas, formato, momentum, reversão, volatilidade, horário, contexto) olham o histórico e votam.
Formato do aviso:  ALTA, BAIXA, ALTA, ALTA = COMPRA   (as 4 últimas velas e a previsão para a PRÓXIMA)
COMO USAR NO PC (Windows):  1) pip install MetaTrader5 pandas numpy scikit-learn joblib   2) deixe os 3 arquivos na mesma pasta:
   robo_iq_multi.py, modelo_iq.joblib, velas_feat.py   3) abra o MetaTrader 5 (conta demo, EURUSD)   4) python robo_iq_multi.py mt5
TESTE NO HISTÓRICO:  python robo_iq_multi.py arquivo.csv   (CSV datetime,open,high,low,close)
Ele só AVISA e confere sozinho se acertou (robo_iq_multi_log.csv). Não manda ordem e não usa sua senha da IQ Option: você entra manualmente, em DEMO.
Sem garantia de lucro. OTC é preço sintético: o estudo foi no forex aberto."""
import sys, os, time, csv, datetime as dt
import numpy as np, pandas as pd, joblib
AQUI = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, AQUI)
import velas_feat as VF
M = joblib.load(os.path.join(AQUI, "modelo_iq.joblib")); PAYOUT = __PAYOUT__; EQ = 1 / (1 + PAYOUT)
LOG = os.path.join(AQUI, "robo_iq_multi_log.csv")
if not M.get("passou"): print("⚠ ATENÇÃO: este modelo NÃO passou no teste final (holdout). Os avisos abaixo são só para estudo/teste em demo, sem vantagem comprovada.\n")

def prever(d):
    """d: velas fechadas (>= 300). Retorna (acao, confianca, concordam, lista_ultimas) ou None"""
    X, G, cor = VF.features(d); ok = VF.mascara_valida(d, X)
    if not ok[-1]: return None
    x = X.iloc[[-1]]; P = {g: float(m.predict_proba(x[cols].to_numpy())[0, 1]) for g, (cols, m) in M["ms"].items()}
    pa = P["todos"]; tc, k = M["tc"], M["k"]
    if tc is None: return None
    alta = [g for g in M["grupos"] if P[g] > 0.505]; baixa = [g for g in M["grupos"] if P[g] < 0.495]
    ult = ["ALTA" if v else "BAIXA" for v in cor.to_numpy()[-4:]]
    if pa >= 0.5 + tc and len(alta) >= k: return "COMPRA", pa, alta, ult
    if pa <= 0.5 - tc and len(baixa) >= k: return "VENDA", 1 - pa, baixa, ult
    return None

import gale_plano as GP
GALES = 2          # 0 = sem gale | 1 | 2  (perdeu: repete a MESMA direção na vela seguinte com valor maior)
MODO_GALE = "dobra"      # "dobra": 1, 2, 4  |  "recuperar": cada gale repõe todas as perdas e ainda lucra 1
BASE = 1.0         # valor da 1ª entrada (o aviso mostra tudo em múltiplos dele)
CICLOS_SESSAO = 0   # 0 = sem sessão | N: encerra a sessão depois de N ciclos
STOP_WIN = 0        # 0 = desligado | N: encerra a sessão com N ciclos ganhos
STOP_LOSS = 0       # 0 = desligado | N: encerra a sessão com N ciclos perdidos (perdeu o gale 2)
PAUSA_VELAS = 0     # velas de descanso entre uma sessão e outra
BANCA = 0.0         # 0 = ignora | valor da sua banca: o robô para se não cobrir um ciclo completo
def novo_placar(): return GP.Placar(PAYOUT, GALES, MODO_GALE, BASE, LOG, CICLOS_SESSAO, STOP_WIN, STOP_LOSS, PAUSA_VELAS, BANCA)

def avisa(d, pl, hora=""):
    pl.fecha(d["open"].iloc[-1], d["close"].iloc[-1])
    if not pl.livre(): return
    r = prever(d)
    if r: pl.abrir(r[0], f"{hora} {', '.join(r[3])} = {r[0]}  (confiança {r[1]*100:.0f}% | {len(r[2])} de {len(M['grupos'])} ângulos concordam: {', '.join(r[2])}) expira em 1 min")

def de_csv(caminho):
    d = VF.carregar_csv(caminho); pl = novo_placar(); n = len(d)
    ini = max(300, n - 3000)       # reprocessa as últimas 3 mil velas (mais rápido)
    for i in range(ini, n, 1):
        avisa(d.iloc[max(0, i - 1500):i + 1].reset_index(drop=True), pl)
    if pl.ciclos: print(f"\nTESTE NO HISTÓRICO (gales={GALES}): {pl.resumo()} | acerto por entrada {pl.acertos}/{pl.entradas} = {pl.acertos/max(pl.entradas,1)*100:.2f}% (equilíbrio {EQ*100:.2f}%)")

def de_mt5(simbolo="EURUSD"):
    import MetaTrader5 as mt5
    if not mt5.initialize(): sys.exit("abra o MetaTrader 5 e tente de novo")
    mt5.symbol_select(simbolo, True); ultimo = None; pl = novo_placar(); print(f"Robô ligado em {simbolo} M1. Ctrl+C para parar.")
    while True:
        r = mt5.copy_rates_from_pos(simbolo, mt5.TIMEFRAME_M1, 1, 2500)      # velas FECHADAS
        if r is not None and len(r) > 400 and r[-1]["time"] != ultimo:
            ultimo = r[-1]["time"]; d = pd.DataFrame(r); d["datetime"] = pd.to_datetime(d["time"], unit="s"); avisa(d[["datetime", "open", "high", "low", "close"]], pl, dt.datetime.now().strftime("%H:%M:%S"))
        time.sleep(1)

if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else "mt5"
    de_mt5() if a == "mt5" else de_csv(a)
