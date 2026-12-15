"""ATENCAO: dados SINTETICOS apenas para testar o CODIGO. Marcados com procedencia 'synthetic_test_only';
o motor os recusa fora do modo de teste."""
import numpy as np
import pandas as pd
import bootstrap  # noqa
import tick_store


def synthetic_ticks(days=120, step_s=3, seed=0, start="2024-01-01", p0=2000.0, digits=2, structure=True):
    rng = np.random.default_rng(seed)
    d = pd.date_range(start, periods=days, freq="D")
    d = d[d.dayofweek < 5]
    t = np.concatenate([(x.value // 10**6) + np.arange(0, 86400, step_s) * 1000 for x in d]).astype(np.int64)
    n = len(t)
    ret = rng.normal(0, 0.00012, n)
    # regime lento para dar alguma estrutura
    if structure:
        ret += 0.0000015 * np.sin(np.arange(n) / 40000.0)
    mid = p0 * np.exp(np.cumsum(ret))
    sp = np.round(rng.choice([0.2, 0.25, 0.3], n), 2)
    sc = 10 ** digits
    bid = np.rint((mid - sp / 2) * sc).astype(np.int32)
    ask = bid + np.rint(sp * sc).astype(np.int32)
    return t, bid, ask


def dataset(**kw):
    t, b, a = synthetic_ticks(**kw)
    return tick_store.TickDataset(t, b, a, 0.01, {"provenance": "synthetic_test_only"}, _test_only=True)


def base_from_ticks(t, bid, ask, seconds=60):
    """Barras-base reais (bid/ask OHLC) calculadas dos ticks: usadas para comparar motor de barras x motor de ticks."""
    import numpy as np
    import bar_store
    bins = t // (seconds * 1000)
    st = np.concatenate(([0], np.flatnonzero(np.diff(bins)) + 1))
    en = np.concatenate((st[1:] - 1, [len(t) - 1]))
    mx = lambda x: np.maximum.reduceat(x, st)
    mn = lambda x: np.minimum.reduceat(x, st)
    return bar_store.BaseBars(bins[st] * seconds * 1000, bid[st], mx(bid), mn(bid), bid[en], ask[st], mx(ask), mn(ask),
                              ask[en], 0.01, {"provenance": "synthetic_test_only"})
