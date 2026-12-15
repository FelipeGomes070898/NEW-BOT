"""Atualizacao dos dados de mercado EM SEGUNDO PLANO, enquanto a fabrica gera robos.

Fontes (nunca inventa dado: so le/baixa barras reais e registra a origem de cada linha):
  1) Pasta dados_novos/  -> CSV exportado do MT5 da HFM, no MESMO formato do XAUUSD_M1.csv (datetime,open,high,low,close,tickvol,spread). Fonte "hfm_csv".
  2) Dukascopy (opcional) -> ticks bid/ask reais; vira barra M1 (bid) com o spread medio de cada minuto. Fonte "dukascopy".
     E OUTRA corretora: o preco e o spread diferem um pouco da HFM. Por isso so entra o que vem DEPOIS da ultima barra da HFM, a diferenca
     medida na sobreposicao (preco e spread) aparece no painel, e o spread das barras Dukascopy e elevado ao nivel medio da HFM na sobreposicao (nunca abaixo do bruto).
O arquivo original da HFM nao e alterado: as linhas novas vao para XAUUSD_M1_ext.csv (coluna "fonte"). Horario do servidor HFM = Europa/Atenas (UTC+2 inverno, +3 verao)."""
import os, io, json, time, lzma, threading, shutil, urllib.request, urllib.error
import numpy as np, pandas as pd
import engine

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
EXT = os.path.join(ROOT, "XAUUSD_M1_ext.csv"); META = os.path.join(ROOT, "XAUUSD_M1_ext_meta.json"); NEWDIR = os.path.join(ROOT, "dados_novos")
COLS = ["datetime", "open", "high", "low", "close", "tickvol", "spread", "fonte"]
STATUS = dict(auto=True, duka=True, folder=True, state="iniciando", last_check="", last_bar="", bars=0, ext_bars=0, fontes={}, calib=None, pending=0, last_reload="", erro="", rodando=False)
_LOCK = threading.Lock()

# ------------------------------------------------------------------ horario
def utc_to_server(idx):
    """DatetimeIndex ingenuo em UTC -> horario do servidor da HFM (Europa/Atenas)"""
    return idx.tz_localize("UTC").tz_convert("Europe/Athens").tz_localize(None)

def server_to_utc(ts):
    return pd.Timestamp(ts).tz_localize("Europe/Athens", ambiguous=True, nonexistent="shift_forward").tz_convert("UTC").tz_localize(None)

# ------------------------------------------------------------------ Dukascopy
BI5 = "https://datafeed.dukascopy.com/datafeed/XAUUSD/{y}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"
_last_req = [0.0]

def fetch_hour(h_utc, getter=None):
    """ticks de uma hora UTC -> DataFrame(bid, ask) indexado por UTC; vazio se nao houve negociacao. Taxa ~1 req/s (limite real do servidor)"""
    url = BI5.format(y=h_utc.year, m=h_utc.month - 1, d=h_utc.day, h=h_utc.hour)       # mes comeca em 0
    wait = 1.0 - (time.time() - _last_req[0])
    if wait > 0: time.sleep(wait)
    _last_req[0] = time.time()
    if getter is None:
        def getter(u):
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            try: return urllib.request.urlopen(req, timeout=30).read()
            except urllib.error.HTTPError as e:
                if e.code == 404: return b""
                raise
    raw = getter(url)
    return parse_bi5(raw, h_utc)

def parse_bi5(raw, h_utc):
    if not raw: return pd.DataFrame(columns=["bid", "ask"], dtype=float)
    b = lzma.decompress(raw)
    a = np.frombuffer(b[:len(b) // 20 * 20], dtype=[("ms", ">u4"), ("ask", ">u4"), ("bid", ">u4"), ("av", ">f4"), ("bv", ">f4")])
    t = pd.Timestamp(h_utc) + pd.to_timedelta(a["ms"].astype("int64"), unit="ms")
    return pd.DataFrame({"bid": a["bid"] / 1000.0, "ask": a["ask"] / 1000.0}, index=pd.DatetimeIndex(t))

def ticks_to_m1(tk):
    """ticks (indice UTC) -> barras M1 no formato do CSV da HFM (horario do servidor, spread em pontos)"""
    if tk.empty: return pd.DataFrame(columns=COLS[:-1])
    g = tk.bid.resample("1min"); m = pd.DataFrame({"open": g.first(), "high": g.max(), "low": g.min(), "close": g.last(), "tickvol": g.count(), "spread": ((tk.ask - tk.bid) * 100).resample("1min").mean()}).dropna()
    m.index = utc_to_server(m.index); m["tickvol"] = m.tickvol.astype(int); m["spread"] = m.spread.round().astype(int); m.index.name = "t"; return m

# ------------------------------------------------------------------ arquivos
def _read_ext():
    if not os.path.exists(EXT): return pd.DataFrame(columns=COLS[1:])
    d = pd.read_csv(EXT); d["t"] = pd.to_datetime(d.datetime, format="%Y.%m.%d %H:%M"); return d.set_index("t").drop(columns=["datetime"])

def _tail_hfm(n):
    """ultimas ~n linhas do CSV original, lidas do fim do arquivo"""
    with open(engine.CSV, "rb") as f:
        f.seek(0, 2); size = f.tell(); f.seek(max(0, size - n * 70 - 400)); txt = f.read().decode()
    lines = txt.strip().splitlines()[1:][-n:]
    d = pd.read_csv(io.StringIO("\n".join(lines)), header=None, names=["datetime", "open", "high", "low", "close", "tickvol", "spread"]); d["t"] = pd.to_datetime(d.datetime, format="%Y.%m.%d %H:%M"); return d.set_index("t")

def base_last():
    """(ultima barra, quantidade) do arquivo ORIGINAL da HFM, sem carregar tudo"""
    with open(engine.CSV, "rb") as f:
        f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 400)); last = f.read().decode().strip().splitlines()[-1]
    return pd.to_datetime(last.split(",")[0], format="%Y.%m.%d %H:%M")

def last_bar():
    e = _read_ext(); b = base_last(); return max(b, e.index.max()) if len(e) else b

def _sane(m, ref_close):
    ok = (m.high >= m.low) & (m.high >= m.open) & (m.high >= m.close) & (m.low <= m.open) & (m.low <= m.close) & ((m.close / ref_close - 1).abs() < 0.2) & (m.spread >= 0)
    return m[ok]

def append_ext(rows, fonte):
    """acrescenta linhas NOVAS (depois da ultima barra) ao arquivo de extensao; devolve quantas entraram"""
    with _LOCK:
        lb = last_bar(); rows = rows[rows.index > lb].sort_index()
        if rows.empty: return 0
        ref = float(_read_ext().close.iloc[-1]) if os.path.exists(EXT) and len(_read_ext()) else _tail_hfm(5).close.iloc[-1]
        rows = _sane(rows, ref)
        if rows.empty: return 0
        out = rows.copy(); out["fonte"] = fonte; out.insert(0, "datetime", out.index.strftime("%Y.%m.%d %H:%M"))
        new = not os.path.exists(EXT)
        out[COLS].to_csv(EXT, mode="a", header=new, index=False)
        _mirror()
        return len(out)

def _mirror():
    sd = os.environ.get("FAB_SAVE_DIR")
    if not sd: return
    try:
        os.makedirs(os.path.join(sd, "dados"), exist_ok=True)
        for p in (EXT, META):
            if os.path.exists(p): shutil.copy(p, os.path.join(sd, "dados", os.path.basename(p)))
    except Exception: pass

# ------------------------------------------------------------------ fontes
def from_folder():
    """CSVs da HFM colocados em dados_novos/ (mesmo formato do XAUUSD_M1.csv)"""
    if not STATUS["folder"] or not os.path.isdir(NEWDIR): return 0
    total = 0
    for fn in sorted(os.listdir(NEWDIR)):
        p = os.path.join(NEWDIR, fn)
        if not fn.lower().endswith(".csv") or not os.path.isfile(p): continue
        try:
            d = pd.read_csv(p); d["t"] = pd.to_datetime(d.datetime, format="%Y.%m.%d %H:%M"); d = d.set_index("t")[["open", "high", "low", "close", "tickvol", "spread"]]
            total += append_ext(d, "hfm_csv")
            os.makedirs(os.path.join(NEWDIR, "processados"), exist_ok=True); shutil.move(p, os.path.join(NEWDIR, "processados", fn))
        except Exception as e: STATUS["erro"] = f"{fn}: {type(e).__name__}"
    return total

def calibrate(getter=None):
    """mede, na ultima janela de 24 h da HFM, a diferenca de preco e de spread da Dukascopy"""
    lb = base_last(); end = server_to_utc(lb).floor("h"); hrs = pd.date_range(end - pd.Timedelta(hours=24), end - pd.Timedelta(hours=1), freq="h")
    tk = pd.concat([fetch_hour(h, getter) for h in hrs]); m = ticks_to_m1(tk)
    if m.empty: return None
    hf = _tail_hfm(3000)
    j = m.join(hf, how="inner", lsuffix="_d", rsuffix="_h")
    if len(j) < 60: return None
    c = dict(minutos=int(len(j)), dif_preco=round(float((j.close_d - j.close_h).mean()), 3), dif_preco_abs=round(float((j.close_d - j.close_h).abs().mean()), 3),
             spread_duka=round(float(j.spread_d.mean()), 1), spread_hfm=round(float(j.spread_h.mean()), 1)); c["spread_add"] = round(max(0.0, c["spread_hfm"] - c["spread_duka"]), 1)
    json.dump(c, open(META, "w")); return c

def from_dukascopy(getter=None, max_hours=72, stop=None):
    """baixa as horas completas que faltam depois da ultima barra (ate max_hours por rodada). Devolve quantas barras M1 entraram"""
    if not STATUS["duka"]: return 0
    if STATUS["calib"] is None:
        if os.path.exists(META): STATUS["calib"] = json.load(open(META))
        else: STATUS["state"] = "medindo diferença HFM x Dukascopy…"; STATUS["calib"] = calibrate(getter)
    add = float((STATUS["calib"] or {}).get("spread_add", 0.0))
    lb = last_bar(); start = server_to_utc(lb).floor("h"); end = pd.Timestamp.utcnow().tz_localize(None).floor("h") - pd.Timedelta(hours=1)     # so horas ja fechadas
    hrs = pd.date_range(start, end, freq="h")[:max_hours]
    if len(hrs) == 0: return 0
    got = 0; buf = []
    for i, h in enumerate(hrs):
        if stop and stop(): break
        STATUS["state"] = f"baixando Dukascopy {h:%d/%m %Hh} UTC ({i + 1}/{len(hrs)})"
        tk = fetch_hour(h, getter)
        if not tk.empty: buf.append(tk)
        if (i + 1) % 24 == 0 or i == len(hrs) - 1:
            if buf:
                m = ticks_to_m1(pd.concat(buf)); m["spread"] = (m.spread + add).round().astype(int); got += append_ext(m, "dukascopy"); buf = []
    return got

# ------------------------------------------------------------------ painel / ciclo
def refresh_status():
    e = _read_ext(); b = base_last(); STATUS["last_bar"] = str(max(b, e.index.max()) if len(e) else b); STATUS["ext_bars"] = int(len(e))
    STATUS["fontes"] = e.fonte.value_counts().to_dict() if len(e) else {}
    if STATUS["calib"] is None and os.path.exists(META):
        try: STATUS["calib"] = json.load(open(META))
        except Exception: pass

def run_once(F, force_apply=False, getter=None):
    """uma rodada: pasta -> Dukascopy -> (se houver dado novo suficiente) recarrega a fabrica sem parar de vez"""
    STATUS["rodando"] = True; STATUS["erro"] = ""; STATUS["last_check"] = time.strftime("%H:%M:%S")
    try:
        n = from_folder()
        try: n += from_dukascopy(getter, stop=lambda: F.stop)
        except Exception as e: STATUS["erro"] = f"Dukascopy: {type(e).__name__}"; F.log(-1, "erro", f"dados: Dukascopy falhou ({type(e).__name__}); tento de novo na próxima rodada")
        STATUS["pending"] += n; refresh_status()
        if n: F.log(-1, "veredito", f"dados novos: +{n} barras M1 (última: {STATUS['last_bar']}) · fontes: {STATUS['fontes']}")
        if STATUS["pending"] >= 360 or (force_apply and STATUS["pending"] > 0):
            STATUS["state"] = "aplicando dados novos nos testes…"; F.reload_data(); STATUS["pending"] = 0; STATUS["last_reload"] = time.strftime("%H:%M:%S"); refresh_status()
        STATUS["state"] = "em dia" if not STATUS["erro"] else "com aviso"
    finally: STATUS["rodando"] = False

def start(F, every=600):
    refresh_status(); STATUS["bars"] = F.n_bars()
    def loop():
        time.sleep(20); t_next = 0.0
        while not F.stop:
            agora = STATUS.pop("agora", False); aplicar = STATUS.pop("aplicar", False)
            if (agora or (STATUS["auto"] and time.time() >= t_next)) and not STATUS["rodando"]:
                t_next = time.time() + every
                try: run_once(F, force_apply=aplicar)
                except Exception as e: STATUS["erro"] = type(e).__name__; STATUS["state"] = "erro"
            time.sleep(1)
    threading.Thread(target=loop, daemon=True).start()
