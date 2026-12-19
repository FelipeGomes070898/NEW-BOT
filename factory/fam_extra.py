"""Familias de gatilho REMODELADAS a partir de robos livres/abertos do GitHub e do MQL5 (so as IDEIAS, reescritas do zero; nada de codigo copiado):
 - score_trend   : placar de tendencia 0-10 (posicao no range, distancia da EMA em ATR, eficiencia, momentum) - ideia do nyao_scalper_mt5 (BSD-3-Clause, Elriz Wiraswara)
 - ema_rsi_macd  : cruzamento de EMAs + RSI nao esticado + histograma MACD a favor - padrao dos scalpers de ouro M5 abertos
 - vwap_dev      : desvio do VWAP diario (reversao) ou pullback ao VWAP a favor da EMA50 - familia ORB/VWAP dos scripts abertos (sem volume: VWAP = media do preco tipico no dia)
 - fvg_retest    : 1o reteste de um Fair Value Gap (lacuna de 3 velas) com rejeicao - ideia dos EAs FVG/Order Block abertos
Cada familia tem a mesma logica em Python (aqui) e em MQL5 (export_mq5.EXTRA), entao o robo aprovado no emulador roda igual no MT5."""
import numpy as np, pandas as pd

NOVAS = {"score_trend": {"n": (50, 300, int), "a": (50, 300, int), "thr": (5.5, 8.0, float)},
         "ema_rsi_macd": {"a": (3, 30, int), "b": (31, 150, int), "lvl": (60, 80, int)},
         "vwap_dev": {"k": (0.75, 3.0, float), "g": (0, 1, int)},
         "fvg_retest": {"n": (3, 40, int), "k": (0.1, 1.5, float)}}

def _sh(x, k, fill=np.nan):
    y = np.empty_like(x, dtype=float); y[:k] = fill; y[k:] = x[:-k]; return y

def trig(fam, p, d, E):
    """E = modulo engine (reusa ema_arr, rsi_arr, macd_arr, cup, cdn). Retorna (compra, venda) booleanos."""
    O, H, L, C, A = (np.asarray(x, float) for x in (d.O, d.H, d.L, d.C, d.A)); N = len(C)
    if fam == "score_trend":
        n = int(p["n"]); thr = float(p["thr"]); hh = pd.Series(H).rolling(n).max().values; ll = pd.Series(L).rolling(n).min().values
        r1 = np.where(hh > ll, 2 * (C - ll) / np.where(hh > ll, hh - ll, 1) - 1, 0.0)
        r2 = np.clip((C - E.ema_arr(int(p["a"])).astype(float)) / (3 * A), -1, 1)
        m = max(10, n // 2); step = pd.Series(np.abs(np.diff(C, prepend=np.nan))).rolling(m).sum().values
        r3 = np.where(step > 0, (C - _sh(C, m)) / np.where(step > 0, step, 1), 0.0)
        r4 = np.clip((C - _sh(C, n)) / (8 * A), -1, 1)
        s = 5 + 5 * (r1 + r2 + r3 + r4) / 4
        return E.cup(s, thr), E.cdn(s, 10 - thr)
    if fam == "ema_rsi_macd":
        x = E.ema_arr(int(p["a"])).astype(float) - E.ema_arr(int(p["b"])).astype(float); r = E.rsi_arr(14); _, hs = E.macd_arr(12, 26, 9); lv = float(p["lvl"])
        return E.cup(x, 0) & (r < lv) & (hs > 0), E.cdn(x, 0) & (r > 100 - lv) & (hs < 0)
    if fam == "vwap_dev":
        day = pd.Series(d.idx.normalize()); tp = pd.Series((H + L + C) / 3); vw = (tp.groupby(day.values).cumsum() / (tp.groupby(day.values).cumcount() + 1)).values; k = float(p["k"])
        if int(p["g"]) == 0: return E.cup(C - (vw - k * A), 0), E.cdn(C - (vw + k * A), 0)
        e = E.ema_arr(50).astype(float); rising = e > _sh(e, 12); return E.cup(C - vw, 0) & rising, E.cdn(C - vw, 0) & ~rising
    if fam == "fvg_retest":
        n = int(p["n"]); k = float(p["k"]); up = np.zeros(N, bool); dn = np.zeros(N, bool); cmL = np.full(N, np.inf); cmH = np.full(N, -np.inf)
        for m in range(1, n + 1):
            if m >= 2: cmL = np.minimum(cmL, _sh(L, m - 1, np.inf)); cmH = np.maximum(cmH, _sh(H, m - 1, -np.inf))
            Lt, Ht, Lt2, Ht2, At = _sh(L, m), _sh(H, m), _sh(L, m + 2), _sh(H, m + 2), _sh(A, m)
            with np.errstate(invalid="ignore"):
                gb = (Lt > Ht2) & ((Lt - Ht2) >= k * At); top = Lt; up |= gb & (L <= top) & (C > top) & (C > O) & (cmL > top)
                gs = (Ht < Lt2) & ((Lt2 - Ht) >= k * At); bot = Ht; dn |= gs & (H >= bot) & (C < bot) & (C < O) & (cmH < bot)
        return up, dn
    raise KeyError(fam)

def seeds():
    """pontos de partida 'remodelados' dos robos abertos; a fabrica depois muta e testa (funil: treino, validacao, conta, robustez, holdout, meta)"""
    S = []
    base = [("score_trend", {"n": 200, "a": 200, "thr": 5.5}), ("score_trend", {"n": 150, "a": 100, "thr": 6.5}), ("score_trend", {"n": 100, "a": 200, "thr": 7.0}),
            ("ema_rsi_macd", {"a": 5, "b": 13, "lvl": 70}), ("ema_rsi_macd", {"a": 10, "b": 20, "lvl": 70}), ("ema_rsi_macd", {"a": 12, "b": 50, "lvl": 65}),
            ("vwap_dev", {"k": 1.5, "g": 0}), ("vwap_dev", {"k": 2.0, "g": 0}), ("vwap_dev", {"k": 1.0, "g": 1}),
            ("fvg_retest", {"n": 12, "k": 0.5}), ("fvg_retest", {"n": 20, "k": 0.3}), ("fvg_retest", {"n": 8, "k": 0.8})]
    for fam, p in base:
        for fl in ([], ["tendencia EMA288"], ["hora 7-17"], ["ADX>20"], ["vol alta"], ["tendencia EMA288", "hora 7-17"]):
            for tp, sl in ((1.5, 1.0), (2.0, 1.0), (3.0, 1.5), (1.0, 1.0)): S.append(dict(fam=fam, p=dict(p), filters=list(fl), tp=tp, sl=sl))
    return S
