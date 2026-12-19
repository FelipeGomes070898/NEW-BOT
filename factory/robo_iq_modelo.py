"""ROBO DE VELAS M1 - EURUSD (opcoes binarias, expiracao = proxima vela de 1 min)  - gerado pela Fabrica
Regra no formato "ALTA,BAIXA,ALTA,ALTA = COMPRA": se as ultimas velas foram essas (da mais antiga p/ a mais nova), a proxima deve ser de ALTA (COMPRA).
O QUE ELE FAZ: le as velas de 1 min, avisa no fechamento de cada vela se ha sinal (COMPRA/VENDA) e confere sozinho se acertou (placar em robo_iq_log.csv).
O QUE ELE NAO FAZ: nao manda ordem e nao usa sua senha da IQ Option. Voce entra manualmente (conta DEMO primeiro).
FONTES DE VELAS:  python robo_iq_eurusd.py mt5          -> MetaTrader 5 aberto no PC (pip install MetaTrader5; so Windows)
                  python robo_iq_eurusd.py arquivo.csv  -> CSV datetime,open,high,low,close (reprocessa o historico = teste)
ATENCAO: padroes de historico podem nao se repetir; sem garantia de lucro. OTC e preco sintetico: este robo foi estudado so no forex aberto."""
import sys, time, csv, os, datetime as dt
PAYOUT = __PAYOUT__
EQUILIBRIO = 1 / (1 + PAYOUT)
REGRAS = __REGRAS__
MAPA = {tuple(r["seq"].split(",")): r for r in REGRAS}
KS = sorted({len(k) for k in MAPA})
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "robo_iq_log.csv")

def cor(o, c): return "ALTA" if c > o else ("BAIXA" if c < o else "D")

def sinal(cores):
    """cores: lista de 'C'/'V'/'D' da mais antiga p/ a mais nova. Retorna a regra de maior k que casa (ou None)"""
    for k in sorted(KS, reverse=True):
        if len(cores) >= k and "D" not in cores[-k:]:
            r = MAPA.get(tuple(cores[-k:]))
            if r: return r
    return None

class Placar:
    def __init__(s): s.n = s.w = 0; s.pend = None
    def fecha(s, c):
        if s.pend:
            s.n += 1; ok = (s.pend["preve"] == ("COMPRA" if c == "ALTA" else "VENDA")); s.w += ok
            lucro = (PAYOUT if ok else -1.0)
            with open(LOG, "a", newline="") as f: csv.writer(f).writerow([dt.datetime.now().isoformat(timespec="seconds"), s.pend["seq"], s.pend["preve"], c, "ACERTOU" if ok else "ERROU", lucro])
            print(f"   resultado: previu {s.pend['preve']} -> veio {c}: {'ACERTOU' if ok else 'ERROU'} | placar {s.w}/{s.n} = {s.w/s.n*100:.1f}% (equilibrio {EQUILIBRIO*100:.1f}%)")
        s.pend = None

def processa(cores, pl, hora=""):
    pl.fecha(cores[-1])
    r = sinal(cores)
    if r:
        pl.pend = r
        acao = "COMPRA (CALL, vela de ALTA)" if r["preve"] == "COMPRA" else "VENDA (PUT, vela de BAIXA)"
        print(f"{hora} SINAL: {acao}  [{r['seq'].replace(',', ', ')} = {r['preve']} | treino {r['tr']*100:.1f}% validacao {r['va']*100:.1f}%] expira em 1 min")

def de_csv(caminho):
    import pandas as pd
    d = pd.read_csv(caminho); d.columns = [c.lower() for c in d.columns]
    cores = []; pl = Placar()
    for o, c in zip(d["open"], d["close"]):
        cores.append(cor(o, c)); processa(cores[-30:], pl)
    if pl.n: print(f"\nTESTE NO HISTORICO: {pl.w}/{pl.n} acertos = {pl.w/pl.n*100:.2f}% | equilibrio {EQUILIBRIO*100:.2f}%")

def de_mt5(simbolo="EURUSD"):
    import MetaTrader5 as mt5
    if not mt5.initialize(): sys.exit("abra o MetaTrader 5 e tente de novo")
    mt5.symbol_select(simbolo, True); ultimo = None; cores = []; pl = Placar()
    print(f"Robo ligado em {simbolo} M1. Regras: {len(REGRAS)}. Ctrl+C para parar.")
    while True:
        r = mt5.copy_rates_from_pos(simbolo, mt5.TIMEFRAME_M1, 1, 12)      # velas FECHADAS (pos 1 = a ultima fechada)
        if r is not None and len(r) and r[-1]["time"] != ultimo:
            if ultimo is None: cores = [cor(x["open"], x["close"]) for x in r]
            else: cores.append(cor(r[-1]["open"], r[-1]["close"]))
            ultimo = r[-1]["time"]; processa(cores[-30:], pl, dt.datetime.now().strftime("%H:%M:%S"))
        time.sleep(1)

if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else "mt5"
    de_mt5() if a == "mt5" else de_csv(a)
