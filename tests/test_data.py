import lzma
import struct
import numpy as np
import pandas as pd
import pytest
import bootstrap  # noqa
import tick_store
import importers
import validators
import monte_carlo
import walk_forward as wf
from helpers import synthetic_ticks


def test_fake_provenance_is_refused(tmp_path):
    df = pd.DataFrame({"t_ms": [1, 2], "bid": [1.0, 1.1], "ask": [1.1, 1.2]})
    with pytest.raises(tick_store.FakeDataError):
        tick_store.write_day(str(tmp_path), "XAUUSD", "x", "2024-01-01", df, "simulated")
    with pytest.raises(tick_store.FakeDataError):
        tick_store.TickDataset(np.zeros(1), np.zeros(1), np.zeros(1), 0.01, {"provenance": "interpolated"})


def test_decode_bi5_roundtrip():
    recs = [(0, 2000123, 2000023, 1.0, 1.0), (500, 2000200, 2000100, 1.0, 1.0)]
    raw = lzma.compress(b"".join(struct.pack(">IIIff", *r) for r in recs))
    df = importers.decode_bi5(raw, 1_700_000_000_000, 1000)
    assert df.bid.tolist() == [2000.023, 2000.1] and df.ask.tolist() == [2000.123, 2000.2]
    assert df.t_ms.tolist() == [1_700_000_000_000, 1_700_000_000_500]
    assert importers.decode_bi5(b"", 0, 1000).empty


def test_store_roundtrip_integrity_and_processed(tmp_path):
    root = str(tmp_path)
    t, b, a = synthetic_ticks(days=8, step_s=60)
    day = (t // 86_400_000)
    for d in np.unique(day):
        m = day == d
        df = pd.DataFrame({"t_ms": t[m], "bid": b[m] / 100.0, "ask": a[m] / 100.0})
        tick_store.write_day(root, "XAUUSD", "unit", pd.to_datetime(d, unit="D"), df, "real_broker_mt5")
    assert tick_store.verify_integrity(root, "XAUUSD", "unit") == []
    meta = tick_store.build_processed(root, "XAUUSD", "unit", 2)
    ds = tick_store.TickDataset.load(root, "XAUUSD", "unit")
    assert meta["n_ticks"] == len(t) and np.array_equal(ds.t, t) and np.array_equal(ds.bid, b)
    # corrompe um arquivo -> deve ser detectado
    import glob
    f = sorted(glob.glob(str(tmp_path / "01_DATA/RAW_TICKS/XAUUSD/unit/**/*.parquet"), recursive=True))[0]
    open(f, "ab").write(b"x")
    assert tick_store.verify_integrity(root, "XAUUSD", "unit")


def test_validator_flags_problems():
    df = pd.DataFrame({"t_ms": [3000, 1000, 2000, 2000], "bid": [10, 10, 11, 11], "ask": [10.1, 9.9, 11.1, 11.1]})
    r = validators.validate_ticks(df)
    assert r["non_monotonic"] == 1 and r["crossed_ask_lt_bid"] == 1 and r["duplicate_rows"] == 1 and not r["ok"]


def test_server_offset_us_dst():
    idx = pd.to_datetime(["2024-01-15 12:00", "2024-07-15 12:00", "2024-03-09 12:00", "2024-03-11 12:00"])
    off = importers.server_offset_hours(idx, {"mode": "us_dst", "winter_hours": 2, "summer_hours": 3})
    assert list(off) == [2, 3, 2, 3]  # 2o domingo de marco/2024 = dia 10


def test_align_check_finds_shift():
    t, b, a = synthetic_ticks(days=3, step_s=20)
    r = importers.align_check(t + 3_600_000 * 2, b / 100, a / 100, t, b / 100, a / 100)
    assert min(r, key=r.get) == -2


def test_monte_carlo_all_wins_no_ruin_and_losers_ruin():
    ok = monte_carlo.monte_carlo(np.full(100, 0.5), 1.0, n_sims=500)
    assert ok["ruin_prob"] == 0 and ok["prob_loss"] == 0
    bad = monte_carlo.monte_carlo(np.full(100, -1.0), 2.0, n_sims=500)
    assert bad["ruin_prob"] == 1.0


def test_periods_chronological_and_vault_single_use(tmp_path):
    t0, t1 = 1_600_000_000_000, 1_600_000_000_000 + 900 * 86_400_000
    p = wf.make_periods(t0, t1, 6, 0.6, 4, 2)
    names = ["IS", "F1", "F2", "F3", "F4", "VAULT"]
    for a, b in zip(names, names[1:]):
        assert p[a][1] <= p[b][0]
    v = wf.Vault(str(tmp_path / "v.json"))
    v.consume(["abc"])
    with pytest.raises(RuntimeError):
        wf.Vault(str(tmp_path / "v.json")).consume(["abc"])


def test_day_status_and_suspect_flag(tmp_path):
    root = str(tmp_path)
    df = pd.DataFrame({"t_ms": [1, 2], "bid": [1.0, 1.1], "ask": [1.1, 1.2]})
    tick_store.write_day(root, "XAUUSD", "u", "2024-01-02", df, "real_dukascopy")
    tick_store.set_day_status(root, "XAUUSD", "u", "2024-01-02", {"hours_ok": 3, "suspect": True})
    import data_pipeline
    s = data_pipeline.validate_source(root, "XAUUSD", "u", log=lambda *a: None)
    assert s["suspect_days"] == ["2024-01-02"]


class _Resp:
    def __init__(self, code, content=b""):
        self.status_code, self.content, self.headers = code, content, {}


class _FakeSession:
    """Servidor Dukascopy falso: dados so no dia 2024-01-02 (terca), horas 0-20; hora 5 falha 1x com 503."""
    def __init__(self, divisor=1000):
        self.calls, self.failed_once = 0, False
        self.n = {}

    def get(self, url, timeout=0):
        import re
        self.calls += 1
        y, m, d, h = map(int, re.findall(r"/(\d{4})/(\d{2})/(\d{2})/(\d{2})h_", url)[0])
        if (y, m + 1, d) != (2024, 1, 2) or h > 20:
            return _Resp(404)
        if h == 5 and not self.failed_once:
            self.failed_once = True
            return _Resp(503)
        recs = [(i * 1000, 2000123 + i, 2000023 + i, 1.0, 1.0) for i in range(h + 3)]
        return _Resp(200, lzma.compress(b"".join(struct.pack(">IIIff", *r) for r in recs)))


def test_fast_download_resume_and_verify(tmp_path, monkeypatch):
    root = str(tmp_path)
    fake = _FakeSession()
    monkeypatch.setattr(importers, "_make_session", lambda pool: fake)
    monkeypatch.setattr(importers.time, "sleep", lambda s: None)
    prog = []
    failed = importers.dukascopy_download(root, "XAUUSD", "2024-01-02", "2024-01-04", workers=6, log=lambda *a: None,
                                          progress=prog.append)
    assert failed == []                                  # a hora 5 recuperou apos o 503
    man = tick_store.read_manifest(root, "XAUUSD", "dukascopy")
    st = man["day_status"]["2024-01-02"]
    assert st["hours_ok"] == 21 and st["hours_empty"] == 3 and not st["suspect"]
    assert st["ticks"] == sum(h + 3 for h in range(21))
    assert importers.verify_downloads(root, "XAUUSD") == []
    assert prog[-1]["ticks_total"] == st["ticks"]
    calls = fake.calls
    importers.dukascopy_download(root, "XAUUSD", "2024-01-02", "2024-01-04", log=lambda *a: None)
    assert fake.calls == calls                           # retomada: nada e rebaixado (404 do servidor e resposta valida)
    # corrompe um original: a verificacao acusa
    import glob
    f = sorted(glob.glob(str(tmp_path / "01_DATA/RAW_TICKS/_original/**/*.bi5"), recursive=True))[0]
    open(f, "ab").write(b"x")
    assert importers.verify_downloads(root, "XAUUSD")


class _ThrottledSession:
    """Servidor falso que devolve 503 quando passa de LIMIT req/s (janela de 1 s) e 404 apos 22h."""
    def __init__(self, limit=60):
        import threading
        self.limit, self.hits, self.lock, self.n503, self.n = limit, [], threading.Lock(), 0, 0

    def get(self, url, timeout=0):
        import re
        import time as _t
        y, m, d, h = map(int, re.findall(r"/(\d{4})/(\d{2})/(\d{2})/(\d{2})h_", url)[0])
        now = _t.time()
        with self.lock:
            self.n += 1
            self.hits = [t for t in self.hits if now - t < 1.0]
            if len(self.hits) >= self.limit:
                self.n503 += 1
                return _Resp(503)
            self.hits.append(now)
        if h > 22:
            return _Resp(404)
        recs = [(i * 1000, 2000123 + i, 2000023 + i, 1.0, 1.0) for i in range(h + 2)]
        return _Resp(200, lzma.compress(b"".join(struct.pack(">IIIff", *r) for r in recs)))


def test_download_adapts_to_server_rate_limit_without_losing_hours(tmp_path, monkeypatch):
    fake = _ThrottledSession(limit=60)
    monkeypatch.setattr(importers, "_make_session", lambda pool: fake)
    prog = []
    failed = importers.dukascopy_download(str(tmp_path), "XAUUSD", "2024-01-02", "2024-01-06", workers=16, log=lambda *a: None,
                                          progress=prog.append, rate0=400, rate_max=800, cool=0.05)
    assert failed == []                                   # nenhuma hora perdida mesmo com 503 em rajada
    man = tick_store.read_manifest(str(tmp_path), "XAUUSD", "dukascopy")
    assert all(not v["suspect"] for v in man["day_status"].values()) and len(man["day_status"]) == 4
    assert fake.n503 > 0 and prog[-1]["throttles"] > 0    # o limite foi atingido e o controle reagiu
    assert importers.verify_downloads(str(tmp_path), "XAUUSD") == []


def test_closed_sunday_hours_are_not_requested(tmp_path, monkeypatch):
    fake = _ThrottledSession(limit=10_000)
    monkeypatch.setattr(importers, "_make_session", lambda pool: fake)
    importers.dukascopy_download(str(tmp_path), "XAUUSD", "2024-01-07", "2024-01-08", log=lambda *a: None, rate0=1000, rate_max=2000)
    assert fake.n == 4                                    # domingo 07/01: so as horas 20-23 UTC
