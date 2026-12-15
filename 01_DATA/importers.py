"""Importadores de ticks REAIS.
 - Dukascopy (.bi5 via datafeed publico): preserva o arquivo original e converte.
 - Export do MT5 da HFM (CSV gerado pelo script ExportTicks.mq5).
Horas sem dados NAO sao preenchidas; ficam como lacuna registrada."""
import concurrent.futures as cf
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


def _fetch_hour(sym, ts, retries=5):
    """Retorna (ts, bytes|None, status). status: 'ok' | '404' | erro. Reintenta com espera crescente
    (429/5xx/rede). 404 = hora sem dados no servidor (normal no fim de semana e na pausa diaria)."""
    import time
    url = DUKA_URL.format(sym=sym, y=ts.year, m=ts.month - 1, d=ts.day, h=ts.hour)  # mes 0-based
    err = ""
    for k in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                        timeout=30) as r:
                return ts, r.read(), "ok"
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return ts, b"", "404"
            err = f"HTTP {e.code}"
        except Exception as e:  # noqa
            err = repr(e)[:80]
        time.sleep(1.5 * (k + 1))
    return ts, None, err


def diagnose_dukascopy(symbol="XAUUSD", day="2025-08-05", hour=12, price_divisor=1000):
    """Teste rapido de 1 hora: status HTTP, bytes, ticks e preco mediano (confere o divisor)."""
    ts = pd.Timestamp(f"{day} {hour:02d}:00", tz="UTC")
    _, raw, st = _fetch_hour(symbol, ts, retries=2)
    out = {"hora": str(ts), "status": st, "bytes": None if raw is None else len(raw)}
    if raw:
        df = decode_bi5(raw, int(ts.timestamp() * 1000), price_divisor)
        out.update(ticks=len(df), bid_mediano=float(df.bid.median()), spread_mediano=float((df.ask - df.bid).median()))
    return out


def dukascopy_download(root, symbol, start, end, price_divisor=1000, workers=4, log=print,
                       progress=None, should_stop=None):
    """Baixa [start, end) por dia (UTC). Guarda o .bi5 original (e reaproveita se ja existe: retomada).
    Registra por dia: horas ok / vazias(404) / falhas. Dia de semana com poucas horas e marcado SUSPEITO.
    Nada e preenchido ou estimado. Repita a celula para completar horas que falharam."""
    orig = os.path.join(root, "01_DATA", "RAW_TICKS", "_original", "dukascopy", symbol)
    days = pd.date_range(start, end, freq="D", tz="UTC", inclusive="left")
    failed = []
    tot_ticks, i_day = 0, 0
    for day in days:
        i_day += 1
        if should_stop and should_stop():
            break
        if day.dayofweek == 5:  # sabado: mercado fechado
            continue
        hours = [day + pd.Timedelta(hours=h) for h in range(24)]
        parts, ok_h, empty_h, fail_h = [], 0, 0, 0

        def get(ts):
            p = os.path.join(orig, f"{ts:%Y}", f"{ts:%m}", f"{ts:%d}", f"{ts:%H}h_ticks.bi5")
            if os.path.exists(p):                      # ja baixado antes
                with open(p, "rb") as f:
                    return ts, f.read(), "ok"
            return _fetch_hour(symbol, ts)

        with cf.ThreadPoolExecutor(workers) as ex:
            for ts, raw, st in ex.map(get, hours):
                if raw is None:
                    fail_h += 1
                    failed.append((str(ts), st))
                    continue
                if not raw:
                    empty_h += 1
                    continue
                p = os.path.join(orig, f"{ts:%Y}", f"{ts:%m}", f"{ts:%d}")
                os.makedirs(p, exist_ok=True)
                fp = os.path.join(p, f"{ts:%H}h_ticks.bi5")
                if not os.path.exists(fp):
                    with open(fp, "wb") as f:
                        f.write(raw)
                ok_h += 1
                parts.append(decode_bi5(raw, int(ts.timestamp() * 1000), price_divisor))
        n = sum(len(p) for p in parts)
        suspect = day.dayofweek < 5 and (fail_h > 0 or ok_h < 18)
        if parts:
            df = pd.concat(parts, ignore_index=True)
            sane_price(df, symbol)
            tick_store.write_day(root, symbol, "dukascopy", day, df, "real_dukascopy", {"price_divisor": price_divisor})
        tick_store.set_day_status(root, symbol, "dukascopy", day, {"hours_ok": ok_h, "hours_empty": empty_h,
                                                                  "hours_failed": fail_h, "suspect": bool(suspect)})
        tot_ticks += n
        if progress:
            progress({"day": f"{day:%Y-%m-%d}", "i": i_day, "n": len(days), "ticks_total": tot_ticks,
                      "hours_failed_total": len(failed), "suspect": bool(suspect), "day_ticks": n})
        log(f"{day:%Y-%m-%d} {day:%a} ticks={n:,} horas ok={ok_h} vazias={empty_h} falhas={fail_h}"
            + ("  <-- SUSPEITO (incompleto: rode a celula de novo)" if suspect else ""))
    return failed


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
