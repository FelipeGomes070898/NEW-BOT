"""Importadores de ticks REAIS.
 - Dukascopy (.bi5 via datafeed publico): preserva o arquivo original e converte.
 - Export do MT5 da HFM (CSV gerado pelo script ExportTicks.mq5).
Horas sem dados NAO sao preenchidas; ficam como lacuna registrada."""
import concurrent.futures as cf
import hashlib
import threading
import time
import datetime as dt
import io
import lzma
import os
import struct
import urllib.error
import urllib.request
import numpy as np
import pandas as pd
import bootstrap  # noqa
import tick_store

DUKA_URL = "https://datafeed.dukascopy.com/datafeed/{sym}/{y:04d}/{m:02d}/{d:02d}/{h:02d}h_ticks.bi5"


def decode_bi5(raw, hour_start_ms, price_divisor):
    """Registro de 20 bytes big-endian: ms_na_hora(uint32), ask(uint32), bid(uint32), askvol(f32), bidvol(f32)."""
    if not raw:
        return pd.DataFrame(columns=["t_ms", "bid", "ask"])
    data = lzma.decompress(raw)
    n = len(data) // 20
    arr = np.frombuffer(data[: n * 20], dtype=np.dtype([("ms", ">u4"), ("ask", ">u4"), ("bid", ">u4"),
                                                         ("av", ">f4"), ("bv", ">f4")]))
    return pd.DataFrame({"t_ms": hour_start_ms + arr["ms"].astype(np.int64),
                         "bid": arr["bid"].astype(np.float64) / price_divisor,
                         "ask": arr["ask"].astype(np.float64) / price_divisor})


class _Gate:
    """Controle de taxa ADAPTATIVO (estilo TCP): partida lenta ate o servidor reclamar; ao receber 429/503/timeout,
    reduz a taxa pela metade e PAUSA TODOS os workers (cooldown global, com espera crescente) em vez de cada um
    insistir sozinho; depois sobe devagar (+15%). Fica sempre logo abaixo do limite do servidor."""

    def __init__(self, workers, rate0=8.0, rate_max=30.0, cool=1.0):
        self.limit, self.rate, self.rmax, self.base = workers, float(rate0), float(rate_max), float(cool)
        self.cool, self.cool_until, self.next_t = float(cool), 0.0, 0.0
        self.active, self.streak, self.throttles, self.slow_start = 0, 0, 0, True
        self.cv = threading.Condition()

    def acquire(self):
        with self.cv:
            while self.active >= self.limit:
                self.cv.wait()
            self.active += 1
            now = time.time()
            start = max(now, self.cool_until, self.next_t)
            self.next_t = start + 1.0 / self.rate
        if start > now:
            time.sleep(start - now)

    def release(self, ok=False, throttled=False, retry_after=0.0):
        with self.cv:
            self.active -= 1
            now = time.time()
            if throttled:
                self.throttles += 1
                self.slow_start = False
                self.rate = max(0.5, self.rate * 0.5)
                self.cool = min(30.0, self.cool * 2 if now < self.cool_until + 5 else self.base)
                self.cool_until = max(self.cool_until, now + max(self.cool, retry_after))
                self.streak = 0
            elif ok:
                self.cool = self.base
                self.streak += 1
                if self.streak >= 10:
                    self.streak = 0
                    self.rate = min(self.rmax, self.rate * (2.0 if self.slow_start else 1.15))
            self.cv.notify_all()


def _make_session(pool):
    try:
        import requests
        from requests.adapters import HTTPAdapter
        s = requests.Session()
        s.mount("https://", HTTPAdapter(pool_connections=pool, pool_maxsize=pool, max_retries=0))
        s.headers["User-Agent"] = "Mozilla/5.0"
        return s
    except Exception:
        return None


def _get(session, url, timeout):
    """Retorna (status_http, bytes, retry_after). Usa requests (conexao reaproveitada) ou urllib."""
    if session is not None:
        r = session.get(url, timeout=timeout)
        return r.status_code, r.content, r.headers.get("Retry-After")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=timeout) as r:
            return r.status, r.read(), None
    except urllib.error.HTTPError as e:
        return e.code, b"", e.headers.get("Retry-After")


def _fetch_hour(sym, ts, retries=12, session=None, gate=None, timeout=30):
    """(ts, bytes|None, status). status: 'ok' | '404' | descricao do erro. 404 = hora sem dados no servidor.
    Reintenta com espera exponencial + jitter e respeita Retry-After; 429/5xx/rede reduzem a concorrencia."""
    import random
    url = DUKA_URL.format(sym=sym, y=ts.year, m=ts.month - 1, d=ts.day, h=ts.hour)  # mes 0-based
    err = ""
    for k in range(retries):
        if gate:
            gate.acquire()
        throttled = False
        try:
            code, body, ra = _get(session, url, timeout)
            if code == 200:
                if gate:
                    gate.release(ok=True)
                return ts, body, "ok"
            if code == 404:
                if gate:
                    gate.release(ok=True)
                return ts, b"", "404"
            err = f"HTTP {code}"
            throttled = code in (429, 503, 502, 504, 500, 403)
            wait = float(ra) if ra and ra.replace(".", "").isdigit() else 0.0
        except Exception as e:  # noqa
            err, throttled, wait = repr(e)[:80], True, 0.0
        if gate:
            gate.release(throttled=throttled, retry_after=wait)   # a pausa e global: nao dormir aqui
        else:
            time.sleep(min(30, (1.5 ** k) + random.random()))
        time.sleep(random.random() * 0.2)
    return ts, None, err


def check_hour(raw, hour_start_ms, price_divisor):
    """Decodifica e valida uma hora. Retorna (df, problemas). Problema grave => hora tratada como falha."""
    try:
        df = decode_bi5(raw, hour_start_ms, price_divisor)
    except Exception as e:  # lzma corrompido
        return None, [f"decodificacao falhou: {e!r}"[:100]]
    probs = []
    if len(df):
        off = df.t_ms.to_numpy() - hour_start_ms
        if off.min() < 0 or off.max() >= 3_600_000:
            probs.append("timestamp fora da hora")
        if (np.diff(off) < 0).any():
            probs.append("timestamps fora de ordem")
        if (df.bid <= 0).any() or (df.ask <= 0).any():
            probs.append("preco <= 0")
    return df, probs


def diagnose_dukascopy(symbol="XAUUSD", day="2025-08-05", hour=12, price_divisor=1000):
    """Teste rapido de 1 hora: status HTTP, bytes, ticks, preco mediano (confere o divisor) e problemas."""
    ts = pd.Timestamp(f"{day} {hour:02d}:00", tz="UTC")
    t0 = time.time()
    _, raw, st = _fetch_hour(symbol, ts, retries=2, session=_make_session(2))
    out = {"hora": str(ts), "status": st, "bytes": None if raw is None else len(raw),
           "latencia_s": round(time.time() - t0, 2)}
    if raw:
        df, probs = check_hour(raw, int(ts.timestamp() * 1000), price_divisor)
        if df is not None and len(df):
            out.update(ticks=len(df), bid_mediano=float(df.bid.median()),
                       spread_mediano=float((df.ask - df.bid).median()), problemas=probs)
    return out


def benchmark_dukascopy(symbol="XAUUSD", day="2025-08-05", n=24, workers=8):
    """Mede a saude do servidor para o seu IP: n requisicoes (as 24 horas de um dia) com 'workers' em paralelo.
    Mostra quantas foram aceitas, quantos 503/429 e a latencia; use para escolher rate_max."""
    ts0 = pd.Timestamp(f"{day} 00:00", tz="UTC")
    sess = _make_session(workers + 2)
    res, t0 = [], time.time()
    def one(h):
        url = DUKA_URL.format(sym=symbol, y=ts0.year, m=ts0.month - 1, d=ts0.day, h=h)
        t = time.time()
        try:
            code, body, _ = _get(sess, url, 20)
        except Exception as e:  # noqa
            return "erro", time.time() - t
        return code, time.time() - t
    with cf.ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(one, range(n)))
    el = time.time() - t0
    codes = {}
    for c, _ in res:
        codes[c] = codes.get(c, 0) + 1
    return {"requisicoes": n, "tempo_s": round(el, 2), "req_por_s": round(n / el, 1), "codigos": codes,
            "latencia_media_s": round(sum(l for _, l in res) / n, 2)}


def dukascopy_download(root, symbol, start, end, price_divisor=1000, workers=16, log=print,
                       progress=None, should_stop=None, batch_days=5, force=False, rate0=8.0, rate_max=30.0, cool=1.0):
    """Download rapido e verificado da Dukascopy.
    - Concorrencia entre dias (pool unico, conexoes reaproveitadas) com ajuste automatico se o servidor limitar.
    - Pre-busca do proximo lote enquanto processa o atual.
    - Retomada: dias completos e sem suspeita sao pulados; .bi5 originais ja baixados nao sao rebaixados.
    - Precisao: cada hora e decodificada e validada; SHA-256 de cada .bi5 original fica no manifesto;
      dia com hora que falhou ou com mais de 1 buraco no meio e marcado SUSPEITO. Nada e preenchido ou estimado."""
    orig = os.path.join(root, "01_DATA", "RAW_TICKS", "_original", "dukascopy", symbol)
    all_days = [d for d in pd.date_range(start, end, freq="D", tz="UTC", inclusive="left") if d.dayofweek != 5]
    man = tick_store.read_manifest(root, symbol, "dukascopy") or {}
    dstat = man.get("day_status", {})
    todo = []
    for d in all_days:
        st = dstat.get(f"{d:%Y-%m-%d}")
        if (not force) and st and not st.get("suspect") and st.get("hours_failed", 1) == 0:
            continue
        todo.append(d)
    n_total, skipped = len(all_days), len(all_days) - len(todo)
    gate = _Gate(workers, rate0, rate_max, cool)
    session = _make_session(workers + 2)
    failed, tot_ticks, tot_bytes, t0, done_days = [], 0, 0, time.time(), skipped
    lock = threading.Lock()

    def get(ts):
        if ts.dayofweek == 6 and ts.hour < 20:       # domingo antes de 20h UTC: mercado do ouro fechado
            return ts, b"", "fechado", True
        p = os.path.join(orig, f"{ts:%Y}", f"{ts:%m}", f"{ts:%d}", f"{ts:%H}h_ticks.bi5")
        if os.path.exists(p):
            with open(p, "rb") as f:
                raw = f.read()
            df, probs = check_hour(raw, int(ts.timestamp() * 1000), price_divisor)
            if df is not None and not probs:
                return ts, raw, "ok", True
            os.remove(p)                       # arquivo local ruim: rebaixa
        ts, raw, st = _fetch_hour(symbol, ts, session=session, gate=gate)
        if raw:                                # confere antes de gravar; 1 nova tentativa se corrompido
            df, probs = check_hour(raw, int(ts.timestamp() * 1000), price_divisor)
            if df is None or probs:
                ts, raw, st = _fetch_hour(symbol, ts, session=session, gate=gate)
                df, probs = check_hour(raw, int(ts.timestamp() * 1000), price_divisor) if raw else (None, [])
                if raw and (df is None or probs):
                    return ts, None, f"dados invalidos: {probs}", False
        return ts, raw, st, False

    batches = [todo[i:i + batch_days] for i in range(0, len(todo), batch_days)]
    with cf.ThreadPoolExecutor(workers + 2) as ex:
        def submit(batch):
            return [(d, [ex.submit(get, d + pd.Timedelta(hours=h)) for h in range(24)]) for d in batch]
        nxt = submit(batches[0]) if batches else []
        for bi in range(len(batches)):
            cur, nxt = nxt, (submit(batches[bi + 1]) if bi + 1 < len(batches) else [])
            for day, futs in cur:
                if should_stop and should_stop():
                    for _, fl in cur + nxt:
                        for f in fl:
                            f.cancel()
                    return failed
                parts, ok_h, empty_h, fail_h, shas, ok_set = [], 0, 0, 0, {}, set()
                for fu in futs:
                    ts, raw, st, cached = fu.result()
                    if raw is None:
                        fail_h += 1
                        failed.append((str(ts), st))
                    elif not raw:
                        empty_h += 1
                    else:
                        pdir = os.path.join(orig, f"{ts:%Y}", f"{ts:%m}", f"{ts:%d}")
                        fp = os.path.join(pdir, f"{ts:%H}h_ticks.bi5")
                        if not cached:
                            os.makedirs(pdir, exist_ok=True)
                            with open(fp, "wb") as f:
                                f.write(raw)
                            tot_bytes += len(raw)
                        shas[f"{ts:%H}"] = hashlib.sha256(raw).hexdigest()
                        ok_h += 1
                        ok_set.add(ts.hour)
                        parts.append(check_hour(raw, int(ts.timestamp() * 1000), price_divisor)[0])
                n = sum(len(p) for p in parts)
                # Suspeito = hora que FALHOU ou mais de 1 buraco no meio do dia (pausa diaria normal = 1).
                # Dia util sem nenhum dado (feriado) ou curto (<18h) NAO e suspeito: o servidor respondeu 404.
                holes = len([h for h in range(min(ok_set), max(ok_set) + 1) if h not in ok_set]) if ok_set else 0
                suspect = fail_h > 0 or holes > 1
                short = day.dayofweek < 5 and ok_h < 18
                if parts:
                    df = pd.concat(parts, ignore_index=True)
                    sane_price(df, symbol)
                    tick_store.write_day(root, symbol, "dukascopy", day, df, "real_dukascopy",
                                         {"price_divisor": price_divisor})
                tick_store.set_day_status(root, symbol, "dukascopy", day, {
                    "hours_ok": ok_h, "hours_empty": empty_h, "hours_failed": fail_h, "suspect": bool(suspect),
                    "interior_holes": holes, "short_or_no_data": bool(short), "ticks": n, "orig_sha256": shas})
                done_days += 1
                tot_ticks += n
                el = max(time.time() - t0, 1e-6)
                if progress:
                    progress({"day": f"{day:%Y-%m-%d}", "i": done_days, "n": n_total, "skipped": skipped,
                              "ticks_total": tot_ticks, "hours_failed_total": len(failed), "suspect": bool(suspect),
                              "day_ticks": n, "mb": round(tot_bytes / 1e6, 1), "mbps": round(tot_bytes / 1e6 / el, 2),
                              "concurrency": round(gate.rate, 1), "throttles": gate.throttles,
                              "eta_s": round(el / max(done_days - skipped, 1) * (n_total - done_days))})
                log(f"{day:%Y-%m-%d} {day:%a} ticks={n:,} horas ok={ok_h} vazias={empty_h} falhas={fail_h}"
                    + ("  <-- SUSPEITO (rode de novo)" if suspect else ""))
    return failed


def verify_downloads(root, symbol, start=None, end=None):
    """Reconfere os .bi5 originais contra o SHA-256 do manifesto e o numero de ticks do Parquet.
    Retorna lista de divergencias (vazia = tudo confere)."""
    man = tick_store.read_manifest(root, symbol, "dukascopy") or {}
    orig = os.path.join(root, "01_DATA", "RAW_TICKS", "_original", "dukascopy", symbol)
    bad = []
    for day, st in man.get("day_status", {}).items():
        if (start and day < str(start)[:10]) or (end and day >= str(end)[:10]):
            continue
        y, m, d = day.split("-")
        n = 0
        for hh, sha in st.get("orig_sha256", {}).items():
            fp = os.path.join(orig, y, m, d, f"{hh}h_ticks.bi5")
            if not os.path.exists(fp):
                bad.append((day, hh, "arquivo ausente"))
                continue
            raw = open(fp, "rb").read()
            if hashlib.sha256(raw).hexdigest() != sha:
                bad.append((day, hh, "sha256 diferente"))
            ts = pd.Timestamp(f"{day} {hh}:00", tz="UTC")
            df, probs = check_hour(raw, int(ts.timestamp() * 1000), man.get("price_divisor", 1000))
            n += 0 if df is None else len(df)
        if st.get("ticks") is not None and n != st["ticks"]:
            bad.append((day, "-", f"ticks {n} != {st['ticks']}"))
    return bad


def sane_price(df, symbol):
    """Trava de sanidade: ouro deve estar numa faixa plausivel; senao o divisor esta errado."""
    if symbol.startswith("XAU") and len(df):
        m = float(df.bid.median())
        if not (200 <= m <= 20000):
            raise ValueError(f"preco mediano {m} implausivel para ouro: confira price_divisor")


def server_offset_hours(ts_utc_naive_server, cfg_offset):
    """Offset (horas) servidor->UTC para cada instante. cfg_offset do market_config.
    mode fixed: sempre winter_hours. mode us_dst: verao entre 2o domingo de marco e 1o domingo de novembro."""
    w, s = cfg_offset["winter_hours"], cfg_offset["summer_hours"]
    if cfg_offset.get("mode") == "fixed":
        return pd.Series(w, index=ts_utc_naive_server.index if hasattr(ts_utc_naive_server, "index") else None)
    t = pd.DatetimeIndex(ts_utc_naive_server)
    out = np.full(len(t), w, dtype=float)
    for y in np.unique(t.year):
        mar = pd.Timestamp(f"{y}-03-01")
        d2 = mar + pd.Timedelta(days=(6 - mar.dayofweek) % 7 + 7)  # 2o domingo de marco
        nov = pd.Timestamp(f"{y}-11-01")
        d1 = nov + pd.Timedelta(days=(6 - nov.dayofweek) % 7)      # 1o domingo de novembro
        out[(t >= d2 + pd.Timedelta(hours=2)) & (t < d1 + pd.Timedelta(hours=2)) & (t.year == y)] = s
    return out


def import_mt5_csv(root, symbol, csv_path, market_cfg, source="hfm_mt5", chunksize=5_000_000,
                   utc_shift_hours_override=None, log=print):
    """CSV do ExportTicks.mq5: time_msc,bid,ask,flags (time_msc em HORA DO SERVIDOR).
    Converte para UTC pela regra de market_config.server_utc_offset (ou override fixo)."""
    leftover = None
    for chunk in pd.read_csv(csv_path, chunksize=chunksize, dtype={"time_msc": np.int64}):
        chunk = chunk[(chunk.bid > 0) & (chunk.ask > 0)]
        srv = pd.to_datetime(chunk.time_msc, unit="ms")
        if utc_shift_hours_override is not None:
            off = np.full(len(chunk), float(utc_shift_hours_override))
        else:
            off = np.asarray(server_offset_hours(srv, market_cfg["server_utc_offset"]))
        t_utc = chunk.time_msc.to_numpy() - (off * 3_600_000).astype(np.int64)
        df = pd.DataFrame({"t_ms": t_utc, "bid": chunk.bid.to_numpy(), "ask": chunk.ask.to_numpy()})
        if leftover is not None:
            df = pd.concat([leftover, df], ignore_index=True)
        day = pd.to_datetime(df.t_ms, unit="ms").dt.normalize()
        last = day.iloc[-1]
        leftover = df[day == last]
        for d, g in df[day != last].groupby(day[day != last]):
            tick_store.write_day(root, symbol, source, d, g, "real_broker_mt5",
                                 {"server_utc_offset": market_cfg["server_utc_offset"]})
            log(f"{d:%Y-%m-%d} {len(g)} ticks")
    if leftover is not None and len(leftover):
        d = pd.to_datetime(leftover.t_ms.iloc[0], unit="ms").normalize()
        tick_store.write_day(root, symbol, source, d, leftover, "real_broker_mt5",
                             {"server_utc_offset": market_cfg["server_utc_offset"]})


def _minute_mid(t_ms, bid, ask):
    s = pd.Series((np.asarray(bid) + np.asarray(ask)) / 2, index=pd.to_datetime(np.asarray(t_ms) // 60000 * 60000, unit="ms"))
    return s.groupby(level=0).last()


def align_check(t_a, bid_a, ask_a, t_b, bid_b, ask_b, offsets=range(-4, 5)):
    """Compara duas fontes reais (ex.: HFM em UTC presumido vs Dukascopy) deslocando A em horas inteiras.
    O menor erro medio indica o fuso correto. Retorna {offset_h: erro_medio_USD}. Offset 0 deve ser o melhor
    se a conversao para UTC estiver certa."""
    a = _minute_mid(t_a, bid_a, ask_a)
    b = _minute_mid(t_b, bid_b, ask_b)
    res = {}
    for h in offsets:
        sh = a.copy()
        sh.index = sh.index + pd.Timedelta(hours=h)
        j = pd.concat([sh, b], axis=1, join="inner").dropna()
        if len(j) > 30:
            res[h] = float((j.iloc[:, 0] - j.iloc[:, 1]).abs().mean())
    return res
