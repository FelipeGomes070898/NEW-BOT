import numpy as np
import pytest
import bootstrap  # noqa
import tick_engine
import cost_model
import bars as bars_mod
import indicators as ind
import strategy_spec as ss
import execution_simulator as sim
from helpers import dataset

COSTS = cost_model.Costs(point=0.01, contract=100, comm_side=0.0, slip_pts=0.0, max_spread_pts=100,
                         spread_mult=1.0, leverage=100, vmin=0.01, vstep=0.01, vmax=50, equity0=1000,
                         risk_pct=1.0, ruin_equity=500, verified=True)


def mk(bid_prices, spread=0.20):
    b = np.rint(np.array(bid_prices) * 100).astype(np.int32)
    a = b + int(spread * 100)
    t = np.arange(len(b), dtype=np.int64) * 1000
    return t, b, a


def run(bid_prices, sig_dir, sl, tp, costs=COSTS, max_hold=100, spread=0.2):
    t, b, a = mk(bid_prices, spread)
    # duas barras: a 1a so referencia, a 2a executa
    first = np.array([0, 1], dtype=np.int64)
    last = np.array([0, len(b) - 1], dtype=np.int64)
    bars = {"first": first, "last": last}
    sig = np.array([0, sig_dir], dtype=np.int8)
    return tick_engine.run_ticks(b, a, bars, sig, np.array([0, sl / 0.01]), np.array([0, tp / 0.01]), max_hold, costs)


def test_long_tp_pays_spread_and_hits_target():
    # entra no ask = 2000.20; SL 5, TP 10 => tp em 2010.20, bid precisa chegar la
    tr = run([2000, 2000, 2003, 2008, 2010.5, 2011], 1, 5, 10)
    assert len(tr["pnl"]) == 1 and tr["reason"][0] == 2
    assert tr["entry_px"][0] == pytest.approx(200020)  # em pontos
    lots = tr["lots"][0]
    assert lots == pytest.approx(0.02)  # risco 10 USD / (5 USD por lote-oz *100) = 0.02
    assert tr["pnl"][0] == pytest.approx(10 * 100 * 0.02)  # 10 USD * 100 oz * 0.02


def test_long_sl_fills_at_bid_not_mid():
    tr = run([2000, 2000, 1998, 1994, 1990], 1, 5, 10)
    assert tr["reason"][0] == 1
    # SL = 2000.20-5 = 1995.20 ; primeiro bid <= SL e 1994 -> preenche em 1994 (pior que o stop)
    assert tr["exit_px"][0] == pytest.approx(199400)
    assert tr["pnl"][0] == pytest.approx((1994 - 2000.20) * 100 * 0.02)


def test_short_uses_bid_entry_and_ask_for_exit():
    tr = run([2000, 2000, 1996, 1990, 1988], 0 + -1, 5, 8)
    assert tr["dir"][0] == -1 and tr["entry_px"][0] == pytest.approx(200000)
    # TP = 2000-8 = 1992 ; ask = bid+0.2 <= 1992 quando bid <= 1991.8 -> tick 1990
    assert tr["reason"][0] == 2
    assert tr["pnl"][0] == pytest.approx(8 * 100 * tr["lots"][0])


def test_commission_and_slippage_reduce_pnl():
    c2 = cost_model.Costs(**{**COSTS.__dict__, "comm_side": 3.0, "slip_pts": 10})
    a = run([2000, 2000, 2003, 2008, 2010.5, 2011], 1, 5, 10)
    b = run([2000, 2000, 2003, 2008, 2010.5, 2011], 1, 5, 10, costs=c2)
    assert b["pnl"][0] < a["pnl"][0] - 0.02 * 6 * 0.99


def test_wide_spread_blocks_entry():
    tr = run([2000, 2000, 2010, 2020], 1, 5, 10, spread=2.0)  # 200 pts > max 100
    assert len(tr["pnl"]) == 0


def test_skips_when_min_lot_exceeds_risk():
    tr = run([2000, 2000, 2003], 1, 50, 100)  # SL 50 USD => lote 0.002 < min
    assert len(tr["pnl"]) == 0 and tr["skipped_lot"] == 1


def test_bars_from_ticks_ohlc():
    t = np.array([0, 100_000, 200_000, 300_000, 400_000], dtype=np.int64)
    b = np.array([100, 110, 90, 95, 120], dtype=np.int32)
    bb = bars_mod.build_bars(t, b, b + 2, "M5")
    assert len(bb["open"]) == 2 and bb["open"][0] == 100 and bb["high"][0] == 110 and bb["low"][0] == 90
    assert bb["close"][0] == 90 and bb["first"][1] == 3


def test_atr_is_sma_of_true_range_like_mt5():
    h = np.array([10, 12, 13, 15, 14.0]); l = np.array([9, 10, 11, 12, 12.0]); c = np.array([9.5, 11, 12, 14, 13.0])
    tr = ind.true_range(h, l, c)
    assert tr[1] == 2.5 and tr[3] == 3
    a = ind.atr(h, l, c, 3)
    assert np.isnan(a[1]) and a[2] == pytest.approx(tr[:3].mean()) and a[4] == pytest.approx(tr[2:].mean())


def test_signals_have_no_lookahead():
    ds = dataset(days=40, seed=3)
    ctx_full = sim.SliceContext(ds)
    b, cache = ctx_full.bars("M15")
    n = len(b["close"])
    cut = n // 2
    for fam in ss.PARAM_SPACE:
        import strategy_generator as sg
        g = sg.random_genome(np.random.default_rng(5), fam)
        g.tf = "M15"
        s_full, sl_full, _ = ss.build_signals(g, cache)
        # recalcula so com as barras ate 'cut'
        small = {k: v[:cut] for k, v in b.items()}
        from indicators import IndicatorCache
        s_cut, sl_cut, _ = ss.build_signals(g, IndicatorCache(small))
        assert np.array_equal(s_full[:cut], s_cut), fam
        assert np.allclose(sl_full[:cut], sl_cut), fam


def test_simulate_runs_and_metrics_consistent():
    ds = dataset(days=60, seed=1)
    ctx = sim.SliceContext(ds)
    import strategy_generator as sg
    g = sg.random_genome(np.random.default_rng(2), "breakout")
    m = sim.simulate(g, ctx, COSTS, with_trades=True)
    tr = m["_trades"]
    assert m["n_trades"] == len(tr["pnl"])
    if m["n_trades"]:
        assert m["net"] == pytest.approx(float(np.sum(tr["pnl"])))
        assert np.all(tr["exit_i"] > tr["entry_i"])


def test_bar_engine_tracks_tick_engine_and_is_not_optimistic():
    import numpy as np
    import config_loader
    import cost_model
    import execution_simulator as sim
    import strategy_generator as sg
    from helpers import dataset, base_from_ticks
    cfg = config_loader.load_all()
    costs = cost_model.from_config(cfg["market"], cfg["risk"])
    ds = dataset(days=150, step_s=3, seed=3, structure=False)
    tc = sim.SliceContext(ds)
    bc = sim.BarContext(base_from_ticks(np.asarray(ds.t), np.asarray(ds.bid), np.asarray(ds.ask), 60))
    a, b = [], []
    for g in sg.generate_population(40, 1):
        m1, m2 = sim.simulate(g, tc, costs), sim.simulate(g, bc, costs)
        if m1["n_trades"] >= 10:
            a.append(m1["net"])
            b.append(m2["net"])
            assert abs(m2["n_trades"] - m1["n_trades"]) <= max(3, 0.15 * m1["n_trades"])
    assert len(a) >= 8
    assert np.corrcoef(a, b)[0, 1] > 0.9
    # a regra pessimista nao pode inflar o resultado: media do motor de barras <= media de ticks + folga pequena
    assert np.mean(b) <= np.mean(a) + 0.1 * abs(np.mean(a)) + 20
