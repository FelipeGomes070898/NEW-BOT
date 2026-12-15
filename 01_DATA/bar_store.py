"""Dados REAIS da HFM em resolucao de BARRA (nao sao ticks): velas M1 e barras de 1 segundo com bid/ask.
Vem do sistema antigo (export do MT5 da propria HFM). Ficam em 01_DATA/RAW_CANDLES/<simbolo>/<fonte>/ com SHA-256.
Servem para PRE-TRIAGEM e conferencia; a APROVACAO continua exigindo teste tick a tick."""
import hashlib
import json
import os
import numpy as np
import pandas as pd
import bootstrap  # noqa
import importers
import tick_store

BAR_PROVENANCE = {"hfm_m1": "real_broker_mt5_candles_M1", "hfm_1s": "real_broker_mt5_bars_1s",
                  "master_m1": "real_candles_M1_hfm_plus_dukascopy_extension"}


def _dir(root, symbol, source):
    return os.path.join(root, "01_DATA", "RAW_CANDLES", symbol, source)


def _sha(path):
    return tick_store.sha256_file(path)


def _save(root, symbol, source, arrays, extra):
    d = _dir(root, symbol, source)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "bars.npz")
    np.savez_compressed(p, **arrays)
    t = arrays["t"]
    man = {"symbol": symbol, "source": source, "provenance": BAR_PROVENANCE[source], "n_bars": int(len(t)),
           "t_first": int(t[0]), "t_last": int(t[-1]), "sha256": _sha(p), **extra}
    with open(os.path.join(d, "manifest.json"), "w") as f:
        json.dump(man, f, indent=1)
    return man


def _read_m1_csv(csv_path):
    df = pd.read_csv(csv_path, sep=None, engine="python")
    df.columns = [str(c).strip().strip("<>").lower() for c in df.columns]
    if "datetime" not in df.columns and {"date", "time"} <= set(df.columns):
        df["datetime"] = df["date"].astype(str) + " " + df["time"].astype(str).str.slice(0, 5)
    need = {"datetime", "open", "high", "low", "close"}
    if not need <= set(df.columns):
        raise ValueError(f"CSV M1 sem as colunas {sorted(need - set(df.columns))}; colunas encontradas: {list(df.columns)}")
    if "spread" not in df.columns:
        raise ValueError("CSV M1 sem a coluna 'spread' (em pontos): sem ela o custo real nao pode ser simulado")
    return df


def import_hfm_m1(root, symbol, csv_path, market_cfg, log=print, merge=True):
    """CSV: datetime(YYYY.MM.DD HH:MM, hora do SERVIDOR), open, high, low, close, [tickvol], spread(pontos).
    merge=True ACRESCENTA ao M1 ja importado (linhas novas; em horario repetido vale o arquivo novo)."""
    df = _read_m1_csv(csv_path)
    fmt = "%Y.%m.%d %H:%M" if df["datetime"].astype(str).str.contains(r"\.").iloc[0] else None
    srv = pd.to_datetime(df["datetime"], format=fmt)
    if srv.duplicated().any() or not srv.is_monotonic_increasing:
        raise ValueError("CSV M1 fora de ordem ou com horarios duplicados")
    off = np.asarray(importers.server_offset_hours(srv, market_cfg["server_utc_offset"]))
    ms = ((srv - pd.Timestamp("1970-01-01")) // pd.Timedelta(milliseconds=1)).to_numpy().astype(np.int64)   # independe da unidade interna do pandas
    t = (ms - (off * 3_600_000).astype(np.int64)).astype(np.int64)
    if (np.diff(t) <= 0).any():
        # mudanca de horario de verao pode repetir/inverter 1h: remove SO duplicatas exatas, nunca inventa barras
        keep = np.concatenate(([True], np.diff(t) > 0))
        log(f"aviso: {int((~keep).sum())} barras removidas por sobreposicao na mudanca de horario")
        df, t = df[keep], t[keep]
    sc = 10 ** int(market_cfg["digits"])
    o, h, l, c = (np.rint(df[k].to_numpy() * sc).astype(np.int32) for k in ("open", "high", "low", "close"))
    if ((h < np.maximum(o, c)) | (l > np.minimum(o, c))).any():
        raise ValueError("velas M1 com OHLC inconsistente")
    new = {"t": t, "o": o, "h": h, "l": l, "c": c, "spread": df["spread"].to_numpy().astype(np.int32)}
    added = len(t)
    prev = os.path.join(_dir(root, symbol, "hfm_m1"), "bars.npz")
    if merge and os.path.exists(prev):
        z = np.load(prev)
        old = {k: z[k] for k in new}
        allt = np.concatenate([old["t"], new["t"]])
        order = np.argsort(allt, kind="stable")
        arr = {k: np.concatenate([old[k], new[k]])[order] for k in new}
        t_sorted = arr["t"]
        last = np.concatenate([t_sorted[1:] != t_sorted[:-1], [True]])      # em repeticao fica a ULTIMA (a do arquivo novo)
        arr = {k: v[last] for k, v in arr.items()}
        added = len(arr["t"]) - len(old["t"])
        new = arr
    man = _save(root, symbol, "hfm_m1", new,
                {"resolution": "M1", "server_utc_offset": market_cfg["server_utc_offset"],
                 "source_file": os.path.basename(csv_path)})
    log(f"M1 HFM: {man['n_bars']:,} velas ({added:+,} novas), {pd.to_datetime(man['t_first'], unit='ms'):%Y-%m-%d} a "
        f"{pd.to_datetime(man['t_last'], unit='ms'):%Y-%m-%d} (UTC)")
    return man


def import_hfm_1s(root, symbol, npz_path, market_cfg, log=print):
    """npz do sistema antigo: s (epoch s, hora do servidor), bo/bh/bl/bc (bid) e ao/ah/al/ac (ask) por segundo."""
    z = np.load(npz_path)
    srv = pd.to_datetime(z["s"], unit="s")
    off = np.asarray(importers.server_offset_hours(srv, market_cfg["server_utc_offset"]))
    t = (z["s"].astype(np.int64) * 1000 - (off * 3_600_000).astype(np.int64)).astype(np.int64)
    if (np.diff(t) <= 0).any():
        raise ValueError("barras de 1s fora de ordem")
    sc = 10 ** int(market_cfg["digits"])
    arr = {"t": t}
    for k in ("bo", "bh", "bl", "bc", "ao", "ah", "al", "ac"):
        arr[k] = np.rint(z[k] * sc).astype(np.int32)
    if (arr["bh"] < arr["bl"]).any() or (arr["ao"] < arr["bo"]).any():
        raise ValueError("barras de 1s inconsistentes (bid>ask ou high<low)")
    man = _save(root, symbol, "hfm_1s", arr, {"resolution": "S1", "server_utc_offset": market_cfg["server_utc_offset"],
                                              "source_file": os.path.basename(npz_path)})
    log(f"1s HFM: {man['n_bars']:,} barras, {pd.to_datetime(man['t_first'], unit='ms'):%Y-%m-%d} a "
        f"{pd.to_datetime(man['t_last'], unit='ms'):%Y-%m-%d} (UTC)")
    return man


class BaseBars:
    """Barras-base reais em pontos inteiros. Sempre tem bid OHLC e ask OHLC (M1: ask = bid + spread da vela)."""

    def __init__(self, t, bo, bh, bl, bc, ao, ah, al, ac, point, meta):
        self.t, self.bo, self.bh, self.bl, self.bc = t, bo, bh, bl, bc
        self.ao, self.ah, self.al, self.ac = ao, ah, al, ac
        self.point, self.meta = point, meta

    def __len__(self):
        return len(self.t)

    @classmethod
    def load(cls, root, symbol, source, digits):
        d = _dir(root, symbol, source)
        with open(os.path.join(d, "manifest.json")) as f:
            man = json.load(f)
        p = os.path.join(d, "bars.npz")
        if _sha(p) != man["sha256"]:
            raise RuntimeError(f"arquivo de barras {source} com checksum divergente")
        z = np.load(p)
        if source in ("hfm_m1", "master_m1"):
            sp = z["spread"].astype(np.int32)
            o, h, l, c = (z[k].astype(np.int32) for k in "ohlc")
            return cls(z["t"], o, h, l, c, o + sp, h + sp, l + sp, c + sp, 10.0 ** -digits, man)
        return cls(z["t"], *(z[k] for k in ("bo", "bh", "bl", "bc", "ao", "ah", "al", "ac")), 10.0 ** -digits, man)

    def slice_ms(self, a, b):
        i0, i1 = int(np.searchsorted(self.t, a, "left")), int(np.searchsorted(self.t, b, "left"))
        s = slice(i0, i1)
        return BaseBars(self.t[s], self.bo[s], self.bh[s], self.bl[s], self.bc[s], self.ao[s], self.ah[s],
                        self.al[s], self.ac[s], self.point, self.meta)


def available(root, symbol):
    out = {}
    for s in BAR_PROVENANCE:
        p = os.path.join(_dir(root, symbol, s), "manifest.json")
        if os.path.exists(p):
            with open(p) as f:
                out[s] = json.load(f)
    return out


def build_master(root, symbol, digits, log=print):
    """Historico M1 unico: HFM (fonte principal) + EXTENSAO com velas M1 feitas dos ticks reais da Dukascopy
    SOMENTE nos periodos que a HFM nao cobre (antes do 1o ou depois do ultimo candle HFM). Cada barra guarda de onde veio
    (seg: 0=HFM, 1=Dukascopy). Dias incompletos da Dukascopy ficam de fora. Pode ser refeito a qualquer momento."""
    import bars as bars_mod
    if "hfm_m1" not in available(root, symbol):
        raise FileNotFoundError("importe o M1 da HFM primeiro (celula 4C)")
    hf = BaseBars.load(root, symbol, "hfm_m1", digits)
    sp_hf = (hf.ao - hf.bo).astype(np.int32)
    parts = [dict(t=hf.t, o=hf.bo, h=hf.bh, l=hf.bl, c=hf.bc, spread=sp_hf, seg=np.zeros(len(hf), np.int8))]
    added_before = added_after = 0
    man = tick_store.read_manifest(root, symbol, "dukascopy")
    if man and man.get("files"):
        meta_p = os.path.join(tick_store.processed_dir(root, symbol, "dukascopy"), "meta.json")
        n_ticks = sum(v["n_ticks"] for v in man["files"].values())
        ok_cache = False
        if os.path.exists(meta_p):
            with open(meta_p) as f:
                ok_cache = json.load(f).get("n_ticks") == n_ticks
        if not ok_cache:
            tick_store.build_processed(root, symbol, "dukascopy", digits)
        ds = tick_store.TickDataset.load(root, symbol, "dukascopy")
        b = bars_mod.build_bars(np.asarray(ds.t), np.asarray(ds.bid), np.asarray(ds.ask), "M1")
        t = b["time"].astype(np.int64)
        bad_days = {d for d, v in man.get("day_status", {}).items() if v.get("suspect")}
        if bad_days:
            day = pd.to_datetime(t, unit="ms").strftime("%Y-%m-%d")
            okm = ~np.isin(np.asarray(day), list(bad_days))
        else:
            okm = np.ones(len(t), bool)
        pre = okm & (t < hf.t[0])
        post = okm & (t > hf.t[-1])
        for m_, seg in ((pre, "antes"), (post, "depois")):
            if m_.any():
                parts.append(dict(t=t[m_], o=np.rint(b["open"][m_]).astype(np.int32), h=np.rint(b["high"][m_]).astype(np.int32),
                                  l=np.rint(b["low"][m_]).astype(np.int32), c=np.rint(b["close"][m_]).astype(np.int32),
                                  spread=np.rint(b["spread"][m_]).astype(np.int32), seg=np.ones(int(m_.sum()), np.int8)))
        added_before, added_after = int(pre.sum()), int(post.sum())
    cat = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    order = np.argsort(cat["t"], kind="stable")
    cat = {k: v[order] for k, v in cat.items()}
    mm = _save(root, symbol, "master_m1", cat,
               {"resolution": "M1", "segments": {"hfm": int((cat["seg"] == 0).sum()), "dukascopy_antes": added_before,
                                                 "dukascopy_depois": added_after},
                "mixed_sources": bool(added_before or added_after)})
    log(f"historico M1 unico: {mm['n_bars']:,} velas | HFM {mm['segments']['hfm']:,} + Dukascopy antes {added_before:,} + depois {added_after:,}")
    return mm


def inventory_entries(root, symbol):
    """Entradas no mesmo formato do inventario de ticks (o painel mostra 'velas' no lugar de 'ticks')."""
    out = []
    for src, man in available(root, symbol).items():
        t0, t1 = man["t_first"], man["t_last"]
        days = max(1, int((t1 - t0) // 86_400_000))
        z = np.load(os.path.join(_dir(root, symbol, src), "bars.npz"))
        ym = pd.to_datetime(z["t"], unit="ms").strftime("%Y-%m")
        u, cnt = np.unique(np.asarray(ym), return_counts=True)
        months = [{"ym": a, "days": 0, "ticks": int(b), "suspect": 0} for a, b in zip(u, cnt)]
        out.append({"source": src, "kind": "bars", "provenance": man["provenance"] + " (RESOLUCAO DE VELA - preliminar)",
                    "files": 1, "days": days, "ticks": man["n_bars"], "size_bytes": os.path.getsize(os.path.join(_dir(root, symbol, src), "bars.npz")),
                    "orig_bytes": 0, "t_first": t0, "t_last": t1, "months": months, "suspect_days": [], "processed_ok": True,
                    "resolution": man.get("resolution"), "mixed_sources": man.get("mixed_sources", False)})
    return out


def sync_dir(root, symbol, folder, to_folder=True, log=print):
    """Copia os arquivos de barras entre o disco do Colab e uma pasta persistente (ex.: Google Drive)."""
    import shutil
    a = os.path.join(root, "01_DATA", "RAW_CANDLES", symbol)
    b = os.path.join(folder, "RAW_CANDLES", symbol)
    src, dst = (a, b) if to_folder else (b, a)
    if not os.path.isdir(src):
        return 0
    n = 0
    for sub in os.listdir(src):
        shutil.copytree(os.path.join(src, sub), os.path.join(dst, sub), dirs_exist_ok=True)
        n += 1
    log(f"{n} conjunto(s) de barras {'salvos em' if to_folder else 'restaurados de'} {folder}")
    return n
