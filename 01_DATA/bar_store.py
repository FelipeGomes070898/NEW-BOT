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

BAR_PROVENANCE = {"hfm_m1": "real_broker_mt5_candles_M1", "hfm_1s": "real_broker_mt5_bars_1s"}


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


def import_hfm_m1(root, symbol, csv_path, market_cfg, log=print):
    """CSV: datetime(YYYY.MM.DD HH:MM, hora do SERVIDOR), open, high, low, close, tickvol, spread(pontos)."""
    df = pd.read_csv(csv_path)
    srv = pd.to_datetime(df["datetime"], format="%Y.%m.%d %H:%M")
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
    man = _save(root, symbol, "hfm_m1", {"t": t, "o": o, "h": h, "l": l, "c": c,
                                         "spread": df["spread"].to_numpy().astype(np.int32)},
                {"resolution": "M1", "server_utc_offset": market_cfg["server_utc_offset"],
                 "source_file": os.path.basename(csv_path)})
    log(f"M1 HFM: {man['n_bars']:,} velas, {pd.to_datetime(man['t_first'], unit='ms'):%Y-%m-%d} a "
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
        if source == "hfm_m1":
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
