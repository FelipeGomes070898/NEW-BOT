"""Candles construidos a partir de ticks REAIS (preco BID, como o MT5)."""
import numpy as np
import bootstrap  # noqa

TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}


def build_bars(t_ms, bid_pts, ask_pts, tf):
    """Retorna dict de arrays por barra. Barras sem ticks nao existem (nada e inventado).
    Precos em PONTOS inteiros (float64). first/last = indices de tick (inclusivos)."""
    t = np.asarray(t_ms)
    n = len(t)
    if n == 0:
        z = np.zeros(0)
        return {k: z for k in ("time", "open", "high", "low", "close", "spread", "first", "last")}
    tf_ms = TF_SECONDS[tf] * 1000
    b = np.asarray(bid_pts).astype(np.float64)
    a = np.asarray(ask_pts).astype(np.float64)
    bins = t // tf_ms
    starts = np.concatenate(([0], np.flatnonzero(np.diff(bins)) + 1))
    ends = np.concatenate((starts[1:] - 1, [n - 1]))
    cnt = ends - starts + 1
    return {
        "time": bins[starts] * tf_ms,
        "open": b[starts], "close": b[ends],
        "high": np.maximum.reduceat(b, starts), "low": np.minimum.reduceat(b, starts),
        "spread": np.add.reduceat(a - b, starts) / cnt,
        "first": starts.astype(np.int64), "last": ends.astype(np.int64),
    }
