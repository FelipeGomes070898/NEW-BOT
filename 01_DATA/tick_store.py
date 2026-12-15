"""Armazenamento de ticks REAIS: Parquet particionado (ano/mes/dia) + cache binario
memory-mapped para o backtester. Recusa dados de procedencia simulada."""
import hashlib
import json
import os
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import bootstrap  # noqa

FORBIDDEN_PROVENANCE = {"synthetic", "simulated", "interpolated", "generated", "synthetic_test_only"}
SCHEMA = pa.schema([("t_ms", pa.int64()), ("bid", pa.float64()), ("ask", pa.float64())])


class FakeDataError(RuntimeError):
    pass


def sha256_file(path, block=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(block)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def source_dir(root, symbol, source):
    return os.path.join(root, "01_DATA", "RAW_TICKS", symbol, source)


def _manifest_path(root, symbol, source):
    return os.path.join(source_dir(root, symbol, source), "_manifest.json")


def read_manifest(root, symbol, source):
    p = _manifest_path(root, symbol, source)
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return None


def write_day(root, symbol, source, day, df, provenance, extra=None):
    """Grava um dia (UTC) de ticks. df: colunas t_ms (UTC, int64), bid, ask.
    Nao altera valores; apenas ordena por tempo (estavel) e registra checksum."""
    if provenance.lower() in FORBIDDEN_PROVENANCE:
        raise FakeDataError(f"procedencia '{provenance}' nao permitida para dados de mercado")
    if df.empty:
        return None
    d = pd.Timestamp(day)
    sdir = os.path.join(source_dir(root, symbol, source), f"year={d.year}", f"month={d.month:02d}")
    os.makedirs(sdir, exist_ok=True)
    path = os.path.join(sdir, f"{d:%Y-%m-%d}.parquet")
    df = df[["t_ms", "bid", "ask"]].sort_values("t_ms", kind="stable")
    pq.write_table(pa.Table.from_pandas(df, schema=SCHEMA, preserve_index=False), path, compression="zstd")
    man = read_manifest(root, symbol, source) or {"symbol": symbol, "source": source,
                                                 "provenance": provenance, "files": {}}
    man["provenance"] = provenance
    if extra:
        man.update(extra)
    man["files"][os.path.relpath(path, source_dir(root, symbol, source))] = {
        "sha256": sha256_file(path), "n_ticks": int(len(df)),
        "t_first": int(df.t_ms.iloc[0]), "t_last": int(df.t_ms.iloc[-1])}
    with open(_manifest_path(root, symbol, source), "w") as f:
        json.dump(man, f, indent=1)
    return path


def set_day_status(root, symbol, source, day, status):
    """Registra no manifesto a completude de cada dia (horas ok/vazias/falhas, suspeito)."""
    man = read_manifest(root, symbol, source) or {"symbol": symbol, "source": source, "provenance": "real_dukascopy",
                                                 "files": {}}
    man.setdefault("day_status", {})[f"{pd.Timestamp(day):%Y-%m-%d}"] = status
    os.makedirs(source_dir(root, symbol, source), exist_ok=True)
    with open(_manifest_path(root, symbol, source), "w") as f:
        json.dump(man, f, indent=1)


def verify_integrity(root, symbol, source):
    """Reconfere checksums de todos os arquivos. Retorna lista de arquivos corrompidos/ausentes."""
    man = read_manifest(root, symbol, source)
    if not man:
        return ["manifesto ausente"]
    bad = []
    base = source_dir(root, symbol, source)
    for rel, info in man["files"].items():
        p = os.path.join(base, rel)
        if not os.path.exists(p) or sha256_file(p) != info["sha256"]:
            bad.append(rel)
    return bad


def processed_dir(root, symbol, source):
    return os.path.join(root, "01_DATA", "PROCESSED", symbol, source)


def build_processed(root, symbol, source, digits):
    """Converte o Parquet em arrays binarios (int64 ms, int32 bid/ask em pontos)
    para leitura mmap. Mantem o Parquet original intacto."""
    man = read_manifest(root, symbol, source)
    if not man:
        raise FileNotFoundError("nenhum dado importado para essa fonte")
    if man["provenance"].lower() in FORBIDDEN_PROVENANCE:
        raise FakeDataError("manifesto marca procedencia simulada")
    bad = verify_integrity(root, symbol, source)
    if bad:
        raise RuntimeError(f"arquivos com checksum divergente: {bad[:5]}")
    base = source_dir(root, symbol, source)
    files = sorted(man["files"], key=lambda r: man["files"][r]["t_first"])
    n = sum(man["files"][r]["n_ticks"] for r in files)
    out = processed_dir(root, symbol, source)
    os.makedirs(out, exist_ok=True)
    scale = 10 ** digits
    t = np.lib.format.open_memmap(os.path.join(out, "t.npy"), "w+", np.int64, (n,))
    b = np.lib.format.open_memmap(os.path.join(out, "bid.npy"), "w+", np.int32, (n,))
    a = np.lib.format.open_memmap(os.path.join(out, "ask.npy"), "w+", np.int32, (n,))
    i = 0
    last_t = -1
    for rel in files:
        df = pq.read_table(os.path.join(base, rel)).to_pandas()
        tm = df.t_ms.to_numpy()
        if tm[0] < last_t:
            raise RuntimeError(f"arquivos sobrepostos no tempo: {rel}")
        last_t = tm[-1]
        k = len(df)
        t[i:i + k] = tm
        b[i:i + k] = np.rint(df.bid.to_numpy() * scale).astype(np.int32)
        a[i:i + k] = np.rint(df.ask.to_numpy() * scale).astype(np.int32)
        i += k
    t.flush(); b.flush(); a.flush()
    meta = {"symbol": symbol, "source": source, "provenance": man["provenance"], "digits": digits,
            "n_ticks": int(n), "t_first": int(t[0]), "t_last": int(t[-1])}
    with open(os.path.join(out, "meta.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


class TickDataset:
    """Visao mmap somente-leitura dos ticks. Recusa dados simulados."""

    def __init__(self, t_ms, bid_pts, ask_pts, point, meta=None, _test_only=False):
        meta = meta or {}
        prov = str(meta.get("provenance", "unknown")).lower()
        if prov in FORBIDDEN_PROVENANCE and not _test_only:
            raise FakeDataError("TickDataset recusou dados com procedencia simulada")
        self.t, self.bid, self.ask, self.point, self.meta = t_ms, bid_pts, ask_pts, point, meta

    @classmethod
    def load(cls, root, symbol, source):
        d = processed_dir(root, symbol, source)
        with open(os.path.join(d, "meta.json")) as f:
            meta = json.load(f)
        t = np.load(os.path.join(d, "t.npy"), mmap_mode="r")
        b = np.load(os.path.join(d, "bid.npy"), mmap_mode="r")
        a = np.load(os.path.join(d, "ask.npy"), mmap_mode="r")
        return cls(t, b, a, 10.0 ** -meta["digits"], meta)

    def __len__(self):
        return len(self.t)

    def slice_ms(self, start_ms, end_ms):
        i0 = int(np.searchsorted(self.t, start_ms, "left"))
        i1 = int(np.searchsorted(self.t, end_ms, "left"))
        return TickDataset(self.t[i0:i1], self.bid[i0:i1], self.ask[i0:i1], self.point,
                           self.meta, _test_only=True)

    def n_days(self):
        if len(self.t) == 0:
            return 0
        return int(len(np.unique(np.asarray(self.t[::max(1, len(self.t) // 200000)]) // 86_400_000)))
