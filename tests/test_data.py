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
