"""Indicadores com semantica alinhada ao MT5 (ATR = SMA do TR; MACD signal = SMA; RSI de Wilder).
Todos retornam arrays do mesmo tamanho da entrada, com NaN no aquecimento. Sem look-ahead."""
import numpy as np
from numba import njit
import bootstrap  # noqa


@njit(cache=True)
def ema(x, n):
    out = np.full(x.shape[0], np.nan)
    if x.shape[0] == 0:
        return out
    k = 2.0 / (n + 1.0)
    out[0] = x[0]
    for i in range(1, x.shape[0]):
        out[i] = x[i] * k + out[i - 1] * (1.0 - k)
    for i in range(min(n, x.shape[0])):  # aquecimento nao confiavel
        out[i] = np.nan
    return out


@njit(cache=True)
def sma(x, n):
    out = np.full(x.shape[0], np.nan)
    s = 0.0
    c = 0
    for i in range(x.shape[0]):
        v = x[i]
        s += v if not np.isnan(v) else 0.0
        c += 0 if np.isnan(v) else 1
        if i >= n:
            u = x[i - n]
            if not np.isnan(u):
                s -= u
                c -= 1
        if i >= n - 1 and c == n:
            out[i] = s / n
    return out


@njit(cache=True)
def rolling_std(x, n):
    out = np.full(x.shape[0], np.nan)
    for i in range(n - 1, x.shape[0]):
        m = 0.0
        for j in range(i - n + 1, i + 1):
            m += x[j]
        m /= n
        v = 0.0
        for j in range(i - n + 1, i + 1):
            v += (x[j] - m) ** 2
        out[i] = np.sqrt(v / n)  # populacao (ddof=0) como iBands
    return out


@njit(cache=True)
def rsi(x, n):
    out = np.full(x.shape[0], np.nan)
    if x.shape[0] <= n:
        return out
    g = 0.0
    l = 0.0
    for i in range(1, n + 1):
        d = x[i] - x[i - 1]
        g += d if d > 0 else 0.0
        l += -d if d < 0 else 0.0
    g /= n
    l /= n
    out[n] = 100.0 if l == 0 else 100.0 - 100.0 / (1.0 + g / l)
    for i in range(n + 1, x.shape[0]):
        d = x[i] - x[i - 1]
        g = (g * (n - 1) + (d if d > 0 else 0.0)) / n
        l = (l * (n - 1) + (-d if d < 0 else 0.0)) / n
        out[i] = 100.0 if l == 0 else 100.0 - 100.0 / (1.0 + g / l)
    return out


@njit(cache=True)
def true_range(h, l, c):
    out = np.empty(h.shape[0])
    out[0] = h[0] - l[0]
    for i in range(1, h.shape[0]):
        out[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    return out


def atr(h, l, c, n):
    return sma(true_range(h, l, c), n)


def macd(c, fast, slow, sig):
    m = ema(c, fast) - ema(c, slow)
    return m, sma(m, sig)


@njit(cache=True)
def rolling_max_prev(x, n):
    """Maximo das n barras ANTERIORES (exclui a atual)."""
    out = np.full(x.shape[0], np.nan)
    for i in range(n, x.shape[0]):
        m = x[i - n]
        for j in range(i - n + 1, i):
            if x[j] > m:
                m = x[j]
        out[i] = m
    return out


@njit(cache=True)
def rolling_min_prev(x, n):
    out = np.full(x.shape[0], np.nan)
    for i in range(n, x.shape[0]):
        m = x[i - n]
        for j in range(i - n + 1, i):
            if x[j] < m:
                m = x[j]
        out[i] = m
    return out


class IndicatorCache:
    """Cache por (nome, params): evita recalcular o mesmo indicador entre estrategias."""

    def __init__(self, bars):
        self.b = bars
        self._c = {}

    def get(self, name, *p):
        k = (name,) + p
        if k not in self._c:
            b = self.b
            if name == "ema":
                v = ema(b["close"], p[0])
            elif name == "rsi":
                v = rsi(b["close"], p[0])
            elif name == "atr":
                v = atr(b["high"], b["low"], b["close"], p[0])
            elif name == "macd":
                v = macd(b["close"], *p)
            elif name == "hh":
                v = rolling_max_prev(b["high"], p[0])
            elif name == "ll":
                v = rolling_min_prev(b["low"], p[0])
            elif name == "bb":
                m = sma(b["close"], p[0])
                s = rolling_std(b["close"], p[0])
                v = (m, s)
            else:
                raise KeyError(name)
            self._c[k] = v
        return self._c[k]
