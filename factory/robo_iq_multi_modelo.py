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

class Placar:
    def __init__(s): s.n = s.w = 0; s.pend = None
    def fecha(s, o, c):
        if s.pend:
            real = "COMPRA" if c > o else "VENDA"; ok = (real == s.pend); s.n += 1; s.w += ok
            with open(LOG, "a", newline="") as f: csv.writer(f).writerow([dt.datetime.now().isoformat(timespec="seconds"), s.pend, "ALTA" if c > o else "BAIXA", "ACERTOU" if ok else "ERROU", PAYOUT if ok else -1.0])
            print(f"   resultado: {'ACERTOU' if ok else 'ERROU'} | placar {s.w}/{s.n} = {s.w/s.n*100:.1f}% (equilíbrio {EQ*100:.1f}%)")
        s.pend = None

def avisa(d, pl, hora=""):
    pl.fecha(d["open"].iloc[-1], d["close"].iloc[-1]); r = prever(d)
    if r:
        pl.pend = r[0]; print(f"{hora} {', '.join(r[3])} = {r[0]}  (confiança {r[1]*100:.0f}% | {len(r[2])} de {len(M['grupos'])} ângulos concordam: {', '.join(r[2])}) expira em 1 min")

def de_csv(caminho):
    d = VF.carregar_csv(caminho); pl = Placar(); n = len(d)
    ini = max(300, n - 20000)       # reprocessa as últimas 20 mil velas (mais rápido)
    for i in range(ini, n, 1):
        avisa(d.iloc[max(0, i - 1500):i + 1].reset_index(drop=True), pl)
    if pl.n: print(f"\nTESTE NO HISTÓRICO: {pl.w}/{pl.n} = {pl.w/pl.n*100:.2f}% | equilíbrio {EQ*100:.2f}%")

def de_mt5(simbolo="EURUSD"):
    import MetaTrader5 as mt5
    if not mt5.initialize(): sys.exit("abra o MetaTrader 5 e tente de novo")
    mt5.symbol_select(simbolo, True); ultimo = None; pl = Placar(); print(f"Robô ligado em {simbolo} M1. Ctrl+C para parar.")
    while True:
        r = mt5.copy_rates_from_pos(simbolo, mt5.TIMEFRAME_M1, 1, 2500)      # velas FECHADAS
        if r is not None and len(r) > 400 and r[-1]["time"] != ultimo:
            ultimo = r[-1]["time"]; d = pd.DataFrame(r); d["datetime"] = pd.to_datetime(d["time"], unit="s"); avisa(d[["datetime", "open", "high", "low", "close"]], pl, dt.datetime.now().strftime("%H:%M:%S"))
        time.sleep(1)

if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else "mt5"
    de_mt5() if a == "mt5" else de_csv(a)
