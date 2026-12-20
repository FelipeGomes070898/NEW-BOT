# Baixa em segundo plano mais dados de mercado (velas M1) e instala ferramentas extras, ao ligar a fábrica.
# Roda separado (não trava a fábrica); pode ser interrompido sem problema. Pula o que já existe.
import sys, os, time, subprocess, traceback
AQUI = os.path.dirname(os.path.abspath(__file__)); RAIZ = os.path.dirname(AQUI); sys.path.insert(0, os.path.join(RAIZ, "ferramentas"))
PASTA = "/content/dados_pares" if os.path.isdir("/content") else os.path.join(RAIZ, "dados_pares"); os.makedirs(PASTA, exist_ok=True)
ANOS = int(os.environ.get("FAB_ANOS", "3")); PARES = os.environ.get("FAB_PARES", "EURUSD GBPUSD USDJPY AUDUSD GBPJPY EURJPY NZDUSD USDCAD BTCUSD").split()
def log(*a): print(time.strftime("%H:%M:%S"), *a, flush=True)
def ferramentas():
    for pkg in ("ta", "scikit-learn", "statsmodels"):
        try: __import__({"scikit-learn": "sklearn"}.get(pkg, pkg)); continue
        except Exception: pass
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages", pkg], capture_output=True, text=True); log("ferramenta", pkg, "ok" if r.returncode == 0 else "falhou")
def main():
    log("baixando dados extras em", PASTA, "| pares:", " ".join(PARES))
    import baixar_dados as BD
    try: fonte = BD.testar_fonte()
    except Exception: fonte = False
    for s in PARES:
        arq = os.path.join(PASTA, f"{s}_M1.csv")
        if os.path.exists(arq) and os.path.getsize(arq) > 5_000_000: log(s, "já existe"); continue
        try:
            if s == "BTCUSD": BD.baixar_btc(ANOS, PASTA, 1000, log=log)
            elif fonte:
                try: BD.baixar_forex(s, ANOS, PASTA, BD.TZ_BROKER, 25, 10, log=log)
                except Exception as e: log(s, "Dukascopy falhou, tentando HistData:", repr(e)[:80]); BD.baixar_forex_histdata(s, ANOS, PASTA, BD.TZ_BROKER, log=log)
            else: BD.baixar_forex_histdata(s, ANOS, PASTA, BD.TZ_BROKER, log=log)
            log(s, "OK")
        except BaseException as e: log(s, "falhou:", repr(e)[:160])
    ferramentas(); log("FIM dos downloads extras")
if __name__ == "__main__":
    try: main()
    except Exception: traceback.print_exc()
