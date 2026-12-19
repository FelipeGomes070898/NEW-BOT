"""ROBÔ DE REGRAS - EURUSD 1 minuto (opções binárias, expira na próxima vela) - gerado pela Fábrica de Regras
Cada regra junta condições de ângulos diferentes (sequência de velas, RSI, horário, contexto...) e foi testada em milhares de combinações.
Aviso no formato:  ALTA, BAIXA, ALTA, ALTA = COMPRA   (as 4 últimas velas; a previsão é da PRÓXIMA)
PC (Windows): 1) pip install MetaTrader5 pandas numpy   2) deixe robo_iq_regras.py, regras_iq.json e velas_feat.py na mesma pasta
              3) abra o MetaTrader 5 (conta demo, EURUSD)   4) python robo_iq_regras.py mt5      (teste em arquivo: python robo_iq_regras.py arquivo.csv)
Só AVISA e confere o placar (robo_iq_regras_log.csv). Não manda ordem e não usa sua senha da IQ Option. Sem garantia de lucro; use DEMO."""
import sys, os, json, time, csv, datetime as dt
import numpy as np, pandas as pd
AQUI = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, AQUI)
import velas_feat as VF
J = json.load(open(os.path.join(AQUI, "regras_iq.json"), encoding="utf-8")); REGRAS = J["regras"]; PAYOUT = __PAYOUT__; EQ = 1 / (1 + PAYOUT); LOG = os.path.join(AQUI, "robo_iq_regras_log.csv")
MIN_REGRAS = 1      # quantas regras precisam concordar para avisar (suba para 2 ou 3 para avisar menos, com mais concordância)
if not J.get("passou"): print("⚠ ATENÇÃO: o conjunto de regras NÃO passou no teste final (holdout). Use só para estudo em demo, sem vantagem comprovada.\n")

def dispara(x):
    voto = 0; quais = []
    for r in REGRAS:
        ok = True
        for c in r["conds"]:
            v = x[c["f"]]
            if (c["lo"] is not None and not v > c["lo"]) or (c["hi"] is not None and not v <= c["hi"]): ok = False; break
        if ok: voto += r["dir"]; quais.append(r)
    return voto, quais

def prever(d):
    X, G, cor = VF.features(d)
    if not VF.mascara_valida(d, X)[-1]: return None
    voto, quais = dispara(X.iloc[-1])
    ult = ["ALTA" if v else "BAIXA" for v in cor.to_numpy()[-4:]]
    if abs(voto) >= MIN_REGRAS and voto != 0: return ("COMPRA" if voto > 0 else "VENDA"), len(quais), ult, quais[0]["txt"]
    return None

class Placar:
    def __init__(s): s.n = s.w = 0; s.pend = None
    def fecha(s, o, c):
        if s.pend:
            real = "COMPRA" if c > o else "VENDA"; ok = real == s.pend; s.n += 1; s.w += ok
            with open(LOG, "a", newline="") as f: csv.writer(f).writerow([dt.datetime.now().isoformat(timespec="seconds"), s.pend, "ALTA" if c > o else "BAIXA", "ACERTOU" if ok else "ERROU", PAYOUT if ok else -1.0])
            print(f"   resultado: {'ACERTOU' if ok else 'ERROU'} | placar {s.w}/{s.n} = {s.w/s.n*100:.1f}% (equilíbrio {EQ*100:.1f}%)")
        s.pend = None

def avisa(d, pl, hora=""):
    pl.fecha(d["open"].iloc[-1], d["close"].iloc[-1]); r = prever(d)
    if r: pl.pend = r[0]; print(f"{hora} {', '.join(r[2])} = {r[0]}  ({r[1]} regra(s) concordam; ex.: {r[3]}) expira em 1 min")

def de_csv(caminho):
    d = VF.carregar_csv(caminho); pl = Placar(); n = len(d)
    for i in range(max(300, n - 3000), n): avisa(d.iloc[max(0, i - 1500):i + 1].reset_index(drop=True), pl)
    if pl.n: print(f"\nTESTE NO HISTÓRICO: {pl.w}/{pl.n} = {pl.w/pl.n*100:.2f}% | equilíbrio {EQ*100:.2f}%")

def de_mt5(simbolo="EURUSD"):
    import MetaTrader5 as mt5
    if not mt5.initialize(): sys.exit("abra o MetaTrader 5 e tente de novo")
    mt5.symbol_select(simbolo, True); ultimo = None; pl = Placar(); print(f"Robô ligado em {simbolo} M1 com {len(REGRAS)} regras. Ctrl+C para parar.")
    while True:
        r = mt5.copy_rates_from_pos(simbolo, mt5.TIMEFRAME_M1, 1, 2500)
        if r is not None and len(r) > 400 and r[-1]["time"] != ultimo:
            ultimo = r[-1]["time"]; d = pd.DataFrame(r); d["datetime"] = pd.to_datetime(d["time"], unit="s"); avisa(d[["datetime", "open", "high", "low", "close"]], pl, dt.datetime.now().strftime("%H:%M:%S"))
        time.sleep(1)

if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else "mt5"
    de_mt5() if a == "mt5" else de_csv(a)
