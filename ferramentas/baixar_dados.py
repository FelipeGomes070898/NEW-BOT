"""Baixa velas M1 (e ticks de 1 s dos ultimos dias) de pares de moedas e Bitcoin para o formato da fabrica.
Forex: Dukascopy (ticks .bi5, gratis, sem login)  |  BTCUSD: Binance (velas 1m mensais, gratis).
Saida: <SIMBOLO>_M1.csv  (datetime,open,high,low,close,tickvol,spread)  e  <SIMBOLO>_ticks_1s.npz (so forex).
ATENCAO: sao dados de OUTRA fonte (nao da sua corretora): spread e horario podem diferir da HFM. Retomavel: rode de novo e ele continua."""
import argparse, io, lzma, os, struct, sys, time, zipfile, pickle, datetime as dt
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd, requests
try:
    from tqdm.auto import tqdm
except Exception:
    tqdm = None
STAT = {"bytes": 0, "horas": 0, "ultimo_erro": "-"}
HDR = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36", "Accept": "*/*"}
import threading
_tl = threading.local()
def sess():
    if not hasattr(_tl, "s"): _tl.s = requests.Session(); _tl.s.headers.update(HDR)
    return _tl.s       # contadores de download (para a barra de progresso)

DIV = {"USDJPY": 1000, "EURJPY": 1000, "GBPJPY": 1000, "AUDJPY": 1000, "CADJPY": 1000, "CHFJPY": 1000, "NZDJPY": 1000}      # demais forex: 5 casas
FOREX_OK = {"EURUSD", "GBPUSD", "USDJPY", "USDCAD", "AUDUSD", "NZDUSD", "USDCHF", "GBPJPY", "EURJPY", "AUDJPY", "EURGBP", "CADJPY", "CHFJPY", "NZDJPY"}
TZ_BROKER = "Europe/Athens"     # servidor tipo HFM: UTC+2 (UTC+3 no horario de verao). Ajuste com --fuso se o seu servidor for outro

def parse_bi5(raw, base_ts, div):
    """base_ts = inicio da hora (epoch UTC, s). Retorna (t[s float], bid, ask) ou None."""
    if not raw: return None
    data = lzma.decompress(raw); n = len(data) // 20
    if n == 0: return None
    a = np.frombuffer(data[:n * 20], dtype=np.dtype([("ms", ">u4"), ("ask", ">u4"), ("bid", ">u4"), ("av", ">f4"), ("bv", ">f4")]))
    return base_ts + a["ms"].astype(np.float64) / 1000.0, a["bid"].astype(np.float64) / div, a["ask"].astype(np.float64) / div

def hour_url(sym, t):
    return f"https://datafeed.dukascopy.com/datafeed/{sym}/{t.year}/{t.month - 1:02d}/{t.day:02d}/{t.hour:02d}h_ticks.bi5"

def bars(ts_local, bid, ask, div, step):
    """agrega ticks em barras de 'step' segundos (60 = M1, 1 = ticks de 1 s). ts_local: epoch com fuso do broker embutido."""
    k = (np.floor(ts_local / step) * step).astype(np.int64)
    df = pd.DataFrame({"k": k, "bid": bid, "ask": ask}); g = df.groupby("k")
    o = pd.DataFrame({"bo": g.bid.first(), "bh": g.bid.max(), "bl": g.bid.min(), "bc": g.bid.last(), "ao": g.ask.first(), "ah": g.ask.max(), "al": g.ask.min(), "ac": g.ask.last(), "n": g.bid.size()})
    o["sp"] = np.round(g.apply(lambda x: (x.ask - x.bid).mean()) * div).astype(int)
    return o

def utc_to_broker(ts_utc, tz):
    idx = pd.to_datetime(ts_utc, unit="s", utc=True).tz_convert(tz)
    off = np.array([x.utcoffset().total_seconds() for x in idx.to_pydatetime()]) if len(idx) < 50 else idx.map(lambda x: x.utcoffset().total_seconds()).values
    return ts_utc + off

def day_task(args):
    sym, day, div, tz, want_1s, cache = args
    f = os.path.join(cache, f"{day:%Y%m%d}{'_s' if want_1s else ''}.pkl")
    if os.path.exists(f): return pickle.load(open(f, "rb"))
    T = []; B = []; A = []
    for h in range(24):
        t = dt.datetime(day.year, day.month, day.day, h, tzinfo=dt.timezone.utc)
        raw = None
        for tent in range(5):
            try:
                r = sess().get(hour_url(sym, t), timeout=20)
                if r.status_code == 200: raw = r.content; STAT["bytes"] += len(raw); STAT["horas"] += 1
                elif r.status_code in (404, 403): raw = b""          # hora sem cotacao (fim de semana/feriado)
                else:
                    STAT["ultimo_erro"] = f"HTTP {r.status_code}"; time.sleep(min(30, 2 ** tent) * (3 if r.status_code == 429 else 1)); continue      # limite de pedidos: espera e tenta de novo
                break
            except Exception as e: STAT["ultimo_erro"] = type(e).__name__; time.sleep(min(20, 1 + 2 * tent))
        else: return "ERRO"
        p = parse_bi5(raw, t.timestamp(), div)
        if p: T.append(p[0]); B.append(p[1]); A.append(p[2])
    if not T: out = (None, None)
    else:
        T = np.concatenate(T); B = np.concatenate(B); A = np.concatenate(A); Tb = utc_to_broker(T, tz)
        out = (bars(Tb, B, A, div, 60), bars(Tb, B, A, div, 1) if want_1s else None)
    if day < dt.date.today(): pickle.dump(out, open(f, "wb"))     # dia fechado: guarda (retomavel)
    return out

def testar_fonte(log=print):
    """pede UMA hora de EURUSD e mostra o resultado exato (status, bytes, tempo). Devolve True se a fonte responde."""
    d = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0) - dt.timedelta(days=7)
    while d.weekday() >= 5: d -= dt.timedelta(days=1)
    d = d.replace(hour=10); u = hour_url("EURUSD", d); t0 = time.time()
    try:
        r = sess().get(u, timeout=20); dtm = time.time() - t0
        log(f"teste Dukascopy: HTTP {r.status_code} | {len(r.content)} bytes | {dtm:.1f} s | {u}")
        if r.status_code == 200 and len(r.content) > 100:
            p = parse_bi5(r.content, d.timestamp(), 1e5); log(f"  leitura ok: {0 if p is None else len(p[0])} ticks na hora de teste"); return True
        log("  a fonte respondeu, mas sem dados utilizaveis. Inicio da resposta:", r.text[:160].replace("\n", " ")); return False
    except Exception as e:
        log(f"teste Dukascopy FALHOU em {time.time() - t0:.1f} s: {type(e).__name__}: {str(e)[:200]}"); return False

def baixar_forex(sym, anos, saida, tz, ticks_dias, threads=10, log=print):
    div = DIV.get(sym, 100000); cache = os.path.join(saida, "cache", sym); os.makedirs(cache, exist_ok=True)
    hoje = dt.date.today() - dt.timedelta(days=1); ini = hoje - dt.timedelta(days=int(365 * anos))
    dias = [ini + dt.timedelta(days=i) for i in range((hoje - ini).days + 1) if (ini + dt.timedelta(days=i)).weekday() != 5]      # sabado nao tem cotacao
    ticks_ini = hoje - dt.timedelta(days=ticks_dias)
    tasks = [(sym, d, div, tz, ticks_dias > 0 and d >= ticks_ini, cache) for d in dias]
    m1 = []; t1 = []; falhas = 0; t0 = time.time()
    barra = tqdm(total=len(tasks), desc=sym, unit="dia", dynamic_ncols=True) if tqdm else None
    with ThreadPoolExecutor(threads) as ex:
        for i, r in enumerate(ex.map(day_task, tasks), 1):
            if r == "ERRO": falhas += 1
            elif r[0] is not None:
                m1.append(r[0]); t1.append(r[1]) if r[1] is not None else None
            if barra: barra.update(1); barra.set_postfix(baixado=f"{STAT['bytes'] / 1e6:.0f} MB", horas=STAT["horas"], velas=sum(len(x) for x in m1), erros=falhas, ultimo_erro=STAT["ultimo_erro"])
            elif i % 50 == 0 or i == len(tasks): log(f"  {sym}: {i}/{len(tasks)} dias ({(time.time() - t0) / 60:.1f} min) {STAT['bytes'] / 1e6:.0f} MB")
    if barra: barra.close()
    if not m1: raise SystemExit(f"{sym}: nenhum dado recebido (fonte bloqueada ou simbolo errado)")
    m = pd.concat(m1).sort_index(); m = m[~m.index.duplicated()]
    out = pd.DataFrame({"datetime": pd.to_datetime(m.index, unit="s").strftime("%Y.%m.%d %H:%M"), "open": m.bo, "high": m.bh, "low": m.bl, "close": m.bc, "tickvol": m.n, "spread": m.sp})
    fp = os.path.join(saida, f"{sym}_M1.csv"); out.to_csv(fp, index=False, float_format="%.5f"); log(f"{sym}: {len(out)} velas M1 -> {fp}")
    if t1:
        s = pd.concat(t1).sort_index(); s = s[~s.index.duplicated()]
        np.savez_compressed(os.path.join(saida, f"{sym}_ticks_1s.npz"), s=s.index.values.astype(np.int64), bo=s.bo.values, bh=s.bh.values, bl=s.bl.values, bc=s.bc.values, ao=s.ao.values, ah=s.ah.values, al=s.al.values, ac=s.ac.values, n=s.n.values)
        log(f"{sym}: {len(s)} barras de 1 s (ticks) dos ultimos {ticks_dias} dias")

def baixar_btc(anos, saida, spread_pts, log=print):
    hoje = dt.date.today(); meses = []; y, mo = hoje.year, hoje.month
    for _ in range(int(anos * 12) + 1):
        meses.append((y, mo)); mo -= 1
        if mo == 0: y, mo = y - 1, 12
    frames = []; barra = tqdm(total=len(meses), desc="BTCUSD", unit="mês", dynamic_ncols=True) if tqdm else None
    for y, mo in reversed(meses):
        url = f"https://data.binance.vision/data/spot/monthly/klines/BTCUSDT/1m/BTCUSDT-1m-{y}-{mo:02d}.zip"
        r = requests.get(url, timeout=120)
        if barra: barra.update(1); barra.set_postfix(mes=f"{y}-{mo:02d}", baixado=f"{STAT['bytes'] / 1e6:.0f} MB")
        if r.status_code != 200: log(f"  BTCUSD {y}-{mo:02d}: indisponivel ({r.status_code})"); continue
        STAT["bytes"] += len(r.content)
        d = pd.read_csv(io.BytesIO(zipfile.ZipFile(io.BytesIO(r.content)).read(f"BTCUSDT-1m-{y}-{mo:02d}.csv")), header=None, usecols=[0, 1, 2, 3, 4, 8], names=["t", "open", "high", "low", "close", "n"])
        d["t"] = np.where(d.t > 1e14, d.t // 1000000, d.t // 1000); frames.append(d)
    if barra: barra.close()
    if not frames: raise SystemExit("BTCUSD: nada baixado")
    d = pd.concat(frames).drop_duplicates("t").sort_values("t")
    out = pd.DataFrame({"datetime": pd.to_datetime(d.t, unit="s").dt.strftime("%Y.%m.%d %H:%M"), "open": d.open, "high": d.high, "low": d.low, "close": d.close, "tickvol": d.n, "spread": spread_pts})
    fp = os.path.join(saida, "BTCUSD_M1.csv"); out.to_csv(fp, index=False); log(f"BTCUSD: {len(out)} velas M1 (hora UTC, spread FIXO de {spread_pts} pontos = suposicao) -> {fp}")

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("simbolos", nargs="+"); ap.add_argument("--anos", type=float, default=2); ap.add_argument("--saida", default="dados_pares")
    ap.add_argument("--fuso", default=TZ_BROKER); ap.add_argument("--ticks-dias", type=int, default=25); ap.add_argument("--threads", type=int, default=10); ap.add_argument("--spread-btc", type=int, default=1000)
    a = ap.parse_args(); os.makedirs(a.saida, exist_ok=True)
    for s in [x.upper() for x in a.simbolos]:
        if s == "BTCUSD": baixar_btc(a.anos, a.saida, a.spread_btc)
        elif s in FOREX_OK: baixar_forex(s, a.anos, a.saida, a.fuso, a.ticks_dias, a.threads)
        else: print(f"{s}: simbolo nao suportado (suportados: {sorted(FOREX_OK)} e BTCUSD)")

if __name__ == "__main__": main()
