"""FABRICA DE ROBOS (estilo StrategyQuant) - XAUUSD M5, dados reais exportados do MT5 (HFM).
Funil: gerar -> TREINO -> VALIDACAO -> CONTA (bancas US$100-1000, testa lotes 0,01-0,5; zerou=descarta, dobrou=aprimora) -> ROBUSTEZ -> META DIARIA.
Spec de uma estrategia: {"fam","p":{...},"filters":[...],"tp","sl"}  (TP/SL em ATR14 M5, saida por tempo 48 barras)."""
import glob, os, json, time, random, threading, itertools, math, hashlib
from functools import lru_cache
import numpy as np, pandas as pd
import config as fabconfig      # FONTE UNICA de banca/custos/portoes: factory/config.py (auditoria 2026-12-21)

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
CSV = os.path.join(ROOT, "XAUUSD_M1.csv"); CACHE = os.path.join(HERE, "fact_out.npz")
N_AHEAD = fabconfig.N_AHEAD
TPS = [0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0]; SLS = [0.5, 0.75, 1.0, 1.5, 2.0, 3.0]
PER = {"TREINO": ("2022-07-01", "2024-07-01"), "VALID": ("2024-07-01", "2025-07-01"), "TESTE": ("2025-07-01", "2026-05-01"), "HOLDOUT": ("2026-05-01", "2026-11-15")}      # HOLDOUT: periodo final intocado, so os finalistas o veem; depois dele ficam os ticks reais (16/11-10/12)

# ------------------------------------------------------------------ dados
def load_m5():
    d = pd.read_csv(CSV); d["t"] = pd.to_datetime(d.datetime, format="%Y.%m.%d %H:%M"); d = d.set_index("t")
    r = d.resample("5min").agg({"open": "first", "high": "max", "low": "min", "close": "last", "spread": "mean"}).dropna()
    r["spread"] = r.spread / 100.0
    c, h, l = r.close, r.high, r.low
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    r["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    return r


class Data:
    def __init__(self):
        self.b = load_m5(); b = self.b; self.n = len(b)
        self.O, self.H, self.L, self.C, self.S, self.A = (b[k].values for k in ["open", "high", "low", "close", "spread", "atr"])
        self.idx = b.index; self.hr = b.index.hour.values; self.mi = b.index.minute.values
        self.bounds = {k: (int(self.idx.searchsorted(pd.Timestamp(a))), int(self.idx.searchsorted(pd.Timestamp(z)))) for k, (a, z) in PER.items()}
        self.tv = (self.bounds["TREINO"][0], self.bounds["VALID"][1]); self.dev = self.bounds["TESTE"][1]      # dev = tudo antes do HOLDOUT (nenhuma metrica de desenvolvimento enxerga o HOLDOUT)
        self._outcomes()
        self._filters()

    def _outcomes(self):
        if os.path.exists(CACHE):
            z = np.load(CACHE); self.R = {k: z[k] for k in z.files if k[0] == "R"}; self.K = {k: z[k] for k in z.files if k[0] == "K"}; return
        n = self.n; R = {}; K = {}
        for side in (1, -1):
            ent = np.full(n, np.nan); ent[:-1] = self.O[1:] + (self.S[1:] if side == 1 else 0.0)
            for tp_k, sl_k in itertools.product(TPS, SLS):
                tp, sl = tp_k * self.A, sl_k * self.A; done = np.zeros(n, bool); res = np.full(n, np.nan, np.float32); kex = np.full(n, N_AHEAD, np.uint8)
                for k in range(1, N_AHEAD + 1):
                    j = np.arange(n) + k; ok = (j < n) & ~np.isnan(ent); jj = np.minimum(j, n - 1)
                    if side == 1: hs = self.L[jj] <= ent - sl; ht = self.H[jj] >= ent + tp
                    else: hs = self.H[jj] + self.S[jj] >= ent + sl; ht = self.L[jj] + self.S[jj] <= ent - tp
                    m = ~done & ok & hs; res[m] = -1.0; kex[m] = k; done |= m
                    m2 = ~done & ok & ht; res[m2] = (tp / sl)[m2]; kex[m2] = k; done |= m2
                rest = ~done & ~np.isnan(ent); jj = np.minimum(np.arange(n) + N_AHEAD, n - 1)
                px = self.C[jj] if side == 1 else self.C[jj] + self.S[jj]; res[rest] = ((px - ent) * side / sl)[rest]
                R[f"R{side}_{tp_k}_{sl_k}"] = res; K[f"K{side}_{tp_k}_{sl_k}"] = kex
        np.savez_compressed(CACHE, **R, **K); self.R, self.K = R, K

    def _filters(self):
        b = self.b; c = b.close; hr = pd.Series(self.hr, b.index); one = np.ones(self.n, bool); F = {"sem filtro": (one, one)}
        for n in (288, 2400):
            e = c.ewm(span=n, adjust=False).mean(); F[f"tendencia EMA{n}"] = ((c > e).values, (c < e).values); F[f"contra EMA{n}"] = ((c < e).values, (c > e).values)
        e50 = c.ewm(span=50, adjust=False).mean(); F["EMA50 inclinada"] = ((e50 > e50.shift(12)).values, (e50 < e50.shift(12)).values)
        adx = adx_arr(self)[2]; F["ADX>20"] = (adx > 20, adx > 20); F["ADX<20"] = (adx < 20, adx < 20)
        ratio = (b.atr / b.atr.rolling(2000).median()).values; F["vol alta"] = (ratio > 1, ratio > 1); F["vol baixa"] = (ratio < 1, ratio < 1)
        for nm, (a, z) in {"hora 7-12": (7, 12), "hora 13-17": (13, 17), "hora 7-17": (7, 17), "hora 0-6": (0, 7), "hora 13-20": (13, 20)}.items():
            m = ((hr >= a) & (hr < z)).values; F[nm] = (m, m)
        for a in range(0, 24, 2):
            m = ((hr >= a) & (hr < a + 2)).values; F[f"janela {a}-{a + 2}"] = (m, m)
        cost = self.S / self.A; F["custo<0.12ATR"] = (cost < 0.12, cost < 0.12)
        tod = self.hr * 60 + self.mi; dw = b.index.dayofweek.values; nfp = (dw == 4) & (b.index.day.values <= 7)
        for nome, m in {"abertura Tóquio 2h": (tod >= 120) & (tod < 240), "abertura Londres 1h": (tod >= 600) & (tod < 660), "abertura Londres 2h": (tod >= 600) & (tod < 720), "pré-NY": (tod >= 840) & (tod < 930),
                        "abertura NY dados 1h": (tod >= 930) & (tod < 990), "abertura NYSE 2h": (tod >= 990) & (tod < 1110), "pós-notícia": (tod >= 935) & (tod < 1020),
                        "evitar notícias": ~(((tod >= 900) & (tod < 960)) | ((tod >= 1255) & (tod < 1290))), "dia NFP": nfp, "sem NFP": ~nfp, "segunda": dw == 0, "sexta": dw == 4, "ter-qui": (dw >= 1) & (dw <= 3)}.items(): F[nome] = (m, m)
        self.F = F

D = None
def data():
    global D
    if D is None: D = Data()
    return D

# ------------------------------------------------------------------ indicadores (cache)
def _ew(x, a): return pd.Series(x).ewm(alpha=a, adjust=False).mean().values
@lru_cache(maxsize=400)
def ema_arr(n): return data().b.close.ewm(span=int(n), adjust=False).mean().values.astype(np.float32)
@lru_cache(maxsize=64)
def rsi_arr(n):
    c = data().C; d = np.diff(c, prepend=np.nan); u = _ew(np.where(d > 0, d, 0.0), 1 / n); w = _ew(np.where(d < 0, -d, 0.0), 1 / n)
    return 100 - 100 / (1 + u / np.where(w == 0, np.nan, w))
@lru_cache(maxsize=64)
def stoch_arr(n):
    b = data().b; hh, ll = b.high.rolling(n).max(), b.low.rolling(n).min()
    return ((b.close - ll) / (hh - ll).replace(0, np.nan) * 100).rolling(3).mean().values
@lru_cache(maxsize=64)
def cci_arr(n):
    b = data().b; tp_ = ((b.high + b.low + b.close) / 3); sma = tp_.rolling(n).mean().values
    w = np.lib.stride_tricks.sliding_window_view(tp_.values, n); md = np.full(len(tp_), np.nan); md[n - 1:] = np.abs(w - w.mean(axis=1, keepdims=True)).mean(axis=1)
    return (tp_.values - sma) / (0.015 * md)
def macd_arr(f, s, g):
    m = ema_arr(f) - ema_arr(s); sg = _ew(m, 2 / (g + 1)); return m, m - sg
@lru_cache(maxsize=64)
def sma_arr(n): return data().b.close.rolling(n).mean().values.astype(np.float32)
@lru_cache(maxsize=64)
def std_arr(n): return data().b.close.rolling(n).std().values.astype(np.float32)
def bb_arr(n, k): m, sd = sma_arr(n), std_arr(n); return m + np.float32(k) * sd, m - np.float32(k) * sd
@lru_cache(maxsize=128)
def donch_arr(n):
    b = data().b; return b.high.rolling(n).max().shift().values, b.low.rolling(n).min().shift().values
def adx_arr(d=None):
    d = d or data(); h, l = d.b.high, d.b.low
    pdm = np.where((h.diff() > -l.diff()) & (h.diff() > 0), h.diff(), 0.0); ndm = np.where((-l.diff() > h.diff()) & (-l.diff() > 0), -l.diff(), 0.0)
    pdi = 100 * _ew(pdm, 1 / 14) / d.A; ndi = 100 * _ew(ndm, 1 / 14) / d.A
    adx = _ew(100 * np.abs(pdi - ndi) / np.where(pdi + ndi == 0, np.nan, pdi + ndi), 1 / 14); return pdi, ndi, adx

@lru_cache(maxsize=16)
def swing_levels(k):
    d = data(); H, L = d.H, d.L
    ph = pd.Series(H).rolling(2 * k + 1, center=True).max().values == H; pl = pd.Series(L).rolling(2 * k + 1, center=True).min().values == L
    res = pd.Series(np.where(ph, H, np.nan)).shift(k).ffill().values; sup = pd.Series(np.where(pl, L, np.nan)).shift(k).ffill().values; return res, sup
@lru_cache(maxsize=64)
def chan_arr(n):
    y = data().b.close; mean_y = y.rolling(n).mean().values; var_y = y.rolling(n).var(ddof=0).values; kern = np.arange(n - 1, -1, -1, dtype=float)
    sxy = np.convolve(y.values, kern)[:len(y)]; sxy[:n - 1] = np.nan; vx = (n * n - 1) / 12.0; mx = (n - 1) / 2.0
    slope = (sxy / n - mx * mean_y) / vx; fit = mean_y + slope * (n - 1) / 2.0; sd = np.sqrt(np.maximum(var_y - slope ** 2 * vx, 0)); return fit.astype(np.float32), sd.astype(np.float32), slope.astype(np.float32)
@lru_cache(maxsize=24)
def orb_arr(h):
    d = data(); b = d.b; day = b.index.normalize(); win = (d.hr == h) & (d.mi < 30)
    hi = b.high.where(win).groupby(day).transform("max").values; lo = b.low.where(win).groupby(day).transform("min").values; tod = d.hr * 60 + d.mi
    return hi, lo, (tod >= h * 60 + 30) & (tod < h * 60 + 150)
SESS_START = [120, 600, 930, 990]      # abertura Toquio 02:00, Londres 10:00, dados EUA 15:30, NYSE 16:30 (horario do broker = Nova York + 7h)
NEWS_T = [930, 1020, 1260]             # 15:30 (8:30 NY: NFP/CPI), 17:00 (10:00 NY), 21:00 (14:00 NY: FOMC)
@lru_cache(maxsize=24)
def orb_sess_arr(start, m):
    d = data(); b = d.b; day = b.index.normalize(); tod = d.hr * 60 + d.mi; win = (tod >= start) & (tod < start + m)
    return b.high.where(win).groupby(day).transform("max").values, b.low.where(win).groupby(day).transform("min").values, (tod >= start + m) & (tod < start + m + 120)
def sh(x, k=1): y = np.empty_like(x); y[:k] = np.nan; y[k:] = x[:-k]; return y
def cup(x, lv): return (x > lv) & (sh(x) <= lv)
def cdn(x, lv): return (x < lv) & (sh(x) >= lv)
def nb(x): return np.nan_to_num(x, nan=0).astype(bool)

# ------------------------------------------------------------------ familias de gatilho (long, short)
FAMS = {  # nome: {param: (min, max, tipo)}
    "rsi_rev": {"n": (5, 30, int), "lvl": (15, 40, int)}, "rsi_mom": {"n": (5, 30, int), "lvl": (50, 65, int)},
    "stoch_rev": {"n": (5, 30, int), "lvl": (10, 35, int)}, "cci_rev": {"n": (10, 50, int), "lvl": (80, 250, int)}, "cci_mom": {"n": (10, 50, int), "lvl": (80, 200, int)},
    "macd_hist": {"f": (4, 15, int), "s": (16, 40, int), "g": (4, 12, int)}, "macd_zero": {"f": (4, 15, int), "s": (16, 40, int), "g": (4, 12, int)},
    "ema_cross": {"a": (3, 30, int), "b": (31, 150, int)}, "price_ema": {"n": (10, 300, int)}, "pullback_ema": {"n": (20, 300, int)},
    "donch_break": {"n": (8, 120, int)}, "donch_false": {"n": (8, 120, int)},
    "bb_rev": {"n": (10, 60, int), "k": (1.2, 3.0, float)}, "bb_break": {"n": (10, 60, int), "k": (1.2, 3.0, float)},
    "roc_cont": {"n": (3, 30, int), "thr": (1.0, 4.0, float)}, "roc_fade": {"n": (3, 30, int), "thr": (1.0, 4.0, float)},
    "engolfo": {}, "pin_bar": {}, "inside_break": {}, "tres_cont": {}, "tres_fade": {},
    "big_cont": {"thr": (1.0, 3.0, float)}, "big_fade": {"thr": (1.0, 3.0, float)},
    "di_cross": {"adx": (0, 30, int)}, "keltner_break": {"k": (1.0, 3.0, float)}, "keltner_rev": {"k": (1.0, 3.0, float)},
    "dia_abertura": {}, "asia_break": {}, "asia_false": {},
    "fib_bounce": {"n": (30, 200, int), "k": (0.236, 0.786, float)}, "sr_bounce": {"n": (3, 12, int), "thr": (0.25, 1.0, float)}, "sr_break": {"n": (3, 12, int)},
    "chan_rev": {"n": (30, 200, int), "k": (1.5, 3.0, float)}, "chan_break": {"n": (30, 200, int), "k": (1.5, 3.0, float)}, "chan_trend": {"n": (30, 200, int), "k": (1.5, 3.0, float)},
    "hora_exata": {"lvl": (0, 23, int), "f": (0, 55, int), "g": (0, 1, int)}, "hora_orb": {"lvl": (0, 20, int)},
    "gridrsi": {"n": (5, 30, int), "thr": (55, 85, int), "r": (7, 21, int), "ob": (60, 80, int)},
    "sess_orb": {"lvl": (0, 3, int), "f": (15, 60, int), "g": (0, 1, int)}, "news_cont": {"lvl": (0, 2, int), "k": (1.0, 4.0, float), "g": (0, 3, int)}, "news_fade": {"lvl": (0, 2, int), "k": (1.0, 4.0, float), "g": (0, 3, int)},
}
import fam_extra
FAMS.update(fam_extra.NOVAS)
CHOICES = {("fib_bounce", "k"): [0.236, 0.382, 0.5, 0.618, 0.786], ("hora_exata", "f"): list(range(0, 60, 5)), ("sess_orb", "f"): [15, 30, 60]}

_MEMO = {}
NOPARAM = {"engolfo", "pin_bar", "inside_break", "tres_cont", "tres_fade", "dia_abertura", "asia_break", "asia_false"}
def trig(fam, p):
    if fam in NOPARAM:
        if fam not in _MEMO: _MEMO[fam] = _trig(fam, p)
        return _MEMO[fam]
    return _trig(fam, p)
def _trig(fam, p):
    d = data(); b = d.b
    if fam in fam_extra.NOVAS: import sys; return fam_extra.trig(fam, p, d, sys.modules[__name__])
    o, h, l, c, atr = d.O, d.H, d.L, d.C, d.A; g = lambda k: p[k]
    if fam == "gridrsi":
        n = g("n"); bull = (c > o).astype(np.float32); cs = np.concatenate([[0.0], np.cumsum(bull)]).astype(np.float32); fr = np.full(len(c), np.nan, dtype=np.float32); fr[n:] = (cs[n + 1:] - cs[1:len(c) - n + 1]) / n
        r = rsi_arr(g("r")); up = nb((fr >= g("thr") / 100) & (r < g("ob"))); dn = nb((fr <= 1 - g("thr") / 100) & (r > 100 - g("ob"))); return up & ~nb(sh(up.astype(np.float32))), dn & ~nb(sh(dn.astype(np.float32)))
    if fam == "rsi_rev": r = rsi_arr(g("n")); return cup(r, g("lvl")), cdn(r, 100 - g("lvl"))
    if fam == "rsi_mom": r = rsi_arr(g("n")); return cup(r, g("lvl")), cdn(r, 100 - g("lvl"))
    if fam == "stoch_rev": k = stoch_arr(g("n")); return cup(k, g("lvl")), cdn(k, 100 - g("lvl"))
    if fam == "cci_rev": x = cci_arr(g("n")); return cup(x, -g("lvl")), cdn(x, g("lvl"))
    if fam == "cci_mom": x = cci_arr(g("n")); return cup(x, g("lvl")), cdn(x, -g("lvl"))
    if fam == "macd_hist": _, hs = macd_arr(g("f"), g("s"), g("g")); return cup(hs, 0), cdn(hs, 0)
    if fam == "macd_zero": m, _ = macd_arr(g("f"), g("s"), g("g")); return cup(m, 0), cdn(m, 0)
    if fam == "ema_cross": x = ema_arr(g("a")) - ema_arr(g("b")); return cup(x, 0), cdn(x, 0)
    if fam == "price_ema": x = c - ema_arr(g("n")); return cup(x, 0), cdn(x, 0)
    if fam == "pullback_ema": e = ema_arr(g("n")); x = c - e; up = e > sh(e, 6); return cup(x, 0) & up, cdn(x, 0) & ~up
    if fam == "donch_break": hh, ll = donch_arr(g("n")); return (c > hh) & (sh(c) <= sh(hh)), (c < ll) & (sh(c) >= sh(ll))
    if fam == "donch_false": hh, ll = donch_arr(g("n")); return (l < ll) & (c > ll), (h > hh) & (c < hh)
    if fam == "bb_rev": up, lo = bb_arr(g("n"), g("k")); return cup(c - lo, 0), cdn(c - up, 0)
    if fam == "bb_break": up, lo = bb_arr(g("n"), g("k")); return cup(c - up, 0), cdn(c - lo, 0)
    if fam in ("roc_cont", "roc_fade"):
        roc = (c - sh(c, g("n"))) / atr; u, dn = cup(roc, g("thr")), cdn(roc, -g("thr")); return (u, dn) if fam == "roc_cont" else (dn, u)
    body = np.abs(c - o); rng = np.where(h - l == 0, np.nan, h - l)
    if fam == "engolfo": return nb((c > o) & (sh(c) < sh(o)) & (c >= sh(o)) & (o <= sh(c))), nb((c < o) & (sh(c) > sh(o)) & (c <= sh(o)) & (o >= sh(c)))
    if fam == "pin_bar": lw = np.minimum(o, c) - l; uw = h - np.maximum(o, c); return nb((lw > 2 * body) & (lw > 0.5 * rng)), nb((uw > 2 * body) & (uw > 0.5 * rng))
    if fam == "inside_break": ins = (sh(h) < sh(h, 2)) & (sh(l) > sh(l, 2)); return nb(ins & (c > sh(h))), nb(ins & (c < sh(l)))
    if fam in ("tres_cont", "tres_fade"):
        u = (c > o) & (sh(c) > sh(o)) & (sh(c, 2) > sh(o, 2)); dn = (c < o) & (sh(c) < sh(o)) & (sh(c, 2) < sh(o, 2)); return (u, dn) if fam == "tres_cont" else (dn, u)
    if fam in ("big_cont", "big_fade"):
        big = rng > g("thr") * sh(atr); u, dn = nb((c > o) & big), nb((c < o) & big); return (u, dn) if fam == "big_cont" else (dn, u)
    if fam == "di_cross":
        pdi, ndi, adx = adx_arr(); x = pdi - ndi; ok = adx > g("adx"); return cup(x, 0) & ok, cdn(x, 0) & ok
    if fam in ("keltner_break", "keltner_rev"):
        e = ema_arr(20); u, dn = cup(c - (e + g("k") * atr), 0), cdn(c - (e - g("k") * atr), 0)
        if fam == "keltner_break": return u, dn
        return cup(c - (e - g("k") * atr), 0), cdn(c - (e + g("k") * atr), 0)
    if fam == "fib_bounce":
        n, kf = g("n"), g("k"); hh = pd.Series(h).rolling(n).max().shift().values; ll = pd.Series(l).rolling(n).min().shift().values; up = ema_arr(20) > ema_arr(50)
        lu = hh - kf * (hh - ll); ld = ll + kf * (hh - ll); return nb(up & (l <= lu) & (c > lu)), nb(~up & (h >= ld) & (c < ld))
    if fam == "sr_bounce":
        res, sup = swing_levels(g("n")); tol = g("thr") * atr; return nb((l <= sup + tol) & (c > sup)), nb((h >= res - tol) & (c < res))
    if fam == "sr_break":
        res, sup = swing_levels(g("n")); return nb((c > res) & (sh(c) <= sh(res))), nb((c < sup) & (sh(c) >= sh(sup)))
    if fam in ("chan_rev", "chan_break", "chan_trend"):
        fit, sd, slope = chan_arr(g("n")); up_, lo_ = fit + np.float32(g("k")) * sd, fit - np.float32(g("k")) * sd
        if fam == "chan_rev": return cup(c - lo_, 0), cdn(c - up_, 0)
        if fam == "chan_break": return cup(c - up_, 0), cdn(c - lo_, 0)
        return cup(c - lo_, 0) & nb(slope > 0), cdn(c - up_, 0) & nb(slope < 0)
    if fam == "hora_exata":
        at = (d.hr == g("lvl")) & (d.mi == g("f")); up = c > ema_arr(50); return (at & up, at & ~up) if g("g") == 0 else (at & ~up, at & up)
    if fam == "sess_orb":
        hi, lo, act = orb_sess_arr(SESS_START[g("lvl")], g("f"))
        return (nb(act & cup(c - hi, 0)), nb(act & cdn(c - lo, 0))) if g("g") == 0 else (nb(act & (l < lo) & (c > lo)), nb(act & (h > hi) & (c < hi)))
    if fam in ("news_cont", "news_fade"):
        tod = d.hr * 60 + d.mi; big = (tod == NEWS_T[g("lvl")]) & ((h - l) >= g("k") * sh(atr)); up = (big & (c > o)).astype(float); dn = (big & (c < o)).astype(float)
        if g("g"): up, dn = sh(up, g("g")), sh(dn, g("g"))
        return (nb(up), nb(dn)) if fam == "news_cont" else (nb(dn), nb(up))
    if fam == "hora_orb":
        hi, lo, act = orb_arr(g("lvl")); return nb(act & cup(c - hi, 0)), nb(act & cdn(c - lo, 0))
    day = b.index.normalize(); dop = b.close.groupby(day).transform("first").values
    if fam == "dia_abertura": x = c - dop; return cup(x, 0), cdn(x, 0)
    hr = pd.Series(d.hr, b.index); asia = (hr < 7); lon = ((hr >= 7) & (hr < 12)).values
    ah = b.high.where(asia).groupby(day).transform("max").values; al = b.low.where(asia).groupby(day).transform("min").values
    if fam == "asia_break": return nb(lon & cup(c - ah, 0)), nb(lon & cdn(c - al, 0))
    if fam == "asia_false": return nb(lon & (l < al) & (c > al)), nb(lon & (h > ah) & (c < ah))
    raise KeyError(fam)

def spec_masks(spec):
    d = data(); lg, sg = trig(spec["fam"], spec["p"]); lg = np.nan_to_num(lg).astype(bool); sg = np.nan_to_num(sg).astype(bool)
    if spec.get("fam2"):
        l2, s2 = trig(spec["fam2"], spec["p2"]); lg = lg & np.nan_to_num(l2).astype(bool); sg = sg & np.nan_to_num(s2).astype(bool)
    for f in spec["filters"]:
        fl, fs = d.F[f]; lg = lg & fl; sg = sg & fs
    if spec.get("hours"): hm = np.isin(d.hr, spec["hours"]); lg = lg & hm; sg = sg & hm
    return np.flatnonzero(lg), np.flatnonzero(sg)

def spec_name(s):
    p = ",".join(f"{k}={v}" for k, v in s["p"].items()); f = "+".join(s["filters"]) or "sem filtro"
    if s.get("fam2"): p += ") + " + s["fam2"] + "(" + ",".join(f"{k}={v}" for k, v in s["p2"].items())
    if s.get("day"): f += f" | dia +{s['day']['g']}%/-{s['day']['l']}%"
    if s.get("hours"): f += " | horas " + ",".join(map(str, s["hours"]))
    if "grid" in s:
        g = s["grid"]; ex = "".join([" PIRAMIDE" if g.get("mode") == "pir" else "", " lin" if g.get("lin") else "", f" passoX{g['smult']}" if g.get("smult", 1) != 1 else "", f" TPx{g['shrink']}/nivel" if g.get("shrink", 1) != 1 else "", " 0x0" if g.get("be") else "", f" {g['mb']}barras" if g.get("mb", 288) != 288 else ""])
        if g.get("mode") == "v2": return f"GRID-V2[{s['fam']}({p}) | {f}] passo{g['step']}ATR x{g['levels']} ordens TP{g['gtp']}ATR SL{g['slm']}xTP stopCesta{g['bs']}% pausa{g['pause']}h" + (f" mult{g['mult']}" if g.get("mult", 1) != 1 else "")
        return f"GRID{'-PIR' if g.get('mode') == 'pir' else ''}[{s['fam']}({p}) | {f}] passo{g['step']}ATR x{g['levels']} niv mult{g['mult']} TPcesta{g['gtp']} SLcesta+{g['gsl']}ATR trailing{g.get('tdist', 0)}{ex}"
    return f"{s['fam']}({p}) | {f} | TP{s['tp']}/SL{s['sl']}"

# ------------------------------------------------------------------ avaliacao
def stats(r):
    if len(r) == 0: return dict(n=0, R=0.0, PF=0.0, win=0.0)
    w, l = r[r > 0].sum(), -r[r < 0].sum(); return dict(n=len(r), R=float(r.mean()), PF=float(w / l) if l > 0 else 9.0, win=float((r > 0).mean()))

def trades(spec, lo, hi, stress=0.0):
    """lista (barra, R, kex, side) ordenada, 1 posicao por vez NAO aplicada aqui"""
    d = data(); li, si = spec_masks(spec); tp, sl = spec["tp"], spec["sl"]; out = []
    for side, ix in ((1, li), (-1, si)):
        ix = ix[(ix >= lo) & (ix < hi)]
        if len(ix) == 0: continue
        r = d.R[f"R{side}_{tp}_{sl}"][ix].astype(float); k = d.K[f"K{side}_{tp}_{sl}"][ix]
        if stress: r = r - stress * d.S[ix] / (sl * d.A[ix])
        ok = ~np.isnan(r); out.append(np.column_stack([ix[ok], r[ok], k[ok]]))
    if not out: return np.zeros((0, 3))
    a = np.vstack(out); return a[np.argsort(a[:, 0], kind="stable")]

def sequential(tr):
    keep = []; nxt = -1
    for row in tr:
        if row[0] < nxt: continue
        keep.append(row); nxt = row[0] + row[2] + 1
    return np.array(keep) if keep else np.zeros((0, 3))

def account(spec, lo, hi, start=10.0, lot=0.01):
    d = data(); seq = sequential(trades(spec, lo, hi)); bal = start; eq = [(int(lo), start)]; n = 0; ruined = False; reached = None
    for i, r, k in seq:
        i = int(i); risk = spec["sl"] * d.A[i] * lot * 100
        if risk > bal: continue
        bal += r * risk; n += 1; eq.append((i, bal))
        if reached is None and bal >= 2 * start: reached = str(d.idx[i].date())
        if bal <= 1.0: ruined = True; break
    days = max((d.idx[min(hi, d.n) - 1] - d.idx[lo]).days, 1)
    step = max(1, len(eq) // 120); eqd = [round(v, 2) for _, v in eq[::step]] + [round(eq[-1][1], 2)]
    return dict(final=round(bal, 2), trades=n, ruined=ruined, doubled=reached, daily=round((bal - start) / days, 3), eq=eqd, days=days)

def tv_stats(spec, stress=0.0):
    tr = sequential(trades(spec, *data().tv, stress=stress)); return stats(tr[:, 1]) if len(tr) else stats(np.array([]))

# ------------------------------------------------------------------ geracao / mutacao
def rand_params(fam, rng):
    p = {}
    for k, (a, z, t) in FAMS[fam].items():
        if (fam, k) in CHOICES: p[k] = rng.choice(CHOICES[(fam, k)])
        else: p[k] = rng.randint(a, z) if t is int else round(round(rng.uniform(a, z) * 4) / 4, 2)
    return p

def rand_spec(rng, fam=None, filters=None, tp=None, sl=None, grid=None, hours=None):
    fam = fam or (rng.choice(list(fam_extra.NOVAS)) if rng.random() < 0.25 else rng.choice(list(FAMS))); p = rand_params(fam, rng)      # 25% das ideias novas vêm das famílias remodeladas de robôs abertos
    if fam == "ema_cross": p["b"] = max(p["b"], p["a"] + 3)
    if fam == "macd_hist" or fam == "macd_zero": p["s"] = max(p["s"], p["f"] + 3)
    names = [k for k in data().F if k != "sem filtro"]; nf = rng.choice([0, 1, 1, 2]); fl = sorted(rng.sample(names, nf)) if filters is None else filters
    s = dict(fam=fam, p=p, filters=fl, tp=tp or rng.choice(TPS), sl=sl or rng.choice(SLS))
    if (rng.random() < 0.35) if grid is None else grid: s["grid"] = rand_grid(rng)
    if s.get("grid", {}).get("mode") == "v2" and fam != "gridrsi" and rng.random() < 0.5: s["fam"] = "gridrsi"; s["p"] = rand_params("gridrsi", rng)
    if hours: s["hours"] = sorted(hours)
    if rng.random() < 0.25:      # confluencia: segundo gatilho precisa concordar
        f2 = rng.choice([f for f in FAMS if f != fam and not f.startswith("hora_")]); s["fam2"] = f2; s["p2"] = rand_params(f2, rng)
    if rng.random() < 0.6: s["day"] = rand_day(rng)      # gestor do dia: para de operar ao bater ganho/perda do dia
    return s

def mutate(spec, rng):
    s = json.loads(json.dumps(spec))
    if s.get("hours") and rng.random() < 0.2:
        hrs = set(s["hours"]); h = rng.randrange(24)
        if h in hrs and len(hrs) > 3: hrs.discard(h)
        else: hrs.add(h)
        s["hours"] = sorted(hrs); return s
    if rng.random() < 0.08:
        if s.get("day"): s["day"] = rand_day(rng) if rng.random() < 0.7 else None
        else: s["day"] = rand_day(rng)
        if s["day"] is None: del s["day"]
        return s
    if s.get("fam2") and rng.random() < 0.15:
        k = rng.choice(list(s["p2"]) or [None])
        if k: a, z, t_ = FAMS[s["fam2"]][k]; v = s["p2"][k] * rng.uniform(0.8, 1.25); s["p2"][k] = max(a, min(z, int(round(v)) if t_ is int else round(round(v * 4) / 4, 2))) if (s["fam2"], k) not in CHOICES else s["p2"][k]
        return s
    if "grid" in s and s["grid"].get("mode") == "v2" and rng.random() < 0.5:
        g_ = s["grid"]; k = rng.choice(["step", "levels", "gtp", "slm", "bs", "pause", "mb", "mult"]); ch = {"step": [0.1, 0.15, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0], "gtp": [0.15, 0.25, 0.35, 0.5, 0.75, 1.0, 1.5], "slm": [1.5, 2.0, 2.5, 3.0], "bs": [3, 4, 5, 6, 8], "pause": [6, 12, 24], "mb": [96, 192, 288], "mult": [1.0, 1.5, 2.0]}
        if k == "levels": g_["levels"] = max(2, min(6, g_["levels"] + rng.choice([-1, 1])))
        else: lst = ch[k]; cur = g_.get(k, lst[0]); i0 = min(range(len(lst)), key=lambda q: abs(lst[q] - cur)); g_[k] = lst[max(0, min(len(lst) - 1, i0 + rng.choice([-1, 1])))]
        g_["gsl"] = g_["slm"]; return s
    if "grid" in s and rng.random() < 0.5:
        g_ = s["grid"]
        if rng.random() < 0.3:
            w = rng.choice(["lin", "be", "pir", "mb"])
            if w == "mb": g_["mb"] = rng.choice([96, 192, 288])
            elif w == "pir": g_["mode"] = None if g_.get("mode") == "pir" else "pir"; g_["be"] = False if g_["mode"] else g_.get("be", False)
            else: g_[w] = not g_.get(w, False)
            if g_.get("lin"): g_["mult"] = 1.0
            if g_.get("mode") is None: g_.pop("mode", None)
            return s
        k = rng.choice(list(GRID_R)); a, z, ty = GRID_R[k]; v = g_.get(k, 1.0) * rng.uniform(0.75, 1.3); v = int(round(v)) if ty is int else round(round(v * 4) / 4, 2); g_[k] = max(a, min(z, v))
        if rng.random() < 0.2 and not g_.get("lin"): g_["mult"] = rng.choice(MULTS)
        return s
    what = rng.choice(["tp", "sl", "p", "p", "filt"]) if "grid" not in s else rng.choice(["p", "p", "filt"])
    if what == "tp": s["tp"] = TPS[max(0, min(len(TPS) - 1, TPS.index(s["tp"]) + rng.choice([-1, 1])))]
    elif what == "sl": s["sl"] = SLS[max(0, min(len(SLS) - 1, SLS.index(s["sl"]) + rng.choice([-1, 1])))]
    elif what == "p" and s["p"]:
        k = rng.choice(list(s["p"])); a, z, t = FAMS[s["fam"]][k]; v = s["p"][k]
        if (s["fam"], k) in CHOICES:
            lst = CHOICES[(s["fam"], k)]; s["p"][k] = lst[max(0, min(len(lst) - 1, lst.index(v) + rng.choice([-1, 1])))]; return s
        v = v * rng.uniform(0.8, 1.25); v = int(round(v)) if t is int else round(round(v * 4) / 4, 2); s["p"][k] = max(a, min(z, v))
        if s["fam"] == "ema_cross": s["p"]["b"] = max(s["p"]["b"], s["p"]["a"] + 3)
        if s["fam"] in ("macd_hist", "macd_zero"): s["p"]["s"] = max(s["p"]["s"], s["p"]["f"] + 3)
    else:
        names = [k for k in data().F if k != "sem filtro"]
        if s["filters"] and rng.random() < .5: s["filters"].pop(rng.randrange(len(s["filters"])))
        else:
            n = rng.choice(names)
            if n not in s["filters"] and len(s["filters"]) < 2: s["filters"] = sorted(s["filters"] + [n])
    return s


def rand_day(rng): return {"g": rng.choice([3, 5, 8, 12, 20]), "l": rng.choice([2, 3, 5, 8])}

# ------------------------------------------------------------------ GRID com stop de cesta
M_BARS = 288
GRID_R = {"step": (0.5, 3.0, float), "levels": (2, 8, int), "gtp": (0.5, 3.0, float), "gsl": (0.5, 3.0, float), "tdist": (0.0, 1.5, float), "smult": (1.0, 1.5, float), "shrink": (0.5, 1.0, float)}
MULTS = [1.0, 1.0, 1.5, 2.0]

def rand_grid(rng):
    g = {k: (rng.randint(a, z) if ty is int else round(round(rng.uniform(a, z) * 4) / 4, 2)) for k, (a, z, ty) in GRID_R.items()}; g["mult"] = rng.choice(MULTS)
    if rng.random() < 0.4: g["tdist"] = 0.0
    if rng.random() < 0.5: g["smult"] = 1.0
    if rng.random() < 0.5: g["shrink"] = 1.0
    if rng.random() < 0.15 and g["mult"] == 1.0: g["lin"] = True
    if rng.random() < 0.2: g["be"] = True
    g["mb"] = rng.choice([96, 192, 288])
    if rng.random() < 0.35:      # modelo GridRSI v2
        g = dict(mode="v2", step=rng.choice([0.1, 0.15, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0]), levels=rng.randint(2, 6), gtp=rng.choice([0.15, 0.25, 0.35, 0.5, 0.75, 1.0, 1.5]), slm=rng.choice([1.5, 2.0, 2.0, 2.5, 3.0]),
                 bs=rng.choice([3, 4, 5, 6, 8]), pause=rng.choice([6, 12, 24]), mult=rng.choice([1.0, 1.0, 1.5]), mb=rng.choice([96, 192, 288])); g["gsl"] = g["slm"]; g["tdist"] = 0.0; return g
    if rng.random() < 0.18: g.update(mode="pir", lin=False, be=False, smult=1.0, shrink=1.0, mult=rng.choice([1.0, 1.0, 1.5]))      # piramide a favor da tendencia
    return g

def _units(g):
    Lv = int(g["levels"]); return [j + 1 for j in range(Lv)] if g.get("lin") else [max(1, int(round(g["mult"] ** j))) for j in range(Lv)]

def grid_trade(i, side, g, stress=0.0):
    """Cesta de grid iniciada no open da barra i+1. Pior caso primeiro dentro da barra: SL, depois preenchimento de niveis, depois TP.
    Variantes: passo crescente (smult), unidades lineares (lin), alvo decrescente por nivel (shrink), saida no 0x0 (be), PIRAMIDE (mode=pir: soma ordens a favor, stop acompanha o preco).
    Retorna (pnl_usd_lote001, risco_max_usd, barra_saida, dd_flutuante_min, unidades_preenchidas)."""
    d = data(); n = d.n; e = i + 1
    if e + 2 >= n: return None
    M = min(g.get("mb", M_BARS), n - e); sl_ = slice(e, e + M); A = d.A[i]; S = d.S
    if side == 1: e0 = d.O[e] + S[e]; lowbuy = d.L[sl_] + S[sl_]; hs = d.H[sl_]; ls = d.L[sl_]; cl = d.C[e + M - 1]; upask = d.H[sl_] + S[sl_]
    else: e0 = -d.O[e]; lowbuy = -d.H[sl_]; hs = -(d.L[sl_] + S[sl_]); ls = -(d.H[sl_] + S[sl_]); cl = -(d.C[e + M - 1] + S[e + M - 1]); upask = -d.L[sl_]
    Lv = int(g["levels"]); u = _units(g); sm = g.get("smult", 1.0); offs = A * g["step"] * np.concatenate([[0.0], np.cumsum([sm ** q for q in range(Lv - 1)])])
    if g.get("mode") == "v2":      # estilo GridRSI v2: cada ordem tem TP e SL proprios (SL = slm x TP); novas ordens a cada passo contra o preco; cesta encerra quando todas fecham
        lp = e0 - offs; tpd = g["gtp"] * A; sld = g["slm"] * tpd; risk = float(sum(u[j] * sld for j in range(Lv))); big = 10 ** 9; tf = [0]
        for j in range(1, Lv):
            m = lowbuy <= lp[j]; tf.append(int(np.argmax(m)) if m.any() else M)
        fl = np.zeros(M); pnl = 0.0; units = 0; last = 0
        for j in range(Lv):
            if tf[j] >= M or (j > 0 and tf[j] >= last): break
            s0 = tf[j]; tpp = lp[j] + tpd; slp = lp[j] - sld; a0 = s0 if j == 0 else s0 + 1
            h1 = ls[s0:] <= slp; isl = int(np.argmax(h1)) if h1.any() else big
            h2 = hs[a0:] >= tpp; itp = (a0 - s0 + int(np.argmax(h2))) if h2.any() else big
            if isl == big and itp == big: x = M - 1 - s0; px = float(cl)
            elif isl <= itp: x = isl; px = slp
            else: x = itp; px = tpp
            pnl += u[j] * (px - lp[j]); units += u[j]; fl[s0:s0 + x + 1] += u[j] * (ls[s0:s0 + x + 1] - lp[j]); last = max(last, s0 + x)
        pnl -= stress * S[e] * units
        return float(pnl), risk, e + last, float(min(fl.min(), 0.0)), units
    if g.get("mode") == "pir":
        lp = e0 + offs; slp0 = e0 - g["gsl"] * A; trail = g["gsl"] * A; risk = float(sum(u[j] * (lp[j] - slp0) for j in range(Lv)))
        rmp = np.concatenate([[-np.inf], np.maximum.accumulate(hs)[:-1]]); stop = np.maximum(slp0, rmp - trail); hit = ls <= stop
        if hit.any(): ex = int(np.argmax(hit)); exit_px = float(stop[ex])
        else: ex = M - 1; exit_px = float(cl)
        tf = [0]
        for j in range(1, Lv):
            m = upask >= lp[j]; tf.append(int(np.argmax(m)) if m.any() else M)
        filled = [j for j in range(Lv) if j == 0 or (tf[j] < ex if hit.any() else tf[j] <= ex)]
        pnl = sum(u[j] * (exit_px - lp[j]) for j in filled); units = sum(u[j] for j in filled); pnl -= stress * S[e] * units
        fl = np.zeros(ex + 1)
        for j in filled: fl[tf[j]:] += u[j] * (ls[tf[j]:ex + 1] - lp[j])
        return float(pnl), risk, e + ex, float(fl.min()), units
    lp = e0 - offs; slp = lp[-1] - g["gsl"] * A; risk = float(sum(u[j] * (lp[j] - slp) for j in range(Lv))); sh = g.get("shrink", 1.0); be = g.get("be")
    tpk = [(0.1 if (be and k >= 1) else max(0.15, g["gtp"] * sh ** k)) * A for k in range(Lv)]
    tf = [0]
    for j in range(1, Lv):
        m = lowbuy <= lp[j]; tf.append(int(np.argmax(m)) if m.any() else M)
    sh_ = ls <= slp; tsl = int(np.argmax(sh_)) if sh_.any() else M
    cu = 0.0; cc = 0.0; k_tp = -1; tpbar = M; tpp = 0.0
    for k in range(Lv):
        cu += u[k]; cc += u[k] * lp[k]; start = tf[k]; end = min(tf[k + 1] if k + 1 < Lv else M, tsl + 1)
        if start >= M or start > tsl: break
        tp_ = cc / cu + tpk[k]; hit = hs[start:end] >= tp_
        if hit.any():
            tb = start + int(np.argmax(hit))
            if tb < tsl: k_tp, tpbar, tpp = k, tb, tp_; break
    if k_tp >= 0:
        ex = tpbar; filled = list(range(k_tp + 1)); td = min(g.get("tdist", 0.0) * A, 0.8 * tpk[k_tp]); exit_px = tpp
        if td > 0:      # trailing stop da cesta: o alvo vira ponto de ativacao; sai quando o preco recua td da maxima
            rm = np.maximum.accumulate(np.maximum(hs[tpbar:], tpp)); stop = np.concatenate([[tpp], rm[:-1]]) - td; hit2 = ls[tpbar + 1:] <= stop[1:]
            if hit2.any(): kk = int(np.argmax(hit2)) + 1; ex = tpbar + kk; exit_px = float(stop[kk])
            else: ex = M - 1; exit_px = float(cl)
        pnl = sum(u[j] * (exit_px - lp[j]) for j in filled)
    elif tsl < M: ex = tsl; filled = [j for j in range(Lv) if tf[j] <= tsl]; pnl = sum(u[j] * (slp - lp[j]) for j in filled)
    else: ex = M - 1; filled = [j for j in range(Lv) if tf[j] < M]; pnl = sum(u[j] * (cl - lp[j]) for j in filled)
    units = sum(u[j] for j in filled); pnl -= stress * S[e] * units
    fl = np.zeros(ex + 1)
    for j in filled: fl[tf[j]:] += u[j] * (ls[tf[j]:ex + 1] - lp[j])
    return float(pnl), risk, e + ex, float(fl.min()), units

def grid_run(spec, lo, hi, stress=0.0):
    li, si = spec_masks(spec); sig = sorted([(int(i), 1) for i in li if lo <= i < hi] + [(int(i), -1) for i in si if lo <= i < hi]); out = []; nxt = -1
    for i, side in sig:
        if i < nxt: continue
        r = grid_trade(i, side, spec["grid"], stress)
        if r is None: continue
        out.append((i, r[0], r[1], r[2], r[3], r[4])); nxt = r[2] + 1
    return out

def grid_R(tr): return np.array([x[1] / x[2] for x in tr]) if tr else np.array([])

def grid_account(spec, lo, hi, start=10.0):
    d = data(); bal = start; eq = [(lo, start)]; n = 0; ruined = False; reached = None; worst = 0.0
    for i, pnl, risk, ex, dd, un in grid_run(spec, lo, hi):
        if risk > bal: continue
        if bal + dd <= 1.0: ruined = True; break          # stop-out pela perda flutuante
        bal += pnl; n += 1; eq.append((i, bal)); worst = min(worst, dd)
        if reached is None and bal >= 2 * start: reached = str(d.idx[i].date())
        if bal <= 1.0: ruined = True; break
    days = max((d.idx[min(hi, d.n) - 1] - d.idx[lo]).days, 1); step = max(1, len(eq) // 120); eqd = [round(v, 2) for _, v in eq[::step]] + [round(eq[-1][1], 2)]
    return dict(final=round(bal, 2), trades=n, ruined=ruined, doubled=reached, daily=round((bal - start) / days, 3), eq=eqd, days=days, worst_float=round(worst, 2))

def grid_tv(spec, stress=0.0): return stats(grid_R(grid_run(spec, *data().tv, stress=stress)))

def quality_gate(spec):
    import quality; q = quality.metrics(spec, data(), __import__("sys").modules[__name__], CFG); return q["ok"], q

def tick_gate(spec):
    """ultima barreira: o robo precisa lucrar nos TICKS REAIS (bid/ask, 1 s) de 16/11-10/12/2026, nao so nas velas"""
    import tickcheck; d = data(); lo, hi = tickcheck.window(d); tk = tickcheck.tick_validate(spec, d, spec_masks, _units)
    bp = sum(x[1] for x in grid_run(spec, lo, hi)) if "grid" in spec else None
    ok = tk["n"] >= 8 and tk["pnl"] > 0 and (bp is None or tk["pnl"] >= 0.4 * bp) and tk["worst"] > -0.6 * CFG["bank"]
    return ok, tk, bp

def tail_gate(spec, acc):
    """TRAVA DE CAUDA (auditoria 2026-12-21): spec com grade/martingale — mult > 1.0 ou mais de uma
    posicao aberta ao mesmo tempo (levels > 1 ou unidades lineares) — so aprova se, NO LOTE ESCOLHIDO
    pela tabela de bancas, a pior cesta e o pior flutuante do periodo de desenvolvimento couberem nos
    limites duros de config.py (tail_max_worst_pct / tail_max_float_pct, em % da banca).
    Devolve (ok, info); info=None quando a trava nao se aplica (posicao unica, sem grade)."""
    g = spec.get("grid")
    if not g: return True, None
    mult = float(g.get("mult", 1.0)); levels = int(g.get("levels", 1))
    if not (mult > 1.0 or levels > 1 or g.get("lin")): return True, None
    d = data(); bank = float(acc.get("bank") or CFG["bank"]); lot = float(acc.get("lot", 0.01)); sc = lot / 0.01
    runs = grid_run(spec, 0, d.dev)
    pn = np.array([x[1] * sc for x in runs]) if runs else np.array([0.0])
    fl = np.array([x[4] * sc for x in runs]) if runs else np.array([0.0])
    worst_trade = float(pn.min()); worst_float = float(min(fl.min(), acc.get("worst_float", 0.0)))
    ok = worst_trade >= -CFG["tail_max_worst_pct"] / 100 * bank and worst_float >= -CFG["tail_max_float_pct"] / 100 * bank
    return ok, dict(worst_trade=round(worst_trade, 2), worst_float=round(worst_float, 2), mult=mult, levels=levels, lot=lot, bank=bank)

def evaluate_grid(spec, rng, improve=True):
    st = []; d = data()
    gtr = grid_run(spec, *d.bounds["TREINO"]); t = stats(grid_R(gtr))
    if gtr: hh_ = d.hr[[x[0] for x in gtr]]; t["hs"] = np.bincount(hh_, weights=grid_R(gtr), minlength=24).tolist(); t["hc"] = np.bincount(hh_, minlength=24).tolist()
    ok = t["n"] >= CFG["min_n_treino"] // 2 and t["R"] > 0 and t["PF"] >= CFG["min_pf"]
    st.append(("TREINO", ok, f"{t['n']} cestas | {t['R']:+.3f}R | PF {t['PF']:.2f}", t))
    if not ok: return st, spec, "descartado: treino"
    v = stats(grid_R(grid_run(spec, *d.bounds["VALID"]))); ok = v["n"] >= CFG["min_n_valid"] // 2 and v["R"] > 0 and v["PF"] >= CFG["min_pf"] and v["R"] >= CFG["min_oos_is"] * t["R"]
    st.append(("VALIDAÇÃO", ok, f"{v['n']} cestas | {v['R']:+.3f}R | PF {v['PF']:.2f} | OOS/IS {v['R'] / t['R']:.2f} (mín {CFG['min_oos_is']})", v))
    if not ok: return st, spec, "descartado: validação"
    gs_ = grid_run(spec, *d.bounds["TREINO"], stress=CFG["exec_stress"]) if "grid" in spec else None; ts_ = None if gs_ is not None else sequential(trades(spec, *d.bounds["TREINO"], stress=CFG["exec_stress"]))
    cs = stats(grid_R(gs_)) if gs_ is not None else (stats(ts_[:, 1]) if len(ts_) else stats(np.array([]))); t["Rs"] = cs["R"]      # custos reais pesados, SO no treino (validacao e teste continuam inéditos para a geracao): quem nao lucra aqui nao segue
    ok = cs["R"] > 0
    st.append(("CUSTO REAL", ok, f"treino com custos {CFG['exec_stress']:g}x: {cs['n']} operações | {cs['R']:+.3f}R | PF {cs['PF']:.2f}", cs))
    if not ok: return st, spec, "descartado: não aguenta custos reais"
    bank0 = CFG["bank"]; acc = best_lot(spec, *d.tv, bank0); lot = acc["lot"]; ok = (not acc["ruined"]) and acc["final"] > bank0
    st.append(("CONTA", ok, f"banca US${bank0:.0f} · lote {lot} · final US${acc['final']} | {acc['trades']} cestas | DD {acc['maxdd']}% | pior flutuante US${acc['worst_float']} | dobrou: {acc['doubled'] or 'não'}", acc))
    if not ok: return st, spec, f"descartado: zerou a conta de US${bank0:.0f}" if acc["ruined"] else "descartado: conta sem lucro"
    if acc["doubled"] and improve:
        best, bscore, steps = spec, t["R"] + v["R"], 0
        for _ in range(14):
            c = mutate(best, rng); ct = grid_tv(c)
            if ct["n"] < CFG["min_n_treino"] // 3: continue
            if ct["R"] > bscore / 2 + 0.003 and ct["R"] > 0: best, bscore, steps = c, ct["R"] * 2, steps + 1
        if steps:
            a2 = best_lot(best, *d.tv, bank0)
            if not a2["ruined"] and a2["final"] >= acc["final"] * 0.9: spec, acc, lot = best, a2, a2["lot"]
            else: steps = 0
        st.append(("APRIMORAR", steps > 0, f"{steps} melhorias | US${acc['final']}" if steps else "sem melhoria", acc))
    q_ok, q = quality_gate(spec)
    st.append(("QUALIDADE", q_ok, q["txt"] + f" (exigido: ≥{CFG['q_trades']} ops, PF≥{CFG['q_pf']}, Sharpe≥{CFG['q_sharpe']}, meses+≥{int(CFG['q_months'] * 100)}%, dias+ no mês ≥{int(CFG['q_days'] * 100)}%, {CFG['q_folds']}/5 janelas+)", q))
    if not q_ok: return st, spec, "descartado: qualidade (custos reais)"
    checks = []; s1 = grid_tv(spec, stress=0.5); checks.append(("spread +50%", s1["R"] > 0, f"{s1['R']:+.3f}R"))
    good = sum(1 for _ in range(8) if grid_tv(mutate(spec, rng))["R"] > 0); checks.append(("vizinhança", good >= 5, f"{good}/8 vizinhas positivas"))
    tr = grid_run(spec, *d.tv); pn = np.array([x[1] for x in tr]) if tr else np.array([0.0]); rs = np.random.default_rng(1)
    p5 = float(np.percentile([rs.choice(pn, len(pn)).sum() for _ in range(400)], 5)); checks.append(("Monte Carlo", p5 > 0, f"pior 5%: US${p5:+.1f}"))
    checks += mc_checks(pn)
    fa = grid_account(spec, 0, d.dev, bank0, lot); checks.append(("pior flutuante < banca", fa["worst_float"] > -bank0, f"US${fa['worst_float']} (lote {lot})"))
    full = grid_run(spec, 0, d.dev); wins = tot = 0
    if full:
        yrs = pd.Series([x[1] for x in full], index=d.idx[[x[0] for x in full]]); g = yrs.groupby(pd.Grouper(freq="6MS")).agg(["sum", "count"]); g = g[g["count"] >= 10]; tot = len(g); wins = int((g["sum"] > 0).sum())
    checks.append(("walk-forward 6m", tot >= 4 and wins / tot >= 0.6, f"{wins}/{tot} janelas positivas"))
    te = grid_run(spec, *d.bounds["TESTE"]); o = stats(grid_R(te)); checks.append(("TESTE inédito", o["n"] >= 25 and o["R"] > 0, f"{o['n']} cestas | {o['R']:+.3f}R"))
    checks.append(("conta zerou no período todo", not fa["ruined"], "não zerou" if not fa["ruined"] else "ZEROU"))
    checks.append(("lucro mínimo", fa["daily"] >= CFG["min_robust_daily"] and fa["trades"] >= CFG["min_robust_trades"], f"US${fa['daily']}/dia · {fa['trades']} cestas (mín US${CFG['min_robust_daily']}/dia e {CFG['min_robust_trades']})"))
    ok = all(c[1] for c in checks); st.append(("ROBUSTEZ", ok, " · ".join(f"{n}: {'✔' if k else '✘'} {tx}" for n, k, tx in checks), dict(checks=checks)))
    if not ok: return st, spec, "descartado: falhou na robustez"
    tab, bestb = bank_table(spec, 0, d.dev); hc = CFG["haircut"]; ok = meta_flex_ok(bestb, hc); spec = dict(spec, lot=lot)
    accT = account(spec, *d.bounds["TESTE"], bestb["bank"], bestb["lot"]); vale = bool(bestb["daily"] * hc >= CFG["min_save_daily"] and not accT["ruined"] and accT["final"] > 1.05 * bestb["bank"] and accT["maxdd"] * CFG["dd_mult"] <= CFG["max_save_dd"] and bestb["maxdd"] * CFG["dd_mult"] <= CFG["max_save_dd"] and bestb["dstat"]["pos"] > 1.5 * bestb["dstat"]["neg"])
    vale = vale and q_ok; ok = ok and q_ok
    tk_ok, tk, tbar = tick_gate(spec); vale = vale and tk_ok; ok = ok and tk_ok and vale
    st.append(("TICKS REAIS", tk_ok, f"{tk['n']} cestas nos ticks reais (16/11-10/12): {tk['pnl']:+.1f} US$ (velas deram {tbar:+.1f}) | pior flutuante US${tk['worst']}" if tbar is not None else f"{tk['n']} trades nos ticks reais: {tk['pnl']:+.1f} US$ | pior flutuante US${tk['worst']}", dict(tk)))
    t_ok, tinfo = tail_gate(spec, bestb)      # trava de cauda ANTES do holdout: quem estoura a cauda nem enxerga o periodo intocado
    if tinfo is not None:
        vale = vale and t_ok; ok = ok and t_ok
        st.append(("TRAVA DE CAUDA", t_ok, f"grade/martingale (mult {tinfo['mult']}x, {tinfo['levels']} níveis, lote {tinfo['lot']}): pior cesta US${tinfo['worst_trade']} · pior flutuante US${tinfo['worst_float']} · limites -{CFG['tail_max_worst_pct']:.0f}% / -{CFG['tail_max_float_pct']:.0f}% da banca US${tinfo['bank']:.0f}", tinfo))
        if not t_ok: return st, spec, "descartado: trava de cauda (grade/martingale)"
    ho_ok, ho = holdout_gate(spec, bestb["bank"], bestb["lot"]); vale = vale and ho_ok; ok = ok and ho_ok
    st.append(("HOLDOUT", ho_ok, ho["txt"], dict(final=ho["final"], trades=ho["trades"], maxdd=ho["maxdd"])))
    st.append(("META DIÁRIA", ok, " | ".join(f"US${b}: lote {r['lot']} → US${round(r['daily'] * hc, 2)}/dia (estimativa conservadora: simulação ×{hc})" for b, r in tab.items()) + f" (meta flexível: ≥US${CFG.get('meta_dia_min', 10):g}/dia, meses+ ≥{CFG.get('meses_pos_min_pct', 60):g}% e líquido+ — robô: US${round(bestb['daily'] * hc, 2)}/dia, meses+ {bestb.get('meses_pos_pct', '?')}%) | dias com trade: {bestb['dstat']['pos']} ganhos, {bestb['dstat']['neg']} perdas, {bestb['dstat']['flat']} no 0x0 · melhor dia US${bestb['dstat']['best']}, pior US${bestb['dstat']['worst']}", dict(bestb, vale=vale, daily=round(bestb["daily"] * hc, 3), final=round(bestb["bank"] + (bestb["final"] - bestb["bank"]) * hc, 2), teste=[accT["final"], accT["maxdd"]], tabela={str(b): [r['lot'], round(r['daily'] * hc, 3), round(b + (r['final'] - b) * hc, 2), round(r['maxdd'] * CFG['dd_mult'], 1)] for b, r in tab.items()})))
    return st, spec, ("APROVADO NA FÁBRICA: bateu a meta — aguardando MT5" if ok else ("robusto e vale usar (abaixo da meta)" if vale else "robusto, mas fraco: não salvo"))

# ------------------------------------------------------------------ testes estilo StrategyQuant (Monte Carlo, walk-forward, holdout)
def mc_checks(x, seed=7):
    """Monte Carlo sobre o resultado de cada operacao (x, na unidade do robo): sem os maiores ganhos, operacoes omitidas, ordem embaralhada (drawdown)"""
    x = np.asarray(x, float)
    if len(x) < 30: return [("Monte Carlo extra", False, "poucas operações")]
    rs = np.random.default_rng(seed); tot = float(x.sum()); out = []
    k = max(1, int(len(x) * 0.05)); s2 = float(np.sort(x)[:-k].sum()); out.append(("sem 5% maiores ganhos", s2 > 0, f"{s2:+.1f}"))
    p5 = float(np.percentile([x[rs.random(len(x)) > 0.10].sum() for _ in range(300)], 5)); out.append(("10% das ops omitidas", p5 > 0, f"pior 5%: {p5:+.1f}"))
    dds = []
    for _ in range(300):
        c = np.concatenate([[0.0], np.cumsum(rs.permutation(x))]); dds.append(float((np.maximum.accumulate(c) - c).max()))
    p95 = float(np.percentile(dds, 95)); out.append(("ordem embaralhada: lucro ≥ DD", tot > 0 and tot >= p95, f"lucro {tot:+.1f} · DD 95% {p95:.1f}"))
    return out

def wfo_params(spec):
    """walk-forward com reotimizacao: a cada 6 meses escolhe o melhor alvo/stop nos 12 meses anteriores e testa nos 6 seguintes (so periodo de desenvolvimento)"""
    d = data(); tr = {}
    for tp in TPS:
        for sl in SLS: tr[(tp, sl)] = sequential(trades(dict(spec, tp=tp, sl=sl), 0, d.dev))
    starts = list(pd.date_range("2023-07-01", d.idx[d.dev - 1], freq="6MS")); res = []
    for a in starts:
        ia = int(d.idx.searchsorted(a)); ib = min(int(d.idx.searchsorted(a + pd.DateOffset(months=6))), d.dev); i0 = int(d.idx.searchsorted(a - pd.DateOffset(months=12)))
        best, bs = None, 0.0
        for kx, t in tr.items():
            if not len(t): continue
            m = (t[:, 0] >= i0) & (t[:, 0] < ia)
            if m.sum() >= 30 and t[m, 1].sum() > bs: best, bs = kx, float(t[m, 1].sum())
        if best is None: continue
        t = tr[best]; m = (t[:, 0] >= ia) & (t[:, 0] < ib)
        if m.sum() >= 10: res.append(float(t[m, 1].sum()))
    pos = sum(1 for r in res if r > 0); tot = float(sum(res))
    return ("walk-forward com reotimização", len(res) >= 4 and pos / len(res) >= 0.6 and tot > 0, f"{pos}/{len(res)} janelas positivas · total {tot:+.1f}R")

def holdout_gate(spec, bank, lot):
    """periodo final INTOCADO: nenhum filtro, ranking ou aprendizado anterior o enxergou; so finalistas chegam aqui.
    A margem sobe com o preco do ouro: se o lote escolhido nao abre operacoes la, usa o maior lote menor que consiga operar (avalia a estrategia, nao o lote)"""
    d = data(); lo, hi = d.bounds["HOLDOUT"]; need = 5 if "grid" in spec else 15; a = None
    for lt in sorted([x for x in CFG["lots"] if x <= lot + 1e-9], reverse=True):
        a = account(spec, lo, hi, bank, lt)
        if a["trades"] >= need: break
    ok = (not a["ruined"]) and a["final"] > bank and a["trades"] >= need and a["maxdd"] * CFG["dd_mult"] <= CFG["max_save_dd"]
    a["txt"] = f"período final intocado {d.idx[lo].date()} a {d.idx[hi - 1].date()}: banca US${bank:.0f} · lote {a['lot']} (escolhido {lot}) → US${a['final']} | {a['trades']} ops | DD {a['maxdd']}%"; return ok, a

# ------------------------------------------------------------------ funil
CFG = fabconfig.default_cfg()      # fonte unica: factory/config.py — banca, custos, desconto e portoes vivem LA; o painel sobrescreve chaves em tempo real

def evaluate(spec, rng, improve=True):
    """devolve lista de etapas [(nome, ok, texto, extra)], spec final e veredito"""
    if "grid" in spec: return evaluate_grid(spec, rng, improve)
    st = []; d = data()
    tr = sequential(trades(spec, *d.bounds["TREINO"])); t = stats(tr[:, 1]) if len(tr) else stats(np.array([]))
    if len(tr): hh_ = d.hr[tr[:, 0].astype(int)]; t["hs"] = np.bincount(hh_, weights=tr[:, 1], minlength=24).tolist(); t["hc"] = np.bincount(hh_, minlength=24).tolist()
    ok = t["n"] >= CFG["min_n_treino"] and t["R"] > 0 and t["PF"] >= CFG["min_pf"]
    st.append(("TREINO", ok, f"{t['n']} trades | {t['R']:+.3f}R | PF {t['PF']:.2f}", t))
    if not ok: return st, spec, "descartado: treino"
    va = sequential(trades(spec, *d.bounds["VALID"])); v = stats(va[:, 1]) if len(va) else stats(np.array([]))
    ok = v["n"] >= CFG["min_n_valid"] and v["R"] > 0 and v["PF"] >= CFG["min_pf"] and v["R"] >= CFG["min_oos_is"] * t["R"]
    st.append(("VALIDAÇÃO", ok, f"{v['n']} trades | {v['R']:+.3f}R | PF {v['PF']:.2f} | OOS/IS {v['R'] / t['R']:.2f} (mín {CFG['min_oos_is']})", v))
    if not ok: return st, spec, "descartado: validação"
    gs_ = grid_run(spec, *d.bounds["TREINO"], stress=CFG["exec_stress"]) if "grid" in spec else None; ts_ = None if gs_ is not None else sequential(trades(spec, *d.bounds["TREINO"], stress=CFG["exec_stress"]))
    cs = stats(grid_R(gs_)) if gs_ is not None else (stats(ts_[:, 1]) if len(ts_) else stats(np.array([]))); t["Rs"] = cs["R"]      # custos reais pesados, SO no treino (validacao e teste continuam inéditos para a geracao): quem nao lucra aqui nao segue
    ok = cs["R"] > 0
    st.append(("CUSTO REAL", ok, f"treino com custos {CFG['exec_stress']:g}x: {cs['n']} operações | {cs['R']:+.3f}R | PF {cs['PF']:.2f}", cs))
    if not ok: return st, spec, "descartado: não aguenta custos reais"
    bank0 = CFG["bank"]; acc = best_lot(spec, *d.tv, bank0); lot = acc["lot"]
    ok = (not acc["ruined"]) and acc["final"] > bank0
    st.append(("CONTA", ok, f"banca US${bank0:.0f} · lote {lot} · final US${acc['final']} | {acc['trades']} trades | DD {acc['maxdd']}% | dobrou: {acc['doubled'] or 'não'}", acc))
    if not ok: return st, spec, f"descartado: zerou a conta de US${bank0:.0f}" if acc["ruined"] else "descartado: conta sem lucro"
    if acc["doubled"] and improve:
        best, bscore = spec, t["R"] + v["R"]; steps = 0
        for _ in range(16):
            c = mutate(best, rng); ct = tv_stats(c)
            if ct["n"] < CFG["min_n_treino"] // 2: continue
            sc = ct["R"]
            if sc > bscore + 0.003: best, bscore, steps = c, sc, steps + 1
        if steps:
            a2 = best_lot(best, *d.tv, bank0)
            if not a2["ruined"] and a2["final"] >= acc["final"] * 0.9: spec, acc, lot = best, a2, a2["lot"]
            else: steps = 0
        st.append(("APRIMORAR", steps > 0, f"{steps} melhorias | novo: {spec_name(spec)} | US${acc['final']}" if steps else "sem melhoria", acc))
    q_ok, q = quality_gate(spec)
    st.append(("QUALIDADE", q_ok, q["txt"] + f" (exigido: ≥{CFG['q_trades']} ops, PF≥{CFG['q_pf']}, Sharpe≥{CFG['q_sharpe']}, meses+≥{int(CFG['q_months'] * 100)}%, dias+ no mês ≥{int(CFG['q_days'] * 100)}%, {CFG['q_folds']}/5 janelas+)", q))
    if not q_ok: return st, spec, "descartado: qualidade (custos reais)"
    # robustez
    checks = []
    s1 = tv_stats(spec, stress=0.5); checks.append(("spread +50%", s1["R"] > 0, f"{s1['R']:+.3f}R"))
    nbs = [mutate(spec, rng) for _ in range(10)]; good = sum(1 for c in nbs if tv_stats(c)["R"] > 0); checks.append(("vizinhança", good >= 6, f"{good}/10 vizinhas positivas"))
    seq = sequential(trades(spec, *d.tv)); rr = seq[:, 1] if len(seq) else np.array([0.0]); rs = np.random.default_rng(1)
    mc = [rs.choice(rr, len(rr)).sum() for _ in range(400)]; p5 = float(np.percentile(mc, 5)); checks.append(("Monte Carlo", p5 > 0, f"pior 5%: {p5:+.1f}R"))
    checks += mc_checks(rr); checks.append(wfo_params(spec))
    full = sequential(trades(spec, 0, d.dev)); wins = 0; tot = 0
    if len(full):
        yrs = pd.Series(full[:, 1], index=d.idx[full[:, 0].astype(int)]); g = yrs.groupby(pd.Grouper(freq="6MS")).agg(["sum", "count"]); g = g[g["count"] >= 15]; tot = len(g); wins = int((g["sum"] > 0).sum())
    checks.append(("walk-forward 6m", tot >= 4 and wins / tot >= 0.6, f"{wins}/{tot} janelas positivas"))
    te = sequential(trades(spec, *d.bounds["TESTE"])); o = stats(te[:, 1]) if len(te) else stats(np.array([])); checks.append(("TESTE inédito", o["n"] >= 40 and o["R"] > 0, f"{o['n']} trades | {o['R']:+.3f}R"))
    fa0 = account(spec, 0, d.dev, bank0, lot); checks.append(("conta zerou no período todo", not fa0["ruined"], "não zerou" if not fa0["ruined"] else "ZEROU"))
    checks.append(("lucro mínimo", fa0["daily"] >= CFG["min_robust_daily"] and fa0["trades"] >= CFG["min_robust_trades"], f"US${fa0['daily']}/dia · {fa0['trades']} trades"))
    ok = all(c[1] for c in checks); st.append(("ROBUSTEZ", ok, " · ".join(f"{n}: {'✔' if k else '✘'} {t}" for n, k, t in checks), dict(checks=checks)))
    if not ok: return st, spec, "descartado: falhou na robustez"
    tab, bestb = bank_table(spec, 0, d.dev); hc = CFG["haircut"]; ok = meta_flex_ok(bestb, hc); spec = dict(spec, lot=lot)
    accT = account(spec, *d.bounds["TESTE"], bestb["bank"], bestb["lot"]); vale = bool(bestb["daily"] * hc >= CFG["min_save_daily"] and not accT["ruined"] and accT["final"] > 1.05 * bestb["bank"] and accT["maxdd"] * CFG["dd_mult"] <= CFG["max_save_dd"] and bestb["maxdd"] * CFG["dd_mult"] <= CFG["max_save_dd"] and bestb["dstat"]["pos"] > 1.5 * bestb["dstat"]["neg"])
    vale = vale and q_ok; ok = ok and q_ok
    tk_ok, tk, tbar = tick_gate(spec); vale = vale and tk_ok; ok = ok and tk_ok and vale
    st.append(("TICKS REAIS", tk_ok, f"{tk['n']} cestas nos ticks reais (16/11-10/12): {tk['pnl']:+.1f} US$ (velas deram {tbar:+.1f}) | pior flutuante US${tk['worst']}" if tbar is not None else f"{tk['n']} trades nos ticks reais: {tk['pnl']:+.1f} US$ | pior flutuante US${tk['worst']}", dict(tk)))
    ho_ok, ho = holdout_gate(spec, bestb["bank"], bestb["lot"]); vale = vale and ho_ok; ok = ok and ho_ok
    st.append(("HOLDOUT", ho_ok, ho["txt"], dict(final=ho["final"], trades=ho["trades"], maxdd=ho["maxdd"])))
    st.append(("META DIÁRIA", ok, " | ".join(f"US${b}: lote {r['lot']} → US${round(r['daily'] * hc, 2)}/dia (estimativa conservadora: simulação ×{hc})" for b, r in tab.items()) + f" (meta flexível: ≥US${CFG.get('meta_dia_min', 10):g}/dia, meses+ ≥{CFG.get('meses_pos_min_pct', 60):g}% e líquido+ — robô: US${round(bestb['daily'] * hc, 2)}/dia, meses+ {bestb.get('meses_pos_pct', '?')}%) | dias com trade: {bestb['dstat']['pos']} ganhos, {bestb['dstat']['neg']} perdas, {bestb['dstat']['flat']} no 0x0 · melhor dia US${bestb['dstat']['best']}, pior US${bestb['dstat']['worst']}", dict(bestb, vale=vale, daily=round(bestb["daily"] * hc, 3), final=round(bestb["bank"] + (bestb["final"] - bestb["bank"]) * hc, 2), teste=[accT["final"], accT["maxdd"]], tabela={str(b): [r['lot'], round(r['daily'] * hc, 3), round(b + (r['final'] - b) * hc, 2), round(r['maxdd'] * CFG['dd_mult'], 1)] for b, r in tab.items()})))
    return st, spec, ("APROVADO NA FÁBRICA: bateu a meta — aguardando MT5" if ok else ("robusto e vale usar (abaixo da meta)" if vale else "robusto, mas fraco: não salvo"))


# ------------------------------------------------------------------ contas com lote variavel (bancas US$100..1000)
@lru_cache(maxsize=1)
def day_ids(): return data().idx.values.astype("datetime64[D]").astype("int64")

def _dstat(eq, start):
    ids = day_ids(); ii = np.array([x[0] for x in eq], dtype=int); b = np.array([x[1] for x in eq], dtype=float)
    if len(b) < 2: return dict(pos=0, neg=0, flat=0, best=0.0, worst=0.0, avg=0.0, dias=0)
    u, inv = np.unique(ids[ii[1:]], return_inverse=True); dp = np.bincount(inv, weights=np.diff(b)); eps = 0.002 * start
    return dict(pos=int((dp > eps).sum()), neg=int((dp < -eps).sum()), flat=int((np.abs(dp) <= eps).sum()), best=round(float(dp.max()), 2), worst=round(float(dp.min()), 2), avg=round(float(dp.mean()), 2), dias=len(dp))

def _margin(lot, units, i): return lot * 100 * units * data().O[i] / CFG["leverage"]

def _mstat(eq, start):
    """assertividade mensal da curva de saldo: % de meses com lucro > 0 e o
    numero de meses. O lucro de cada mes e o saldo no fim dele menos o saldo
    no fim do mes anterior (o primeiro mes mede contra o saldo inicial)."""
    d = data(); last = {}; ordem = []
    for i, v in eq:
        k = (d.idx[int(i)].year, d.idx[int(i)].month)
        if k not in last: ordem.append(k)
        last[k] = v
    pn = []; prev = start
    for k in ordem: pn.append(last[k] - prev); prev = last[k]
    if not pn: return 0.0, 0
    return round(100.0 * sum(1 for p in pn if p > 0) / len(pn), 1), len(pn)

def _fin(bal, start, lo, hi, eq, n, ruined, reached, mdd, worst, lot):
    d = data(); days = max((d.idx[min(hi, d.n) - 1] - d.idx[lo]).days, 1); step = max(1, len(eq) // 120); eqd = [round(v, 2) for _, v in eq[::step]] + [round(eq[-1][1], 2)]
    mp, nm = _mstat(eq, start)
    return dict(final=round(bal, 2), trades=n, ruined=ruined, doubled=reached, daily=round((bal - start) / days, 3), eq=eqd, days=days, maxdd=round(mdd, 1), worst_float=round(worst, 2), lot=lot, bank=start, dstat=_dstat(eq, start), meses_pos_pct=mp, n_meses=nm)

def meta_flex_ok(bestb, hc):
    """META FLEXIVEL (Felipe, 2026-12-21): substitui o numero exato de US$/dia.
    Bate a meta quem, na melhor banca da tabela (ja com o desconto
    conservador `hc`): lucra em media >= CFG['meta_dia_min'] (US$10/dia — a
    faixa util e US$10-30/dia), tem >= CFG['meses_pos_min_pct']% dos meses
    positivos (60%) e fecha o periodo com resultado liquido positivo.
    O alvo cheio (meta_dia_alvo = US$30/dia) continua existindo so como
    referencia exibida pela escada/painel — nao e mais o corte."""
    daily = float(bestb.get("daily") or 0) * hc
    meses = float(bestb.get("meses_pos_pct") or 0)
    liquido = float(bestb.get("final") or 0) - float(bestb.get("bank") or 0)
    return daily >= float(CFG.get("meta_dia_min", 10.0)) and meses >= float(CFG.get("meses_pos_min_pct", 60.0)) and liquido > 0

def account(spec, lo, hi, start=None, lot=0.01, seq=None):
    d = data(); start = start or CFG["bank"]
    if "grid" in spec: return grid_account(spec, lo, hi, start, lot)
    seq = sequential(trades(spec, lo, hi)) if seq is None else seq; bal = peak = start; eq = [(int(lo), start)]; n = 0; ruined = False; reached = None; mdd = 0.0
    day = spec.get("day"); ids = day_ids(); cur = -1; dstart = bal; blocked = False
    for i, r, k in seq:
        i = int(i)
        if ids[i] != cur: cur = ids[i]; dstart = bal; blocked = False
        if blocked: continue
        risk = spec["sl"] * d.A[i] * lot * 100
        if risk > bal or _margin(lot, 1, i) > 0.8 * bal: continue
        bal += r * risk; n += 1; eq.append((i, bal)); peak = max(peak, bal); mdd = max(mdd, (peak - bal) / peak * 100)
        if day and (bal - dstart >= day["g"] / 100 * dstart or bal - dstart <= -day["l"] / 100 * dstart): blocked = True
        if reached is None and bal >= 2 * start: reached = str(d.idx[i].date())
        if bal <= 1.0: ruined = True; break
    return _fin(bal, start, lo, hi, eq, n, ruined, reached, mdd, 0.0, lot)

def grid_account(spec, lo, hi, start=None, lot=0.01, runs=None):
    d = data(); start = start or CFG["bank"]; runs = grid_run(spec, lo, hi) if runs is None else runs; sc = lot / 0.01; g = spec["grid"]
    ucap = sum(_units(g)); bal = peak = start; eq = [(lo, start)]; n = 0; ruined = False; reached = None; worst = 0.0; mdd = 0.0
    day = spec.get("day"); ids = day_ids(); cur = -1; dstart = bal; blocked = False; pu = -1
    for i, pnl, risk, ex, dd, un in runs:
        risk *= sc; dd *= sc; pnl *= sc
        if ids[i] != cur: cur = ids[i]; dstart = bal; blocked = False
        if blocked: continue
        if i < pu: continue
        if risk > bal * CFG["risk_pct"] / 100 or _margin(lot, ucap, i) > 0.8 * bal: continue      # limite de risco por cesta (% da banca)
        if g.get("bs") and -dd >= bal * g["bs"] / 100: pnl = -bal * g["bs"] / 100; pu = ex + int(g.get("pause", 24)) * 12      # STOP DE CESTA do GridRSI v2: fecha tudo ao perder X% do saldo e pausa
        if bal + dd <= 1.0: ruined = True; break
        mdd = max(mdd, (peak - (bal + dd)) / peak * 100); bal += pnl; n += 1; eq.append((i, bal)); worst = min(worst, dd); peak = max(peak, bal); mdd = max(mdd, (peak - bal) / peak * 100)
        if reached is None and bal >= 2 * start: reached = str(d.idx[i].date())
        if day and (bal - dstart >= day["g"] / 100 * dstart or bal - dstart <= -day["l"] / 100 * dstart): blocked = True
        if bal <= 1.0: ruined = True; break
    return _fin(bal, start, lo, hi, eq, n, ruined, reached, mdd, worst, lot)

def lots_for(bank): return [x for x in CFG["lots"] if x <= bank / 100 * CFG["lot_per_100"] + 1e-9]

def best_lot(spec, lo, hi, bank):
    """testa todos os lotes para a banca e devolve o de maior lucro sem zerar e com drawdown <= max_dd"""
    if "grid" in spec: runs = grid_run(spec, lo, hi); f = lambda lot: grid_account(spec, lo, hi, bank, lot, runs)
    else: seq = sequential(trades(spec, lo, hi)); f = lambda lot: account(spec, lo, hi, bank, lot, seq)
    res = [f(lot) for lot in lots_for(bank)]; ok = [r for r in res if not r["ruined"] and r["final"] > bank and r["maxdd"] <= CFG["max_dd"]]
    return max(ok, key=lambda r: r["final"]) if ok else res[0]

def best_lot2(spec, bank, full, te):
    """lote da banca: maior lucro no periodo todo, sem zerar, DD<=max_dd e que TAMBEM opere e lucre no periodo de TESTE (margem sobe com o preco do ouro)"""
    ok = []
    for lot in lots_for(bank):
        a = full(lot)
        if a["ruined"] or a["final"] <= bank or a["maxdd"] > CFG["max_dd"]: continue
        b = te(lot)
        if b["trades"] >= 20 and not b["ruined"] and b["final"] > bank: ok.append(a)
    return max(ok, key=lambda r: r["final"]) if ok else full(lots_for(bank)[0])

def bank_table(spec, lo, hi):
    d = data(); tlo, thi = d.bounds["TESTE"]
    if "grid" in spec:
        runs = grid_run(spec, lo, hi); rt = [r for r in runs if tlo <= r[0] < thi]
        full = lambda b: (lambda lot: grid_account(spec, lo, hi, b, lot, runs)); te = lambda b: (lambda lot: grid_account(spec, tlo, thi, b, lot, rt))
    else:
        sq = sequential(trades(spec, lo, hi)); st_ = sequential(trades(spec, tlo, thi))
        full = lambda b: (lambda lot: account(spec, lo, hi, b, lot, sq)); te = lambda b: (lambda lot: account(spec, tlo, thi, b, lot, st_))
    tab = {b: best_lot2(spec, b, full(b), te(b)) for b in CFG["banks"]}; return tab, max(tab.values(), key=lambda r: r["daily"])

# ------------------------------------------------------------------ fabrica (threads + estado)
def _init_proc(): data()
def eval_task(spec, seed, cfg=None):
    if cfg: CFG.update(cfg)      # cada processo tem a sua copia de CFG: leva as configuracoes do painel junto com a tarefa
    return evaluate(spec, random.Random(seed))

def spec_key(spec):
    """identidade da estrategia (mesmos parametros = mesmo robo): 48 bits do sha1 do JSON canonico"""
    return int(hashlib.sha1(json.dumps(spec, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12], 16)

class Factory:
    def __init__(self, workers=10, procs=0):
        self.procs = procs; self.pool = None; self.workers = workers; self.lock = threading.Lock(); self.plock = threading.Lock(); self.inflight = 0; self.seen = set(); self.newk = []; self.chunk = 0; self.pend = []; self.seen_loaded = 0; self.carried = 0; self.mem_dir = None; self.sess = os.environ.get("FAB_SESSION") or time.strftime("%Y%m%d-%H%M%S"); self.events = []; self.eid = 0; self.pace = 6.0; self.paused = False; self.stop = False
        self.counts = dict(repetidos=0, gerados=0, treino=0, valid=0, conta=0, dobrou=0, aprimorados=0, robustos=0, meta=0, holdout=0, holdout_vistos=0); self.hall = []; self.cands = []; self.holdok = []; self.hold_n = 0; self.slots = [dict(slot=i, state="idle") for i in range(workers)]
        self.t0 = time.time(); self.rid = 0; self.queue = []; self.threads = []; self.elite = []; self.elite_d = []; self.elite_late = []; self.evolve = 0.5; self.target_meta = 1; self.learn_p = 0.5; self.L = dict(fam={}, filt={}, tp={}, sl={}, grid={}); self.hs = np.zeros(24); self.hc = np.zeros(24)
        self.seed = fabconfig.new_session_seed()      # seed ALEATORIA por sessao (auditoria 2026-12-21): impressa aqui e salva no aprendizado_<sessao>.json — mesma seed, mesma trajetoria de busca
        print(f"fábrica: sessão {self.sess} · seed da busca {self.seed}")

    def learn_update(self, spec, t0):
        """aprende com o TREINO de cada robo (mesmo os que falharam): media de R por familia, filtro, alvo, stop, grid e por HORA do dia"""
        if t0.get("n", 0) < 30: return
        r = t0["R"]
        with self.lock:
            for tab, key in ((self.L["fam"], spec["fam"]), (self.L["tp"], spec["tp"]), (self.L["sl"], spec["sl"]), (self.L["grid"], "grid" in spec)) + tuple((self.L["filt"], f) for f in (spec["filters"] or ["sem filtro"])):
                a = tab.setdefault(key, [0.0, 0]); a[0] += r; a[1] += 1
            if "hs" in t0: self.hs += np.array(t0["hs"]); self.hc += np.array(t0["hc"])

    def learn_ticks(self, spec, ok):
        """aprende com o resultado nos TICKS REAIS (mais confiavel que a vela): robo que lucra la reforca a familia/filtros/grid; o que perde la enfraquece"""
        r = 0.08 if ok else -0.04
        with self.lock:
            for tab, key in ((self.L["fam"], spec["fam"]), (self.L["grid"], "grid" in spec)) + tuple((self.L["filt"], f) for f in (spec["filters"] or ["sem filtro"])):
                a = tab.setdefault(key, [0.0, 0]); a[0] += r; a[1] += 1

    def _pick(self, tab, options, rng):
        n = sum(v[1] for v in tab.values()) + 1; sc = []
        for o in options:
            a = tab.get(o); sc.append(a[0] / a[1] + 0.12 * math.sqrt(math.log(n) / a[1]) if a and a[1] >= 3 else 0.5)   # exploracao para opcoes pouco testadas
        mx = max(sc); w = [math.exp((s - mx) / 0.06) for s in sc]; return rng.choices(options, w)[0]

    def learned_spec(self, rng):
        """gera o proximo robo usando o que foi aprendido: familia/filtros/alvos que mais deram certo e as MELHORES HORAS"""
        with self.lock: L = {k: dict(v) for k, v in self.L.items()}; hs, hc = self.hs.copy(), self.hc.copy()
        fam = self._pick(L["fam"], list(FAMS), rng); names = [k for k in data().F if k != "sem filtro"]
        nf = rng.choice([0, 1, 1, 2]); fl = []
        for _ in range(nf):
            f = self._pick(L["filt"], names, rng)
            if f not in fl: fl.append(f)
        hours = None
        if hc.sum() > 2000 and rng.random() < 0.8:
            mean = np.where(hc >= 100, hs / np.maximum(hc, 1), -9); order = [int(h) for h in np.argsort(-mean) if mean[h] > -9]; k = rng.randint(4, 10); hours = order[:k] if len(order) >= 4 else None
        return rand_spec(rng, fam=fam, filters=sorted(fl), tp=self._pick(L["tp"], TPS, rng), sl=self._pick(L["sl"], SLS, rng), grid=self._pick(L["grid"], [False, True], rng), hours=hours)

    def learn_view(self):
        with self.lock:
            mean = [round(float(self.hs[h] / self.hc[h]), 3) if self.hc[h] >= 50 else None for h in range(24)]
            fam = sorted(((k, round(v[0] / v[1], 3), v[1]) for k, v in self.L["fam"].items() if v[1] >= 5), key=lambda x: -x[1])[:5]
        return dict(hours=mean, fam=fam)

    def log(self, slot, kind, text):
        with self.lock: self.eid += 1; self.events.append(dict(id=self.eid, t=time.strftime("%H:%M:%S"), slot=slot, kind=kind, text=text)); self.events = self.events[-400:]

    def inject(self, specs, origem="LLM"):
        for s in specs:
            try:
                if s["fam"] in FAMS: self.queue.append(dict(_o=origem, fam=s["fam"], p=s.get("p", {}), filters=[f for f in s.get("filters", []) if f in data().F], tp=float(s.get("tp", 1.5)), sl=float(s.get("sl", 1.0)), **({"grid": s["grid"]} if "grid" in s else {})))
            except Exception: pass

    def wait(self, sec):
        end = time.time() + sec
        while time.time() < end and not self.stop: time.sleep(0.05)

    def worker(self, slot):
        rng = random.Random(self.seed * 64 + slot)      # deriva da seed da sessao (config.py): trajetoria reproduzivel e diferente a cada sessao
        while not self.stop:
            if self.target_meta > 0 and self.counts["meta"] >= self.target_meta and CFG["min_daily"] >= CFG.get("meta_final", 30.0) - 1e-9 and not self.paused:
                self.paused = True; self.log(-1, "veredito", f"META ATINGIDA: {self.counts['meta']} robô(s) bateram US${CFG['min_daily']}/dia. Fábrica parada.")
            while self.paused and not self.stop: time.sleep(0.2)
            with self.lock: self.rid += 1; rid = self.rid
            if self.queue: spec = self.queue.pop(0); origem = spec.pop("_o", "LLM")
            elif self.elite_late and rng.random() < 0.35: spec = mutate(rng.choice(self.elite_late[:25])[1], rng); origem = "evolução dos quase-aprovados"      # foco: robôs que passaram mais etapas do funil
            elif self.elite_d and rng.random() < self.evolve * 0.6: spec = mutate(rng.choice(self.elite_d[:15])[1], rng); origem = "evolução por dias+"      # busca melhorar o % de dias positivos a partir dos melhores
            elif self.elite and rng.random() < self.evolve: spec = mutate(rng.choice(self.elite)[1], rng); origem = "evolução"
            elif (self.counts["gerados"] + self.carried) > 150 and rng.random() < self.learn_p: spec = self.learned_spec(rng); origem = "aprendizado"
            else: spec = rand_spec(rng); origem = "aleatório"
            k = spec_key(spec); tries = 0
            while k in self.seen and tries < 30:      # memoria: nao testa de novo o que ja foi testado (nesta sessao ou nas anteriores)
                tries += 1
                with self.lock: self.counts["repetidos"] += 1
                if tries <= 2 and origem.startswith("evolução por") and self.elite_d: spec = mutate(rng.choice(self.elite_d[:15])[1], rng)
                elif tries <= 2 and origem == "evolução" and self.elite: spec = mutate(rng.choice(self.elite)[1], rng)
                elif tries <= 2 and origem == "aprendizado": spec = self.learned_spec(rng)
                else: spec = rand_spec(rng); origem = "aleatório"      # evolucao/aprendizado esgotaram a vizinhanca: volta a explorar o espaco todo
                k = spec_key(spec)
            if k in self.seen: continue                # nunca testa de novo
            with self.lock: self.seen.add(k); self.newk.append(k)
            if True:
                try: stages, final, verdict = self.run_eval(spec, rng.randrange(1 << 30)) if self.pool else evaluate(spec, rng)
                except Exception as e: self.log(slot, "erro", f"{e!r}"); continue
            t0s = stages[0][3]; self.learn_update(spec, t0s)
            if any(x[0] == "CUSTO REAL" and x[1] for x in stages):      # so os testes caros vao para a memoria permanente (os baratos se refazem em milissegundos)
                with self.lock: self.pend.append(f"{k:012x} {verdict[:60]}")
            tks = [x for x in stages if x[0] == "TICKS REAIS"]
            if tks: self.learn_ticks(spec, tks[0][1])
            prof = sum(1 for x in stages if x[1])      # quantas etapas do funil este robô passou
            if prof >= 4 and not verdict.startswith("APROVADO"):
                with self.lock: self.elite_late.append((prof, spec)); self.elite_late = sorted(self.elite_late, key=lambda x: -x[0])[:40]
            etp = [[x[0], bool(x[1]), str(x[2])[:260]] for x in stages]
            qs = next((x[3] for x in stages if x[0] == "QUALIDADE" and isinstance(x[3], dict) and "dpos" in x[3]), None); dpos_r = qs["dpos"] if qs else None
            if qs and qs.get("pf", 0) >= 1.0 and qs.get("n", 0) >= 150:
                with self.lock: self.elite_d.append((qs["dpos"], spec)); self.elite_d = sorted(self.elite_d, key=lambda x: -x[0])[:40]
            if t0s.get("n", 0) >= 100 and t0s["R"] > -0.02:
                with self.lock:
                    self.elite.append((t0s["R"], spec)); self.elite = sorted(self.elite, key=lambda x: -x[0])[:60]
            pace = self.pace; S = self.slots[slot]; name = spec_name(spec)
            S.update(state="testing", rid=rid, name=name, spec=spec, stages=[], verdict="", eq=[], balance=CFG["bank"])
            self.log(slot, "novo", f"#{rid} gerado ({origem}): {name}"); self.wait(pace * 0.15)
            with self.lock: self.counts["gerados"] += 1
            for nm, ok, txt, extra in stages:
                if "eq" in extra: S["eq"] = extra["eq"]; S["balance"] = extra["final"]
                S["stages"].append(dict(name=nm, ok=ok, text=txt))
                key = {"TREINO": "treino", "VALIDAÇÃO": "valid", "CONTA": "conta", "ROBUSTEZ": "robustos", "META DIÁRIA": "meta", "HOLDOUT": "holdout", "APROVEITAR": ""}.get(nm)
                with self.lock:
                    if ok and key: self.counts[key] += 1
                    if nm == "CONTA" and extra.get("doubled"): self.counts["dobrou"] += 1
                    if nm == "HOLDOUT": self.counts["holdout_vistos"] += 1
                    if nm == "APRIMORAR" and ok: self.counts["aprimorados"] += 1
                self.log(slot, "ok" if ok else "falha", f"#{rid} {nm}: {txt}"); self.wait(pace * 0.2)
            S.update(state="done", verdict=verdict, spec=final, name=spec_name(final))
            if not (verdict.startswith("APROVADO") or "vale usar" in verdict):      # candidatos: passaram da conta mas pararam antes da meta final (nao aprovados)
                okn = [x[0] for x in stages if x[1] and x[0] != "APRIMORAR"]
                if "CUSTO REAL" in okn:
                    bad = next((x for x in stages if not x[1] and x[0] != "APRIMORAR"), None); ex = next((x[3] for x in reversed(stages) if isinstance(x[3], dict) and "daily" in x[3]), {}); cx = next((x[3] for x in stages if x[0] == "CONTA"), {})
                    cs = dict(final) if isinstance(final, dict) else dict(spec)
                    if cx.get("lot") and not cs.get("lot"): cs["lot"] = cx["lot"]
                    cr = dict(etapas=etp, banca=CFG["bank"], rid=rid, name=spec_name(final), spec=cs, passed=okn, stopped=(bad[0] if bad else "?"), why=(bad[2][:160] if bad else ""), verdict=verdict[:200], daily=ex.get("daily"), final=ex.get("final"), t=time.strftime("%H:%M:%S"))
                    with self.lock: self.cands.append(cr); self.cands = sorted(self.cands, key=lambda c: (len(c["passed"]), c["rid"]))[-300:]
            if any(x[0] == "HOLDOUT" and x[1] for x in stages):      # lista propria: tudo que passou no HOLDOUT (aprovado ou nao), com menu de download no painel
                try:
                    okh = [x[0] for x in stages if x[1] and x[0] != "APRIMORAR"]; badh = next((x for x in stages if not x[1] and x[0] != "APRIMORAR"), None); lot_ = next((x[3].get("lot") for x in reversed(stages) if isinstance(x[3], dict) and x[3].get("lot")), None)
                    exh = next((x[3] for x in reversed(stages) if isinstance(x[3], dict) and "daily" in x[3]), {}); csh = dict(final) if isinstance(final, dict) else dict(spec)
                    if lot_ and not csh.get("lot"): csh["lot"] = lot_
                    apr = verdict.startswith("APROVADO") or "vale usar" in verdict
                    hr = dict(etapas=etp, banca=CFG["bank"], rid=rid, name=spec_name(final), spec=csh, passed=okh, stopped=(badh[0] if badh else "—"), why=(badh[2][:160] if badh else "passou em tudo"), verdict=verdict[:200], daily=exh.get("daily"), final=exh.get("final"), dpos=dpos_r, aprovado=apr, sessao=self.sess, t=time.strftime("%d/%m %H:%M"))
                    with self.lock: self.holdok.append(hr); self.holdok = self.holdok[-300:]
                    try: dh = os.path.join(HERE, "aprovados", "holdout"); os.makedirs(dh, exist_ok=True); nz, bz = self.zip_of(hr); open(os.path.join(dh, f"holdout_{self.sess}_{rid}.zip"), "wb").write(bz)
                    except Exception as e: self.log(-1, "erro", f"zip holdout: {e!r}")
                    self.log(-1, "veredito", f"#{rid} PASSOU NO HOLDOUT (parou em: {hr['stopped']}). Está no menu 'Passaram no HOLDOUT' do painel.")
                    if not apr:
                        import telegram_notify; hr2 = dict(hr, tipo="🟠 PASSOU NO HOLDOUT (abaixo da meta, não aprovado)"); telegram_notify.robot(hr2, None, zip_data=self.zip_of(hr2), log=lambda m: self.log(-1, "veredito", m))
                except Exception as e: self.log(-1, "erro", f"holdout lista: {e!r}")
            if verdict.startswith("APROVADO") or "vale usar" in verdict:
                rec = dict(etapas=etp, banca=CFG["bank"], rid=rid, name=spec_name(final), spec=final, tabela=stages[-1][3].get("tabela"), lot=final.get("lot"), verdict=verdict, daily=stages[-1][3].get("daily", 0), final=stages[-1][3].get("final", 0), t=time.strftime("%H:%M:%S"), meta=verdict.startswith("APROVADO"), qual=next((x[3] for x in stages if x[0] == "QUALIDADE"), None))
                with self.lock: self.hall.append(rec)
                if dpos_r is not None: rec["dpos"] = dpos_r
                self.save(rec)
                if CFG.get("meta_auto") and verdict.startswith("APROVADO") and CFG["min_daily"] < CFG.get("meta_final", 30.0) - 1e-9:      # escada da meta em dolares: bateu o nivel -> dobra (ate a meta final)
                    old_m = CFG["min_daily"]; CFG["min_daily"] = round(min(CFG["meta_final"], max(old_m * 2, float(rec.get("daily") or 0) * 1.5)), 2)
                    self.log(-1, "veredito", f"META SUBIU: robô #{rid} bateu US${old_m}/dia. Agora a fábrica busca US${CFG['min_daily']}/dia (meta final US${CFG['meta_final']}).")
                if CFG.get("q_auto") and dpos_r is not None and dpos_r >= CFG["q_days"] and CFG["q_days"] < 0.95:      # escada: bateu o nivel -> procura o proximo (30 -> 40 -> ... -> 70 -> 80 ...)
                    st_ = float(CFG.get("q_step", 0.10)); novo = min(0.95, max(CFG["q_days"] + st_, math.floor(dpos_r / st_ + 1e-9) * st_ + st_)); old_ = CFG["q_days"]; CFG["q_days"] = round(novo, 2)
                    self.log(-1, "veredito", f"NIVEL SUBIU: robô #{rid} teve {dpos_r * 100:.0f}% dos dias positivos no mês (nível era {old_ * 100:.0f}%). Agora a fábrica busca ≥{CFG['q_days'] * 100:.0f}%.")
            self.log(slot, "veredito", f"#{rid} {verdict}"); self.wait(pace * 0.25)

    @staticmethod
    def dna(spec):
        g = spec.get("grid") or {}; return (spec["fam"], spec.get("fam2"), tuple(sorted(spec.get("filters", []))), g.get("mode") or ("grid" if g else "simples"))

    def daily_vec(self, spec):
        """pnl por dia (periodo de desenvolvimento) do robo, para medir correlacao entre robos"""
        import sys, quality; d = data(); E = sys.modules[__name__]; idx, pnl = quality.series(spec, d, E); ids = day_ids(); ud = np.unique(ids[:d.dev])
        v = np.zeros(len(ud)); m = idx < d.dev
        if m.any(): np.add.at(v, np.searchsorted(ud, ids[idx[m]]), pnl[m])
        return v

    def corr_check(self, rec, limit=0.85):
        """SQX remove estrategias correlacionadas: rejeita se a curva diaria acompanha (corr > limite) um robo salvo que rende igual ou mais"""
        try:
            v = self.daily_vec(rec["spec"])
            if (v != 0).sum() < 20: return None
            for f_ in glob.glob(os.path.join(HERE, "aprovados", "*.json")):
                try:
                    o = json.load(open(f_, encoding="utf-8")); w = self.daily_vec(o["spec"])
                    if (w != 0).sum() < 20 or v.std() == 0 or w.std() == 0: continue
                    c = float(np.corrcoef(v, w)[0, 1])
                    if c > limit and rec["daily"] <= o["daily"] * 1.1: return (os.path.basename(f_), c)
                except Exception: pass
        except Exception as e: self.log(-1, "erro", f"correlação: {type(e).__name__}")
        return None

    def save(self, rec):
        try:
            same = []
            for f_ in glob.glob(os.path.join(HERE, "aprovados", "*.json")):
                try: o = json.load(open(f_, encoding="utf-8")); same.append(o) if self.dna(o["spec"]) == self.dna(rec["spec"]) else None
                except Exception: pass
            cv = self.corr_check(rec)
            if cv: self.log(-1, "veredito", f"#{rec['rid']} anda junto com o robô salvo {cv[0]} (correlação diária {cv[1]:.2f}) e não é melhor: não salvo"); return
            if len(same) >= 2 and rec["daily"] <= min(o["daily"] for o in same) * 1.2: self.log(-1, "veredito", f"#{rec['rid']} é parecido com robôs já salvos (mesmo DNA): não salvo, só o melhor de cada ideia fica"); return
            d = os.path.join(HERE, "aprovados"); os.makedirs(d, exist_ok=True)
            json.dump(rec, open(os.path.join(d, f"{'META' if rec['meta'] else 'robusto'}_{rec['rid']}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            import export_mq5; open(os.path.join(export_mq5.MT5, "Include", "FactoryCore.mqh"), "w", encoding="utf-8-sig").write(export_mq5.CORE)
            nm = export_mq5.gen(rec["spec"], rec["rid"], rec["name"] + " | " + rec["verdict"]); self.log(-1, "veredito", f"salvo em factory/aprovados e exportado como EA {nm}.mq5 (pasta Experts do MT5)")
            try:
                nz, bz = self.zip_of(rec); open(os.path.join(d, f"{'META' if rec['meta'] else 'robusto'}_{rec['rid']}.zip"), "wb").write(bz)
            except Exception as e: self.log(-1, "erro", f"zip: {e!r}")
            try:
                import telegram_notify; telegram_notify.robot(rec, os.path.join(export_mq5.MT5, "Experts", nm + ".mq5"), zip_data=self.zip_of(rec), log=lambda m: self.log(-1, "veredito", m))
            except Exception as e: self.log(-1, "erro", f"telegram: {e!r}")
        except Exception as e: self.log(-1, "erro", f"exportar: {e!r}")

    def ea_zip(self, rid):
        """monta o zip para baixar: EA .mq5 + FactoryCore.mqh + json do robo (aprovado ou candidato)"""
        import io, zipfile, export_mq5
        with self.lock: r = next((x for x in list(self.hall) + list(self.cands) + list(self.holdok) if x["rid"] == rid), None)
        if not r: return None, None
        return self.zip_of(r)

    def zip_of(self, r):
        """pacote completo do robo: EA + Include + arquivo .set (parametros) + RELATORIO (ganho %, etapas, timeframe) + json"""
        import io, zipfile, re, export_mq5
        rid = r["rid"]; aprov = "meta" in r or bool(r.get("aprovado"))
        desc = (r["name"] + " | " + (r["verdict"] if aprov else "NAO APROVADO: parou em " + str(r.get("stopped"))))[:150]
        for sub in ("Experts", "Include"): os.makedirs(os.path.join(export_mq5.MT5, sub), exist_ok=True)
        nm = export_mq5.gen(r["spec"], rid, desc); mq5 = open(os.path.join(export_mq5.MT5, "Experts", nm + ".mq5"), "rb").read()
        txt = mq5.decode("utf-8", "ignore")
        inputs = re.findall(r"input\s+(?:double|int|long|bool|string)\s+(\w+)\s*=\s*([^;]+?)\s*;", txt)       # parametros reais do EA, na ordem
        conj = "; Preset do robo " + nm + " (" + r["name"][:90] + ")\n; Simbolo: XAUUSD | Timeframe: M5 (use o grafico M5)\n; MT5: no Testador de Estrategias/ no grafico -> Entradas -> Carregar (botao direito) -> este arquivo\n" + "\n".join(f"{k}={v.split('//')[0].strip()}" for k, v in inputs) + "\n"
        banca = float(r.get("banca") or CFG.get("bank", 1000)); dia = r.get("daily"); fin = r.get("final"); dp = r.get("dpos")
        pct_dia = (dia / banca * 100) if isinstance(dia, (int, float)) else None
        L = [f"RELATORIO DO ROBO {nm}", "=" * 60, f"Nome: {r['name']}", f"Veredito: {r.get('verdict', '')}", "Situação: " + ("AGUARDANDO MT5 — passou em todas as etapas da fábrica; a aprovação final é o veredito APROVADO_MT5 do juiz (Strategy Tester, ticks reais)" if aprov else f"NÃO APROVADO — parou em {r.get('stopped')} ({r.get('why', '')})"), "",
             "SIMBOLO / TIMEFRAME", "  XAUUSD (ouro) | M5 | conta DEMO recomendada | fuso: horário do servidor da corretora (HFM)", "",
             "GANHO (estimativa CONSERVADORA: lucro x0,25 e queda x2,5 em relação à simulação em velas)",
             f"  Banca usada no teste: US${banca:.0f} | lote: {r.get('lot') or r['spec'].get('lot', '?')}",
             f"  Ganho estimado por dia: " + (f"US${dia} = {pct_dia:.2f}% ao dia da banca" if pct_dia is not None else "n/d") + (f" (≈ {pct_dia * 21:.1f}% ao mês de 21 dias úteis, sem juros compostos)" if pct_dia is not None else ""),
             f"  Conta final simulada: US${fin}" if fin is not None else "  Conta final simulada: n/d",
             f"  Dias positivos no mês (média, custo 5x): {dp * 100:.0f}%" if isinstance(dp, (int, float)) else "  Dias positivos no mês: n/d"]
        tab = r.get("tabela") or {}
        if tab: L += ["", "TABELA POR BANCA (lote, US$/dia, conta final, queda máx %)"] + [f"  banca US${b}: {v}" for b, v in tab.items()]
        L += ["", "ETAPAS DA FABRICA (✔ passou / ✘ reprovou) e o que cada uma mediu"] + [f"  {'✔' if e[1] else '✘'} {e[0]}: {e[2]}" for e in (r.get("etapas") or [])]
        if not r.get("etapas"): L.append("  (detalhes por etapa indisponíveis para este robô; veja o .json)")
        L += ["", "CRITÉRIOS USADOS NESTA FÁBRICA", "  " + ", ".join(f"{k}={CFG[k]}" for k in ("min_daily", "q_pf", "q_sharpe", "q_trades", "q_months", "q_days", "q_folds", "min_pf", "min_oos_is", "exec_stress", "haircut", "tail_max_worst_pct", "tail_max_float_pct") if k in CFG),
              "", "PARAMETROS DO EA (também no arquivo " + nm + ".set)"] + [f"  {k} = {v.split('//')[0].strip()}" for k, v in inputs]
        try: L += ["", "PRÉ-VOO (o que o robô deve fazer no MT5, calculado nos dados reais)"] + self.preflight(r["spec"], {k: v.split("//")[0].strip() for k, v in inputs})
        except Exception as ex: L += ["", "PRÉ-VOO indisponível: " + repr(ex)]
        L += ["", "COMO USAR", "  1) Copie Experts/ para MQL5/Experts e Include/ para MQL5/Include; compile no MetaEditor.", "  2) Abra um gráfico XAUUSD (qualquer timeframe) em conta DEMO e arraste o EA. Em Entradas, 'Carregar' e escolha o arquivo .set.",
              "  3) Teste antes no Testador de Estratégias com 'cada tick baseado em ticks reais'. Nenhum resultado garante lucro; o MT5 pode divergir da simulação."]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Experts/" + nm + ".mq5", mq5); z.writestr("Include/FactoryCore.mqh", export_mq5.CORE.encode("utf-8-sig")); z.writestr("Include/FactoryExtra.mqh", export_mq5.EXTRA.encode("utf-8-sig"))
            z.writestr(nm + ".set", conj.encode("utf-16")); z.writestr(nm + "_utf8.set", conj.encode("utf-8"))
            z.writestr("RELATORIO.txt", "\n".join(L).encode("utf-8-sig")); z.writestr(nm + ".json", json.dumps(r, ensure_ascii=False, indent=1, default=str))
            z.writestr("LEIA-ME.txt", ("ROBO FINALISTA: passou em todos os testes da fabrica — AGUARDANDO O JUIZ MT5. A aprovacao final e o veredito APROVADO_MT5 (Strategy Tester com ticks reais, dentro do Colab); sem ele, este robo NAO esta aprovado." if aprov else "ATENCAO: ESTE ROBO NAO FOI APROVADO. Parou em: " + str(r.get("stopped")) + " (" + str(r.get("why")) + ").") + "\nVeja RELATORIO.txt (ganho %, etapas, timeframe) e " + nm + ".set (parametros para carregar no MT5).\n")
        return nm, buf.getvalue()

    def preflight(self, spec, inp):
        """verifica, antes de você usar, se o EA deveria operar: sinais recentes (6 meses), spread, risco da cesta e dicas do testador do MT5"""
        d = data(); li, si = spec_masks(spec); sig = np.r_[li, si]; cut = d.idx.searchsorted(d.idx[-1] - pd.Timedelta(days=180)); rec = sig[sig >= cut]
        out = [f"  sinais nos últimos 6 meses (depois de filtros e horas): {len(rec)} (≈ {len(rec) / 6:.0f} por mês)"]
        if len(rec): out.append(f"  sinais com spread acima de 0,6 x ATR (o EA não entra): {(d.S[rec] / d.A[rec] > 0.6).mean() * 100:.1f}%")
        else: out.append("  ATENÇÃO: nenhum sinal recente — o robô quase não opera nesse período.")
        lot = float(inp.get("InpLot", 0.01) or 0.01)
        if "InpLevels" in inp:
            f = lambda k, dflt=0.0: float(inp.get(k, dflt) or dflt); units = lambda j: (j + 1 if inp.get("InpLinear") == "true" else max(1, round(f("InpMult", 1) ** j)))
            off = lambda j: sum(f("InpStepGrow", 1) ** q for q in range(j)) * f("InpStepAtr"); lv = int(f("InpLevels")); v2 = inp.get("InpV2") == "true"; pir = inp.get("InpPyramid") == "true"
            risk_atr = sum(units(j) * (f("InpBasketSl") * f("InpBasketTp") if v2 else (off(j) + f("InpBasketSl") if pir else off(lv - 1) - off(j) + f("InpBasketSl"))) for j in range(lv))
            atr = float(np.nanmedian(d.A[-20000:])); usd = risk_atr * atr * 100 * lot
            out.append(f"  perda máxima de uma cesta com lote {lot}: ≈ US${usd:.0f} (ATR típico US${atr:.2f}). Compare com a sua banca; o limite InpMaxRiskPct vem DESLIGADO (0).")
        out += ["  no MT5: Testador -> símbolo XAUUSD (o mesmo nome da sua corretora), modelo 'cada tick baseado em ticks reais', conta DEMO/hedging, depósito igual à banca.",
                "  comece o teste 10+ dias ANTES do período que quer avaliar (o robô lê 2600 velas M5 de histórico). Qualquer timeframe serve.",
                "  se não operar: abra a aba 'Diário/Experts' e procure FAB-DIAG: cada linha diz por que não operou (histórico, spread, hora, filtro, risco)."]
        return out

    def load_memory(self, d):
        """carrega o que ja foi testado e o que foi aprendido em sessoes anteriores (pasta d)"""
        self.mem_dir = d; os.makedirs(d, exist_ok=True); n = 0
        for f_ in sorted(glob.glob(os.path.join(d, "vistos_*.txt"))):
            for ln in open(f_, encoding="utf-8"):
                h = ln.split(" ", 1)[0].strip()
                if len(h) == 12:
                    try: self.seen.add(int(h, 16)); n += 1
                    except ValueError: pass
        for f_ in sorted(glob.glob(os.path.join(d, "chaves_*.bin"))):     # TODAS as estrategias ja geradas (blocos de 8 bytes, nunca reescritos)
            try: self.seen.update(int(x) for x in np.fromfile(f_, dtype="<u8"))
            except Exception as e: print("bloco ilegivel:", f_, repr(e))
        self.seen_loaded = len(self.seen)
        for f_ in sorted(glob.glob(os.path.join(d, "holdout_*.json"))):      # robos que passaram no HOLDOUT em sessoes anteriores (rid novo para nao colidir)
            try:
                for h in json.load(open(f_, encoding="utf-8")):
                    self.hold_n += 1; h = dict(h); h["rid_orig"] = h["rid"]; h["rid"] = 9000000 + self.hold_n; h["name"] = h["name"] + f" [sessão {h.get('sessao', '?')}, #{h['rid_orig']}]"; h["carregado"] = True; self.holdok.append(h)
            except Exception as e: print("holdout anterior ilegível:", repr(e))
        fs = sorted(glob.glob(os.path.join(d, "aprendizado_*.json")))
        if fs:
            try:
                j = json.load(open(fs[-1], encoding="utf-8"))
                for nm in ("fam", "filt", "tp", "sl", "grid"): self.L[nm] = {k: list(v) for k, v in j["L"].get(nm, [])}
                self.hs = np.array(j["hs"], dtype=float); self.hc = np.array(j["hc"], dtype=float); self.elite = [(float(a), b) for a, b in j["elite"]]; self.elite_d = [(float(a), b) for a, b in j.get("elite_d", [])]; self.carried = int(j.get("gerados", 0)); CFG["q_days"] = max(CFG["q_days"], float(j.get("q_days", 0))); CFG["min_daily"] = max(CFG["min_daily"], float(j.get("meta_nivel", 0)))
                print(f"memória: {len(self.seen)} estratégias já geradas e aprendizado de {self.carried} robôs carregados de {os.path.basename(fs[-1])}")
            except Exception as e: print("memória de aprendizado ilegível, começando do zero:", repr(e))
        else: print(f"memória: {len(self.seen)} estratégias já geradas carregadas (sem aprendizado salvo ainda)")

    def save_memory(self):
        d = self.mem_dir
        if not d: return
        os.makedirs(d, exist_ok=True)
        with self.lock:
            pend = self.pend; self.pend = []; L = {nm: [[k, list(v)] for k, v in self.L[nm].items()] for nm in self.L}; hs = self.hs.tolist(); hc = self.hc.tolist(); elite = [[sc, sp] for sc, sp in self.elite]; elite_d = [[sc, sp] for sc, sp in self.elite_d]; nivel = CFG.get("q_days", 0.3); g = self.counts["gerados"] + self.carried
        with self.lock: nk = self.newk; self.newk = []
        if nk:
            self.chunk += 1; np.array(nk, dtype="<u8").tofile(os.path.join(d, f"chaves_{self.sess}_{self.chunk:04d}.bin"))
        if pend:
            with open(os.path.join(d, f"vistos_{self.sess}.txt"), "a", encoding="utf-8") as fh: fh.write("\n".join(pend) + "\n")
        with self.lock: mine = [h for h in self.holdok if not h.get("carregado")]
        if mine: json.dump(mine, open(os.path.join(d, f"holdout_{self.sess}.json"), "w", encoding="utf-8"), ensure_ascii=False, default=str)
        fin = os.path.join(d, f"aprendizado_{self.sess}.json"); tmp = fin + ".tmp"
        json.dump(dict(L=L, hs=hs, hc=hc, elite=elite, elite_d=elite_d, q_days=nivel, meta_nivel=CFG["min_daily"], gerados=g, seed=self.seed, t=time.strftime("%Y-%m-%d %H:%M:%S")), open(tmp, "w", encoding="utf-8"), default=lambda o: o.item() if hasattr(o, "item") else str(o)); os.replace(tmp, fin)

    def mem_loop(self):
        while not self.stop:
            self.wait(60)
            try: self.save_memory()
            except Exception as e: self.log(-1, "erro", f"memória: {e!r}")

    def run_eval(self, spec, seed):
        with self.lock: self.inflight += 1
        try:
            for k in range(4):
                try: return self.pool.submit(eval_task, spec, seed, dict(CFG)).result()
                except RuntimeError:      # pool trocado/encerrado enquanto submetia (mudanca de nucleos): tenta no pool novo
                    if k == 3: raise
                    time.sleep(0.3)
        finally:
            with self.lock: self.inflight -= 1

    def set_procs(self, n):
        """muda a quantidade de nucleos em uso com a fabrica rodando: cria o pool novo e deixa o antigo terminar o que ja pegou"""
        n = max(1, min(int(n), os.cpu_count() or 1))
        with self.plock:
            if n == self.procs and self.pool: return n
            from concurrent.futures import ProcessPoolExecutor
            old = self.pool; self.pool = ProcessPoolExecutor(max_workers=n, initializer=_init_proc); self.procs = n
        if old: threading.Thread(target=lambda: old.shutdown(wait=True), daemon=True).start()
        self.log(-1, "veredito", f"núcleos em uso: {n}")
        return n

    def start(self):
        data()
        try: import psutil; psutil.cpu_percent(percpu=True)      # primeira leitura serve so de referencia
        except Exception: pass
        if self.procs > 0:
            from concurrent.futures import ProcessPoolExecutor
            self.pool = ProcessPoolExecutor(max_workers=self.procs, initializer=_init_proc)
        for i in range(self.workers): t = threading.Thread(target=self.worker, args=(i,), daemon=True); t.start(); self.threads.append(t)

    def cpu_view(self):
        try:
            import psutil; per = psutil.cpu_percent(percpu=True); return dict(pct=round(sum(per) / max(len(per), 1)), per=[round(x) for x in per])
        except Exception: return dict(pct=None, per=[])

    def snapshot(self, since=0):
        lv = self.learn_view(); cpu = self.cpu_view()
        with self.lock:
            return dict(learn=lv, counts=dict(self.counts), slots=[dict(s) for s in self.slots], hall=list(self.hall)[-30:], holdok=[{k: v for k, v in c.items() if k != "spec"} for c in self.holdok[::-1]], cands=[{k: v for k, v in c.items() if k != "spec"} for c in sorted(self.cands, key=lambda c: (len(c["passed"]), c["rid"]))[-40:][::-1]], events=[e for e in self.events if e["id"] > since], last=self.eid,
                        cfg=dict(CFG), seed=self.seed, mem=dict(carregados=self.seen_loaded, total=len(self.seen), repetidos=self.counts["repetidos"]), cpu=cpu, inflight=self.inflight, procs=self.procs, max_cores=os.cpu_count() or 1, evolve=self.evolve, learn_p=self.learn_p, pace=self.pace, paused=self.paused, target=self.target_meta, uptime=int(time.time() - self.t0), rate=round(self.counts["gerados"] / max(time.time() - self.t0, 1) * 60, 1))
