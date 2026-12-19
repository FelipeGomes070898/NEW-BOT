"""ROBO DE VELAS M1 - EURUSD (opcoes binarias, expiracao = proxima vela de 1 min)  - gerado pela Fabrica
Regra no formato "ALTA,BAIXA,ALTA,ALTA = COMPRA": se as ultimas velas foram essas (da mais antiga p/ a mais nova), a proxima deve ser de ALTA (COMPRA).
O QUE ELE FAZ: le as velas de 1 min, avisa no fechamento de cada vela se ha sinal (COMPRA/VENDA) e confere sozinho se acertou (placar em robo_iq_log.csv).
O QUE ELE NAO FAZ: nao manda ordem e nao usa sua senha da IQ Option. Voce entra manualmente (conta DEMO primeiro).
FONTES DE VELAS:  python robo_iq_eurusd.py mt5          -> MetaTrader 5 aberto no PC (pip install MetaTrader5; so Windows)
                  python robo_iq_eurusd.py arquivo.csv  -> CSV datetime,open,high,low,close (reprocessa o historico = teste)
ATENCAO: padroes de historico podem nao se repetir; sem garantia de lucro. OTC e preco sintetico: este robo foi estudado so no forex aberto."""
import sys, time, csv, os, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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

import gale_plano as GP
GALES = 2          # 0 = sem gale | 1 | 2  (repete a MESMA direção na vela seguinte se perder)
MODO_GALE = "dobra"      # "dobra": 1, 2, 4  |  "recuperar": cada gale repõe todas as perdas e ainda lucra 1
BASE = 1.0         # valor da 1ª entrada (o aviso mostra os valores em múltiplos dele)
CICLOS_SESSAO = 0   # 0 = sem sessão | N: encerra a sessão depois de N ciclos
STOP_WIN = 0        # 0 = desligado | N: encerra a sessão com N ciclos ganhos
STOP_LOSS = 0       # 0 = desligado | N: encerra a sessão com N ciclos perdidos (perdeu o gale 2)
PAUSA_VELAS = 0     # velas de descanso entre uma sessão e outra
BANCA = 0.0         # 0 = ignora | valor da sua banca: o robô para se não cobrir um ciclo completo
def novo_placar(): return GP.Placar(PAYOUT, GALES, MODO_GALE, BASE, LOG, CICLOS_SESSAO, STOP_WIN, STOP_LOSS, PAUSA_VELAS, BANCA)

def processa(cores, o, c, pl, hora=""):
    pl.fecha(o, c)
    if not pl.livre(): return
    r = sinal(cores)
    if r:
        acao = "COMPRA (CALL, vela de ALTA)" if r["preve"] == "COMPRA" else "VENDA (PUT, vela de BAIXA)"
        pl.abrir(r["preve"], f"{hora} {acao} [{r['seq'].replace(',', ', ')} = {r['preve']} | treino {r['tr']*100:.1f}% validacao {r['va']*100:.1f}%] expira em 1 min")

def de_csv(caminho):
    import pandas as pd
    d = pd.read_csv(caminho); d.columns = [c.lower() for c in d.columns]
    cores = []; pl = novo_placar()
    for o, c in zip(d["open"], d["close"]):
        cores.append(cor(o, c)); processa(cores[-30:], o, c, pl)
    if pl.ciclos: print(f"\nTESTE NO HISTORICO (gales={GALES}): {pl.resumo()} | acerto por entrada {pl.acertos}/{pl.entradas} = {pl.acertos/max(pl.entradas,1)*100:.2f}% (equilibrio {EQUILIBRIO*100:.2f}%)")

def de_mt5(simbolo="EURUSD"):
    import MetaTrader5 as mt5
    if not mt5.initialize(): sys.exit("abra o MetaTrader 5 e tente de novo")
    mt5.symbol_select(simbolo, True); ultimo = None; cores = []; pl = novo_placar()
    print(f"Robo ligado em {simbolo} M1. Regras: {len(REGRAS)}. Ctrl+C para parar.")
    while True:
        r = mt5.copy_rates_from_pos(simbolo, mt5.TIMEFRAME_M1, 1, 12)      # velas FECHADAS (pos 1 = a ultima fechada)
        if r is not None and len(r) and r[-1]["time"] != ultimo:
            if ultimo is None: cores = [cor(x["open"], x["close"]) for x in r]
            else: cores.append(cor(r[-1]["open"], r[-1]["close"]))
            ultimo = r[-1]["time"]; processa(cores[-30:], r[-1]["open"], r[-1]["close"], pl, dt.datetime.now().strftime("%H:%M:%S"))
        time.sleep(1)

if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else "mt5"
    de_mt5() if a == "mt5" else de_csv(a)
