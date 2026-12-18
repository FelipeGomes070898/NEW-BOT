"""Emulador do EA do usuario (GridRSI / Dual-AI v5 + protecao v2) em XAUUSD M5 (velas HFM), em Numba.
Le o .mq5 (valores padrao dos `input`) + o .set (valores que o usuario usa) e simula a logica do EA barra a barra.
Aproximacoes (velas M5 em vez de ticks): decisoes no fechamento de cada barra M5; SL/TP/trailing resolvidos com OHLC
(se SL e TP caem na mesma barra, vale o SL); IA (DeepSeek/ChatGPT) NAO e simulada; margem/stop-out nao simulados."""
import os, re, math
from functools import lru_cache
import numpy as np, pandas as pd
from numba import njit

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)

# ------------------------------------------------------------------ parametros
KEYS = ["InpSLTpMult", "InpBasketStopPct", "InpDailyLossStopPct", "InpMaxLotAbs", "InpPauseHoursAfterStop", "InpLotSize", "InpUseDailyProfitPercent", "InpDailyProfitPercent",
        "InpDailyProfit", "InpMaxDrawdown", "InpAllowBuyTrades", "InpAllowSellTrades", "InpAutoDetectDirection", "InpUseCandleAnalysis", "InpCandleTimeframe", "InpCandlesToAnalyze",
        "InpBullishThreshold", "InpAnalyzeVolume", "InpAnalyzeBodies", "InpMinCandleScore", "InpUseBreakoutSystem", "InpResistancePeriod", "InpBreakoutMinPoints",
        "InpMaxRetracementPercent", "InpRequireVolumeConfirmation", "InpVolumeMultiplier", "InpBreakoutConfirmBars", "InpAutoReverseOnBreakout", "InpMinBreakoutForReverse",
        "InpCloseOppositePositions", "InpOpenReversePosition", "InpReverseMinScore", "InpUseRSI", "InpRSIPeriod", "InpRSIOverbought", "InpRSIOversold", "InpUseMACD", "InpUseBollinger",
        "InpBBPeriod", "InpBBDeviation", "InpUseCapitalGrowth", "InpBaseCapital", "InpGrowthFactor", "InpCompoundProfits", "InpMaxLotMultiplier", "InpGridStep", "InpMaxPositions",
        "InpTakeProfit", "InpUseDynamicGrid", "InpRiskPercent", "InpUseMartingale", "InpMartingaleMultiplier", "InpUsePartialClose", "InpUseTrailingStop", "InpTrailingStart",
        "InpTrailingStep", "InpUseBreakEven", "InpBreakEvenStart", "InpBreakEvenProfit", "InpUseSpreadFilter", "InpMaxSpread", "InpUseVolatilityFilter", "InpVolatilityPeriod",
        "InpMinVolatility", "InpAvoidNews", "InpAIControlsLotSize",
        "InpXUseEMA", "InpXEMAPeriod", "InpXUseADX", "InpXADXPeriod", "InpXADXMin", "InpXUseHours", "InpXHourStart", "InpXHourEnd", "InpXUseATRMax", "InpXATRMax", "InpXFixSellMgmt", "InpXVoteOn", "InpXVoteMode", "InpXVoteMin", "InpXVoteMask"]
XDEF = dict(InpXUseEMA=False, InpXEMAPeriod=200, InpXUseADX=False, InpXADXPeriod=14, InpXADXMin=20.0, InpXUseHours=False, InpXHourStart=7, InpXHourEnd=20, InpXUseATRMax=False, InpXATRMax=8.0, InpXFixSellMgmt=False, InpXVoteOn=False, InpXVoteMode=0, InpXVoteMin=4, InpXVoteMask=2047)
for _n, _k in enumerate(KEYS): globals()["I_" + _k[3:]] = _n
NP = len(KEYS)
NEWS_H = np.array([8, 10, 14], dtype=np.int64)      # horas de InpNewsHours ("8:30,10:00,14:30")
TF_MIN = {"PERIOD_M1": 1, "PERIOD_M5": 5, "PERIOD_M15": 15, "PERIOD_M30": 30, "PERIOD_H1": 60, "PERIOD_H4": 240, "PERIOD_D1": 1440}
TF_NUM = {0: 0, 1: 1, 5: 5, 15: 15, 30: 30, 16385: 60, 16388: 240, 16408: 1440}
TF_ENUM = {5: ("PERIOD_M5", 5), 15: ("PERIOD_M15", 15), 30: ("PERIOD_M30", 30), 60: ("PERIOD_H1", 16385)}

def read_text(b):
    if isinstance(b, str): return b
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"): return b.decode("utf-16")
    if b[:3] == b"\xef\xbb\xbf": return b[3:].decode("utf-8")
    try: return b.decode("utf-8")
    except UnicodeDecodeError: return b.decode("cp1252", "replace")

INPUT_RE = re.compile(r'^(\s*input\s+)([A-Za-z_][\w]*)(\s+)(\w+)(\s*=\s*)([^;]+?)(\s*;)(.*)$')
def _val(s):
    s = s.strip()
    if s.lower() in ("true", "false"): return s.lower() == "true"
    if s.startswith('"'): return s.strip('"')
    try: return int(s)
    except ValueError: pass
    try: return float(s)
    except ValueError: return s      # enum

def parse_mq5(txt):
    out = {}
    for ln in txt.splitlines():
        m = INPUT_RE.match(ln)
        if m: out[m.group(4)] = _val(m.group(6))
    return out

def parse_set(txt):
    out = {}
    for ln in txt.splitlines():
        ln = ln.strip()
        if not ln or ln[0] in ";#" or "=" not in ln: continue
        k, v = ln.split("=", 1); out[k.strip()] = _val(v.split("||")[0])
    return out

def tf_minutes(v, chart_tf=15):
    if isinstance(v, str): v = TF_MIN.get(v, chart_tf)
    else: v = TF_NUM.get(int(v), int(v))
    if v == 0: v = chart_tf
    return min((5, 15, 30, 60), key=lambda t: abs(t - v))

def to_vec(par, chart_tf=15):
    v = np.zeros(NP)
    for n, k in enumerate(KEYS):
        x = par.get(k, 0)
        if k == "InpCandleTimeframe": v[n] = tf_minutes(x, chart_tf)
        else: v[n] = float(x) if not isinstance(x, str) else 0.0
    return v

# ------------------------------------------------------------------ dados
@lru_cache(maxsize=1)
def base():
    import engine
    d = engine.data()
    raw = pd.read_csv(os.path.join(ROOT, "XAUUSD_M1.csv"), usecols=["datetime", "tickvol"]); raw["t"] = pd.to_datetime(raw.datetime, format="%Y.%m.%d %H:%M")
    vol = raw.set_index("t").tickvol.resample("5min").sum().reindex(d.idx).fillna(0).values.astype(np.float64)
    day = (d.idx.values.astype("datetime64[D]").astype("int64")).astype(np.int64)
    mon = (d.idx.year.values * 12 + d.idx.month.values).astype(np.int64)
    f = lambda a: np.ascontiguousarray(a, dtype=np.float64)
    return dict(d=d, O=f(d.O), H=f(d.H), L=f(d.L), C=f(d.C), S=f(d.S), V=vol, hr=d.hr.astype(np.int64), mi=d.mi.astype(np.int64), day=day, mon=mon,
                dev=int(d.dev), hold=(int(d.bounds["HOLDOUT"][0]), int(d.bounds["HOLDOUT"][1])), valid_end=int(d.bounds["VALID"][1]), teste=(int(d.bounds["TESTE"][0]), int(d.bounds["TESTE"][1])))

@lru_cache(maxsize=8)
def tfdata(minutes):
    B = base(); d = B["d"]; g = d.idx.values.astype("datetime64[ns]").astype("int64") // (minutes * 60 * 10 ** 9); codes, _ = pd.factorize(g)
    df = pd.DataFrame({"o": B["O"], "h": B["H"], "l": B["L"], "c": B["C"], "v": B["V"]}); grp = df.groupby(codes); f = lambda a: np.ascontiguousarray(np.asarray(a), dtype=np.float64)
    return dict(gi=codes.astype(np.int64), cO=f(grp.o.first()), cH=f(grp.h.max()), cL=f(grp.l.min()), cC=f(grp.c.last()), cV=f(grp.v.sum()),
                fo=f(grp.o.transform("first")), fh=f(grp.h.cummax()), fl=f(grp.l.cummin()), fv=f(grp.v.cumsum()))

@lru_cache(maxsize=16)
def ind_rsi(p):
    T = tfdata(15); B = base(); c = T["cC"]; dl = np.diff(c, prepend=c[0]); ag = pd.Series(np.clip(dl, 0, None)).ewm(alpha=1 / p, adjust=False).mean().values; al = pd.Series(np.clip(-dl, 0, None)).ewm(alpha=1 / p, adjust=False).mean().values
    kk = T["gi"] - 1; ok = kk >= p + 2; k = np.where(ok, kk, 0); d = B["C"] - c[k]; agf = (ag[k] * (p - 1) + np.clip(d, 0, None)) / p; alf = (al[k] * (p - 1) + np.clip(-d, 0, None)) / p
    r = np.where(alf <= 1e-12, 100.0, 100 - 100 / (1 + agf / np.maximum(alf, 1e-12))); return np.where(ok, r, np.nan)

@lru_cache(maxsize=1)
def ind_macd():
    T = tfdata(15); B = base(); c = T["cC"]; ef = pd.Series(c).ewm(span=12, adjust=False).mean().values; es = pd.Series(c).ewm(span=26, adjust=False).mean().values; mc = ef - es; sg = pd.Series(mc).ewm(span=9, adjust=False).mean().values
    kk = T["gi"] - 1; ok = kk >= 40; k = np.where(ok, kk, 0); f1 = 2 / 13 * B["C"] + (1 - 2 / 13) * ef[k]; s1 = 2 / 27 * B["C"] + (1 - 2 / 27) * es[k]; m = f1 - s1; sig = 0.2 * m + 0.8 * sg[k]
    return np.where(ok, m, np.nan), np.where(ok, sig, np.nan)

@lru_cache(maxsize=16)
def ind_bb(p, dev):
    T = tfdata(15); B = base(); c = T["cC"]; cs = np.concatenate([[0.0], np.cumsum(c)]); cs2 = np.concatenate([[0.0], np.cumsum(c * c)])
    kk = T["gi"] - 1; ok = kk >= p + 2; k = np.where(ok, kk, p); s1 = cs[k + 1] - cs[k - p + 2]; s2 = cs2[k + 1] - cs2[k - p + 2]
    m = (s1 + B["C"]) / p; var = np.maximum((s2 + B["C"] ** 2) / p - m * m, 0); sd = np.sqrt(var)
    return np.where(ok, m + dev * sd, np.nan), np.where(ok, m, np.nan), np.where(ok, m - dev * sd, np.nan)

@lru_cache(maxsize=16)
def ind_atr(p):
    T = tfdata(15); c = T["cC"]; pc = np.concatenate([[c[0]], c[:-1]]); tr = np.maximum(T["cH"] - T["cL"], np.maximum(np.abs(T["cH"] - pc), np.abs(T["cL"] - pc))); a = pd.Series(tr).rolling(p).mean().values
    kk = T["gi"] - 1; ok = kk >= p + 1; k = np.where(ok, kk, 0); return np.where(ok, a[k], np.nan)

@lru_cache(maxsize=16)
def ind_ema(p):
    p = max(int(p), 2)
    """EMA(p) do M15 no ultimo candle FECHADO (shift 1), como o EA injetado le"""
    T = tfdata(15); e = pd.Series(T["cC"]).ewm(span=p, adjust=False).mean().values; kk = T["gi"] - 1; ok = kk >= p; return np.where(ok, e[np.where(ok, kk, 0)], np.nan)

@lru_cache(maxsize=16)
def ind_adx(p):
    p = max(int(p), 2)
    """ADX(p) de Wilder no M15, ultimo candle fechado (aproxima o iADX do MT5)"""
    T = tfdata(15); h, l, c = T["cH"], T["cL"], T["cC"]; up = np.diff(h, prepend=h[0]); dn = -np.diff(l, prepend=l[0]); pdm = np.where((up > dn) & (up > 0), up, 0.0); mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    pc = np.concatenate([[c[0]], c[:-1]]); tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc))); w = lambda x: pd.Series(x).ewm(alpha=1 / p, adjust=False).mean().values
    atr = w(tr); pdi = 100 * w(pdm) / np.maximum(atr, 1e-12); mdi = 100 * w(mdm) / np.maximum(atr, 1e-12); dx = 100 * np.abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-12); a = w(dx)
    kk = T["gi"] - 1; ok = kk >= 3 * p; return np.where(ok, a[np.where(ok, kk, 0)], np.nan)


NVOTE = 11
@lru_cache(maxsize=1)
def votes():
    """Matriz n x 11 (int8) com o voto de cada indicador no FECHAMENTO de cada vela M5: +1 sobe, -1 desce, 0 neutro (sem olhar o futuro)"""
    B = base(); C = pd.Series(B["C"]); H = pd.Series(B["H"]); L = pd.Series(B["L"]); O = pd.Series(B["O"]); ew = lambda x, p: x.ewm(span=p, adjust=False).mean()
    d = C.diff(); rs = 100 - 100 / (1 + d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean() / (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean().replace(0, 1e-9))
    m = ew(C, 12) - ew(C, 26); ll = L.rolling(14).min(); hh = H.rolling(14).max(); k = 100 * (C - ll) / (hh - ll + 1e-9); tp = (H + L + C) / 3
    cci = (tp - tp.rolling(20).mean()) / (0.015 * tp.rolling(20).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True) + 1e-9)
    dop = O.groupby(pd.Series(B["day"])).transform("first")
    v = [np.sign(ew(C, 20) - ew(C, 50)), np.sign(C - ew(C, 200)), np.sign(rs - 50) * (abs(rs - 50) > 5), np.sign(m - ew(m, 9)), np.where(k > 60, 1, np.where(k < 40, -1, 0)),
         np.where(cci > 50, 1, np.where(cci < -50, -1, 0)), np.sign(C - C.rolling(20).mean()), np.sign(C - C.shift(6)), np.sign(C - O), np.sign(C - dop), np.sign(ew(C, 48) - ew(C, 144))]
    return np.ascontiguousarray(np.stack([np.nan_to_num(np.asarray(x, float)) for x in v], axis=1).astype(np.int8))

# ------------------------------------------------------------------ kernel
@njit(cache=True)
def _xok(i, dr, P, C, hr, ema, adx, atr, VT):
    """filtros extras injetados no EA (ExtraFilterOk): janela de horas, EMA M15, ADX M15, ATR maximo"""
    if P[I_XUseHours] > 0.5:
        a = int(P[I_XHourStart]); b = int(P[I_XHourEnd]); h = hr[i]
        if a <= b:
            if h < a or h >= b: return False
        elif h < a and h >= b: return False
    if P[I_XUseEMA] > 0.5 and not np.isnan(ema[i]):
        if dr == 1 and C[i] <= ema[i]: return False
        if dr == -1 and C[i] >= ema[i]: return False
    if P[I_XUseADX] > 0.5 and not np.isnan(adx[i]) and adx[i] < P[I_XADXMin]: return False
    if P[I_XUseATRMax] > 0.5 and P[I_UseVolatilityFilter] > 0.5 and not np.isnan(atr[i]) and atr[i] > P[I_XATRMax]: return False
    if P[I_XVoteOn] > 0.5:
        mk = int(P[I_XVoteMask]); net = 0
        for q in range(11):
            if (mk >> q) & 1: net += VT[i, q]
        need = int(P[I_XVoteMin])
        if P[I_XVoteMode] < 0.5:
            if dr == 1 and net < need: return False
            if dr == -1 and net > -need: return False
        else:
            if dr == 1 and net > -need: return False
            if dr == -1 and net < need: return False
    return True

@njit(cache=True)
def _cget(s, i, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv):
    if s == 0: return fo[i], fh[i], fl[i], C[i], fv[i]
    k = gi[i] - s
    if k < 0: return np.nan, np.nan, np.nan, np.nan, np.nan
    return cO[k], cH[k], cL[k], cC[k], cV[k]

@njit(cache=True)
def _candle(i, P, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv):
    """AnalyzeLastCandles(): devolve (permite, %alta, score)"""
    n = int(P[I_CandlesToAnalyze]); thr = P[I_BullishThreshold]; ab = P[I_AnalyzeBodies] > 0.5; av = P[I_AnalyzeVolume] > 0.5
    if gi[i] - n < 0: return False, 0.0, 0
    bull = 0; bear = 0; tbb = 0.0; tbr = 0.0; trb = 0.0; trr = 0.0; bbc = 0; brc = 0; vb = 0.0; vr = 0.0; c0 = 0.0; cl = 0.0
    for s in range(n):
        o, h, l, c, v = _cget(s, i, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv)
        if s == 0: c0 = c
        if s == n - 1: cl = c
        if c > o:
            bull += 1
            if ab: tbb += abs(c - o); bbc += 1
            trb += h - l
            if av: vb += v
        else:
            bear += 1
            if ab: tbr += abs(c - o); brc += 1
            trr += h - l
            if av: vr += v
    abb = tbb / bbc if bbc > 0 else 0.0; abr_range = trb / bull if (bbc > 0 and bull > 0) else 0.0
    arb = tbr / brc if brc > 0 else 0.0; arr_range = trr / bear if (brc > 0 and bear > 0) else 0.0
    pct = bull / n * 100.0; mom = c0 - cl
    if arr_range > 0: strength = abr_range / arr_range
    else: strength = 10.0 if abr_range > 0 else 1.0
    sc = 0
    if pct >= 80: sc += 40
    elif pct >= 70: sc += 35
    elif pct >= thr: sc += 30
    elif pct >= 50: sc += 15
    if ab and abb > 0 and arb > 0:
        br = abb / arb
        if br >= 1.5: sc += 30
        elif br >= 1.2: sc += 25
        elif br >= 1.0: sc += 15
        elif br >= 0.8: sc += 5
    else: sc += 15
    if av and (vb + vr) > 0:
        vr_ = vb / (vb + vr)
        if vr_ >= 0.65: sc += 15
        elif vr_ >= 0.60: sc += 10
        elif vr_ >= 0.55: sc += 5
    else: sc += 7
    mp = mom / 0.01
    if mp > 50: sc += 15
    elif mp > 30: sc += 10
    elif mp > 10: sc += 5
    elif mp > 0: sc += 2
    if sc < P[I_MinCandleScore]: return False, pct, sc
    if pct < thr: return False, pct, sc
    if mom <= 0: return False, pct, sc
    if ab and strength < 0.8: return False, pct, sc
    return True, pct, sc

@njit(cache=True)
def _breakout(i, P, tfsec, lastbo, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv):
    """AnalyzeBreakout(): devolve (rompeu, permite, direcao(+1/-1), pontos, score)"""
    rp = int(P[I_ResistancePeriod]); cb = int(P[I_BreakoutConfirmBars]); pt = 0.01
    if gi[i] - (rp + 5) < 0 or rp <= 3: return False, False, 0, 0.0, 0
    res = -1e18; sup = 1e18
    for s in range(3, rp):
        o, h, l, c, v = _cget(s, i, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv)
        if h > res: res = h
        if l < sup: sup = l
    cur = C[i]; up = False; dn = False; dirn = 0; pts = 0.0; mn = P[I_BreakoutMinPoints]
    if P[I_AllowBuyTrades] > 0.5 and cur > res:
        pts = (cur - res) / pt
        if pts >= mn: up = True; dirn = 1
    if P[I_AllowSellTrades] > 0.5 and cur < sup:
        p2 = (sup - cur) / pt
        if p2 >= mn: dn = True; dirn = -1; pts = p2
    if not up and not dn: return False, False, 0, 0.0, 0
    mx = cur; mnn = cur
    for s in range(cb):
        c = _cget(s, i, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv)[3]
        if c > mx: mx = c
        if c < mnn: mnn = c
    ret = 0.0
    if up:
        rg = mx - res
        if rg > 0: ret = (mx - cur) / rg * 100.0
    else:
        rg = sup - mnn
        if rg > 0: ret = (cur - mnn) / rg * 100.0
    reqv = P[I_RequireVolumeConfirmation] > 0.5; vm = P[I_VolumeMultiplier]; conf = True; avgv = 1.0; bv = 0.0
    if reqv:
        t = 0.0
        for s in range(3, 3 + rp): t += _cget(s, i, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv)[4]
        avgv = t / rp; b = 0.0
        for s in range(cb): b += _cget(s, i, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv)[4]
        bv = b / cb; conf = bv >= avgv * vm
    sc = 0
    if pts >= mn * 2: sc += 30
    elif pts >= mn * 1.5: sc += 25
    elif pts >= mn: sc += 20
    if ret <= 10: sc += 35
    elif ret <= 20: sc += 30
    elif ret <= P[I_MaxRetracementPercent]: sc += 20
    if conf:
        if reqv:
            r = bv / avgv if avgv > 0 else 0.0
            if r >= vm * 1.5: sc += 20
            elif r >= vm * 1.2: sc += 15
            else: sc += 10
        else: sc += 10
    sc += 15
    if ret > P[I_MaxRetracementPercent]: return True, False, dirn, pts, sc
    if reqv and not conf: return True, False, dirn, pts, sc
    if sc < 60: return True, False, dirn, pts, sc
    if lastbo >= 0 and (i - lastbo) * 300 < tfsec * 3: return True, False, dirn, pts, sc
    return True, True, dirn, pts, sc

@njit(cache=True)
def _techscore(i, P, C, rsi, macd, msig, bbU, bbM, bbL, atr):
    sc = 0; mx = 0; bid = C[i]
    if P[I_UseRSI] > 0.5 and not np.isnan(rsi[i]):
        mx += 25; r = rsi[i]
        if r < P[I_RSIOversold]: sc += 25
        elif r < 50: sc += 15
        elif r < P[I_RSIOverbought]: sc += 10
    if P[I_UseMACD] > 0.5 and not np.isnan(macd[i]):
        mx += 25
        if macd[i] > msig[i]: sc += 25
        elif macd[i] > 0: sc += 10
    if P[I_UseBollinger] > 0.5 and not np.isnan(bbL[i]):
        mx += 25
        if bid <= bbL[i]: sc += 25
        elif bid < bbM[i]: sc += 15
        else: sc += 5
    if P[I_UseVolatilityFilter] > 0.5 and not np.isnan(atr[i]):
        mx += 25
        if atr[i] > P[I_MinVolatility] * 1.5: sc += 25
        elif atr[i] > P[I_MinVolatility]: sc += 15
    if mx > 0: return int(sc / mx * 100)
    return 50

@njit(cache=True)
def _direction(i, P, C, rsi, macd, msig, bbU, bbM, bbL):
    """DetectMarketDirection() -> (permite compra, permite venda). Reproduz o EA: lastCandleAnalysis nunca e atualizado, entao conta como sinal neutro."""
    ab = P[I_AllowBuyTrades] > 0.5; asl = P[I_AllowSellTrades] > 0.5
    if P[I_AutoDetectDirection] < 0.5: return ab, asl
    bu = 0; be = 0; tot = 0; bid = C[i]
    if P[I_UseRSI] > 0.5:
        r = rsi[i] if not np.isnan(rsi[i]) else 50.0
        if r > 0:
            tot += 1
            if r < 40: bu += 1
            elif r > 60: be += 1
    if P[I_UseMACD] > 0.5:
        tot += 1
        if not np.isnan(macd[i]) and macd[i] > msig[i]: bu += 1
        else: be += 1
    if P[I_UseBollinger] > 0.5 and (not np.isnan(bbL[i])) and bbL[i] > 0:
        tot += 1
        if bid <= bbL[i]: bu += 1
        elif bid >= bbU[i]: be += 1
    if P[I_UseCandleAnalysis] > 0.5: tot += 1
    if tot > 0:
        if bu / tot >= 0.6: return ab, False
        if be / tot >= 0.6: return False, asl
    return ab, asl

@njit(cache=True)
def _lot(P, bal, capmult, dyngrid, npos):
    base_ = P[I_LotSize]
    if P[I_UseCapitalGrowth] > 0.5: base_ *= capmult
    if P[I_AIControlsLotSize] > 0.5: base_ *= 0.0      # sem IA: multiplicadores zerados (struct global zerada) -> lote minimo
    risk_lot = bal * (P[I_RiskPercent] / 100.0) / max(dyngrid * 1.0, 1e-9)
    f = min(base_, risk_lot)
    if P[I_UseMartingale] > 0.5 and npos > 0: f = base_ * P[I_MartingaleMultiplier] ** npos
    f = max(f, 0.01); f = min(f, 100.0); f = min(f, P[I_MaxLotAbs])
    return round(f * 100.0) / 100.0

@njit(cache=True)
def _closeset(which, bid, ask, n, pd_, pe, pl, psl, ptp, ptb, trb, trp, trl, tre, nt, i):
    """fecha posicoes (which: 0 todas, 1 so compras, -1 so vendas) ao preco atual. devolve (n, nt, pnl)"""
    tot = 0.0; j = 0
    while j < n:
        if which == 0 or pd_[j] == which:
            pnl = (bid - pe[j]) * pl[j] * 100.0 if pd_[j] == 1 else (pe[j] - ask) * pl[j] * 100.0; tot += pnl
            if nt < trb.shape[0]: trb[nt] = i; trp[nt] = pnl; trl[nt] = pl[j]; tre[nt] = ptb[j]; nt += 1
            n -= 1; pd_[j] = pd_[n]; pe[j] = pe[n]; pl[j] = pl[n]; psl[j] = psl[n]; ptp[j] = ptp[n]; ptb[j] = ptb[n]
        else: j += 1
    return n, nt, tot

@njit(cache=True)
def sim(lo, hi, O, H, L, C, S, hr, mi, day, gi, cO, cH, cL, cC, cV, fo, fh, fl, fv, rsi, macd, msig, bbU, bbM, bbL, atr, ema, adx, VT, P, bank, sm, slip, nh, nm, tfsec):
    NPOS = 64; pd_ = np.zeros(NPOS, np.int64); pe = np.zeros(NPOS); pl = np.zeros(NPOS); psl = np.zeros(NPOS); ptp = np.zeros(NPOS); ptb = np.zeros(NPOS, np.int64); n = 0
    CAP = 400000; trb = np.zeros(CAP, np.int64); trp = np.zeros(CAP); trl = np.zeros(CAP); tre = np.zeros(CAP, np.int64); nt = 0
    eq = np.zeros(hi - lo); bal = bank; pt = 0.01
    curday = -1; dailyProfit = 0.0; maxProfit = 0.0; curDD = 0.0; initBal = bank; dayStart = bank; target = 0.0; accum = 0.0; capmult = 1.0; startBal = bank
    pauseUntil = -1; pauseDay = -1; lastEntry = 0.0; dynTP = P[I_TakeProfit]; dynGrid = P[I_GridStep]; lastbo = -1; lastrev = -1; ruined = False
    for i in range(lo, hi):
        if day[i] != curday:
            if curday != -1 and P[I_CompoundProfits] > 0.5 and dailyProfit > 0: accum += dailyProfit
            curday = day[i]; dailyProfit = 0.0; maxProfit = 0.0; curDD = 0.0; initBal = bal; dayStart = bal
            target = bal * P[I_DailyProfitPercent] / 100.0 if P[I_UseDailyProfitPercent] > 0.5 else P[I_DailyProfit]
            if P[I_UseCapitalGrowth] > 0.5:
                cc = bal + (accum if P[I_CompoundProfits] > 0.5 else 0.0); r = cc / P[I_BaseCapital]
                capmult = r if P[I_GrowthFactor] == 1.0 else r ** P[I_GrowthFactor]; capmult = min(capmult, P[I_MaxLotMultiplier]); capmult = max(capmult, 0.1)
        sp = S[i] * sm + slip
        # --- (A) SL/TP dentro da barra
        j = 0
        while j < n:
            hit = False; px = 0.0; pnl = 0.0
            if pd_[j] == 1:
                if L[i] - slip <= psl[j]: hit = True; px = O[i] - slip if O[i] - slip < psl[j] else psl[j]
                elif H[i] - slip >= ptp[j]: hit = True; px = max(ptp[j], O[i] - slip) if O[i] - slip > ptp[j] else ptp[j]
                if hit:
                    pnl = (px - pe[j]) * pl[j] * 100.0
            else:
                if H[i] + sp >= psl[j]: hit = True; px = O[i] + sp if O[i] + sp > psl[j] else psl[j]
                elif L[i] + sp <= ptp[j]: hit = True; px = ptp[j]
                if hit:
                    pnl = (pe[j] - px) * pl[j] * 100.0
            if hit:
                bal += pnl
                if nt < CAP: trb[nt] = i; trp[nt] = pnl; trl[nt] = pl[j]; tre[nt] = ptb[j]; nt += 1
                n -= 1; pd_[j] = pd_[n]; pe[j] = pe[n]; pl[j] = pl[n]; psl[j] = psl[n]; ptp[j] = ptp[n]; ptb[j] = ptb[n]
            else: j += 1
        # --- flutuante (fechamento) e pior flutuante da barra
        bid = C[i] - slip; ask = C[i] + sp; fl_ = 0.0; worst = 0.0
        for j in range(n):
            if pd_[j] == 1: fl_ += (bid - pe[j]) * pl[j] * 100.0; worst += (L[i] - slip - pe[j]) * pl[j] * 100.0
            else: fl_ += (pe[j] - ask) * pl[j] * 100.0; worst += (pe[j] - (H[i] + sp)) * pl[j] * 100.0
        if n > 0 and worst <= -bal * P[I_BasketStopPct] / 100.0:
            n, nt, pn = _closeset(0, L[i] - slip, H[i] + sp, n, pd_, pe, pl, psl, ptp, ptb, trb, trp, trl, tre, nt, i)
            # (compras ao minimo e vendas ao maximo da barra: pessimista)
            bal += pn; fl_ = 0.0; pauseUntil = i + int(P[I_PauseHoursAfterStop]) * 12
        eqv = bal + fl_; eq[i - lo] = eqv
        if eqv <= 0.0: ruined = True; break
        if P[I_UseCapitalGrowth] > 0.5 and abs(bal - startBal) > startBal * 0.05:
            cc = bal + (accum if P[I_CompoundProfits] > 0.5 else 0.0); r = cc / P[I_BaseCapital]
            capmult = r if P[I_GrowthFactor] == 1.0 else r ** P[I_GrowthFactor]; capmult = min(capmult, P[I_MaxLotMultiplier]); capmult = max(capmult, 0.1)
        # --- SafetyGuard
        if n > 0 or True:
            dpl = (bal - dayStart) + fl_
            if dpl <= -dayStart * P[I_DailyLossStopPct] / 100.0:
                n, nt, pn = _closeset(0, bid, ask, n, pd_, pe, pl, psl, ptp, ptb, trb, trp, trl, tre, nt, i); bal += pn; fl_ = 0.0; pauseDay = curday
        if i < pauseUntil or pauseDay == curday: continue
        # --- metricas do dia
        dailyProfit = (bal - initBal) + fl_
        if dailyProfit > maxProfit: maxProfit = dailyProfit
        curDD = dailyProfit - maxProfit
        if curDD <= P[I_MaxDrawdown]: continue
        if dailyProfit >= target:
            if n > 0:
                n, nt, pn = _closeset(0, bid, ask, n, pd_, pe, pl, psl, ptp, ptb, trb, trp, trl, tre, nt, i); bal += pn
            continue
        # --- filtros de mercado
        if P[I_UseSpreadFilter] > 0.5 and S[i] / pt > P[I_MaxSpread]: continue
        if hr[i] == 23 or hr[i] == 0: continue
        if P[I_AvoidNews] > 0.5:
            blk = False
            for q in range(nh):
                if hr[i] == NEWS_H[q] and abs(mi[i] - nm[q]) < 30: blk = True
            if blk: continue
        # --- gestao das posicoes abertas (so compras sao tratadas pelo EA)
        for j in range(n):
            if pd_[j] == 1:
                best = H[i] - slip; ppnt = (best - pe[j]) / pt
                if P[I_UseBreakEven] > 0.5 and ppnt >= P[I_BreakEvenStart]:
                    ns = pe[j] + P[I_BreakEvenProfit] * pt
                    if psl[j] < ns: psl[j] = ns
                if P[I_UseTrailingStop] > 0.5 and ppnt >= P[I_TrailingStart]:
                    ns = best - P[I_TrailingStep] * pt
                    if ns > psl[j] and ns > pe[j]: psl[j] = ns
            elif P[I_XFixSellMgmt] > 0.5:
                ppnt = (pe[j] - (L[i] + sp)) / pt
                if P[I_UseBreakEven] > 0.5 and ppnt >= P[I_BreakEvenStart]:
                    ns = pe[j] - P[I_BreakEvenProfit] * pt
                    if psl[j] > ns: psl[j] = ns
                if P[I_UseTrailingStop] > 0.5 and ppnt >= P[I_TrailingStart]:
                    ns = (L[i] + sp) + P[I_TrailingStep] * pt
                    if ns < psl[j] and ns < pe[j]: psl[j] = ns
            if P[I_UsePartialClose] > 0.5:
                bprice = H[i] - slip if pd_[j] == 1 else 0.0
                prof = (bprice - pe[j]) * pl[j] * 100.0 if pd_[j] == 1 else (pe[j] - ask) * pl[j] * 100.0
                while prof > P[I_TakeProfit] * 0.6 and pl[j] > 0.0101:
                    half = pl[j] / 2.0
                    if abs(round(half * 100.0) - half * 100.0) > 1e-9 or half < 0.01 - 1e-9: break
                    pn = prof / 2.0; bal += pn
                    if nt < CAP: trb[nt] = i; trp[nt] = pn; trl[nt] = half; tre[nt] = ptb[j]; nt += 1
                    pl[j] = half; prof = prof / 2.0
        # --- reversao automatica
        nb = 0; ns_ = 0
        for j in range(n):
            if pd_[j] == 1: nb += 1
            else: ns_ += 1
        if P[I_AutoReverseOnBreakout] > 0.5 and P[I_UseBreakoutSystem] > 0.5 and (nb + ns_) > 0:
            if not (lastrev >= 0 and (i - lastrev) * 300 < tfsec * 5):
                occ, alw, dr, pts, sc = _breakout(i, P, tfsec, lastbo, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv)
                if occ and pts >= P[I_MinBreakoutForReverse] and sc >= P[I_ReverseMinScore]:
                    rev = (ns_ > 0 and dr == 1) or (nb > 0 and dr == -1)
                    if rev:
                        if P[I_CloseOppositePositions] > 0.5:
                            n, nt, pn = _closeset(-dr, bid, ask, n, pd_, pe, pl, psl, ptp, ptb, trb, trp, trl, tre, nt, i); bal += pn
                        if P[I_OpenReversePosition] > 0.5 and n < NPOS and _xok(i, dr, P, C, hr, ema, adx, atr, VT):
                            cnt = 0
                            for j in range(n):
                                if pd_[j] == dr: cnt += 1
                            lt = _lot(P, bal, capmult, dynGrid, cnt)
                            if dr == 1: pe[n] = ask; ptp[n] = ask + dynTP * pt; psl[n] = ask - P[I_SLTpMult] * dynTP * pt
                            else: pe[n] = bid; ptp[n] = bid - dynTP * pt; psl[n] = bid + P[I_SLTpMult] * dynTP * pt
                            pd_[n] = dr; pl[n] = lt; ptb[n] = i; n += 1; lastEntry = pe[n - 1]
                        lastrev = i
        nb = 0; ns_ = 0
        for j in range(n):
            if pd_[j] == 1: nb += 1
            else: ns_ += 1
        tot = nb + ns_
        if tot == 0:
            ab, asl = _direction(i, P, C, rsi, macd, msig, bbU, bbM, bbL)
            if P[I_UseBreakoutSystem] > 0.5:
                occ, alw, dr, pts, sc = _breakout(i, P, tfsec, lastbo, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv)
                if occ and alw and ((dr == 1 and P[I_AllowBuyTrades] > 0.5) or (dr == -1 and P[I_AllowSellTrades] > 0.5)):
                    lastbo = i
                    if not _xok(i, dr, P, C, hr, ema, adx, atr, VT): continue
                    lt = _lot(P, bal, capmult, dynGrid, 0)
                    if dr == 1: pe[0] = ask; ptp[0] = ask + dynTP * pt; psl[0] = ask - P[I_SLTpMult] * dynTP * pt
                    else: pe[0] = bid; ptp[0] = bid - dynTP * pt; psl[0] = bid + P[I_SLTpMult] * dynTP * pt
                    pd_[0] = dr; pl[0] = lt; ptb[0] = i; n = 1; lastEntry = pe[0]; continue
            ok = True
            if P[I_UseCandleAnalysis] > 0.5:
                ok = _candle(i, P, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv)[0]
            if ok:
                dr = 0
                if ab and P[I_AllowBuyTrades] > 0.5: dr = 1
                elif asl and P[I_AllowSellTrades] > 0.5: dr = -1
                if dr != 0 and _xok(i, dr, P, C, hr, ema, adx, atr, VT):
                    lt = _lot(P, bal, capmult, dynGrid, 0)
                    if dr == 1: pe[0] = ask; ptp[0] = ask + dynTP * pt; psl[0] = ask - P[I_SLTpMult] * dynTP * pt
                    else: pe[0] = bid; ptp[0] = bid - dynTP * pt; psl[0] = bid + P[I_SLTpMult] * dynTP * pt
                    pd_[0] = dr; pl[0] = lt; ptb[0] = i; n = 1; lastEntry = pe[0]
        elif tot < int(P[I_MaxPositions]) and lastEntry != 0.0 and n < NPOS:
            if P[I_UseDynamicGrid] > 0.5:
                dynGrid = P[I_GridStep] + nb * 10.0
                if P[I_UseVolatilityFilter] > 0.5 and not np.isnan(atr[i]): dynTP = max(P[I_TakeProfit], atr[i] / pt * 1.5)
                if curDD < -20: dynGrid *= 1.5; dynTP *= 0.8
            if lastEntry - ask >= dynGrid * pt:
                ok = True
                if P[I_UseCandleAnalysis] > 0.5: ok = _candle(i, P, gi, cO, cH, cL, cC, cV, fo, fh, fl, C, fv)[0]
                if ok and _xok(i, 1, P, C, hr, ema, adx, atr, VT) and _techscore(i, P, C, rsi, macd, msig, bbU, bbM, bbL, atr) >= 50:
                    lt = _lot(P, bal, capmult, dynGrid, nb)
                    pe[n] = ask; ptp[n] = ask + dynTP * pt; psl[n] = ask - P[I_SLTpMult] * dynTP * pt; pd_[n] = 1; pl[n] = lt; ptb[n] = i; n += 1; lastEntry = ask
    return eq, trb[:nt], trp[:nt], trl[:nt], tre[:nt], ruined


# ------------------------------------------------------------------ execucao e metricas
def run(par_or_vec, lo, hi, bank=1000.0, stress=0.0, chart_tf=15, with_trades=False):
    B = base(); P = par_or_vec if isinstance(par_or_vec, np.ndarray) else to_vec(par_or_vec, chart_tf)
    tf = int(P[I_CandleTimeframe]); T = tfdata(tf); rsi = ind_rsi(int(P[I_RSIPeriod])); macd, msig = ind_macd(); bu, bm, bl = ind_bb(int(P[I_BBPeriod]), float(P[I_BBDeviation])); atr = ind_atr(int(P[I_VolatilityPeriod]))
    nh = 3; nm = np.array([30, 0, 30], dtype=np.int64)      # "8:30,10:00,14:30" (o EA so compara a hora cheia e |minuto-alvo|<30)
    eq, trb, trp, trl, tre, ruined = sim(lo, hi, B["O"], B["H"], B["L"], B["C"], B["S"], B["hr"], B["mi"], B["day"], T["gi"], T["cO"], T["cH"], T["cL"], T["cC"], T["cV"], T["fo"], T["fh"], T["fl"], T["fv"],
                                         rsi, macd, msig, bu, bm, bl, atr, ind_ema(int(P[I_XEMAPeriod])), ind_adx(int(P[I_XADXPeriod])), votes(), P, float(bank), 1.0 + stress, 0.05 * stress, nh, nm, tf * 60)
    return metrics(eq, trb, trp, trl, lo, hi, bank, ruined, with_trades)

def metrics(eq, trb, trp, trl, lo, hi, bank, ruined, with_trades=False):
    B = base(); day = B["day"][lo:lo + len(eq)]; mon = B["mon"][lo:lo + len(eq)]
    if len(eq) == 0: return dict(ok=False)
    last = np.flatnonzero(np.diff(day, append=day[-1] + 1) != 0); e = eq[last]; pnl_d = np.diff(e, prepend=bank); md = mon[last]; nd = len(last)
    mp = {}; dpm = {}
    for m, x in zip(md, pnl_d): mp.setdefault(m, []).append(x)
    ms = [sum(v) for v in mp.values()]; mpos = float(np.mean([s > 0 for s in ms])) if ms else 0.0
    dpos = float(np.mean([np.mean([x > 0 for x in v]) for v in mp.values()])) if mp else 0.0
    pk = np.maximum.accumulate(np.concatenate([[bank], eq])); ddp = float(((pk[1:] - eq) / np.maximum(pk[1:], 1e-9)).max() * 100.0)
    w = trp[trp > 0].sum() if len(trp) else 0.0; l = -trp[trp < 0].sum() if len(trp) else 0.0; pf = float(w / l) if l > 0 else (99.0 if w > 0 else 0.0)
    net = float(eq[-1] - bank); sd = float(pnl_d.std()); sharpe = float(pnl_d.mean() / sd * math.sqrt(252)) if sd > 0 else 0.0
    cut = np.array_split(np.arange(nd), 4); fe = [float(e[c[-1]] - (e[c[0] - 1] if c[0] > 0 else bank)) for c in cut if len(c)]
    alive = float(np.mean(eq != 0.0))
    out = dict(ok=True, alive=alive, net=net, daily=net / max(nd, 1), daily_pct=net / max(nd, 1) / bank * 100.0, dd=ddp, dd_usd=float((pk[1:] - eq).max()), pf=pf, n=int(len(trp)), mpos=mpos, dpos=dpos, sharpe=sharpe,
               folds=fe, fpos=int(sum(x > 0 for x in fe)), ruined=bool(ruined), final=float(eq[-1]), days=nd, months=len(mp), lot_max=float(trl.max()) if len(trl) else 0.0, lot_avg=float(trl.mean()) if len(trl) else 0.0)
    if with_trades: out["trades"] = trp.copy(); out["eq_day"] = e.copy(); out["day_ids"] = day[last].copy()
    return out

def selftest():
    import time
    par = {k: 0 for k in KEYS}
    par.update(InpSLTpMult=2.0, InpBasketStopPct=4.0, InpDailyLossStopPct=6.0, InpMaxLotAbs=0.5, InpPauseHoursAfterStop=24, InpLotSize=0.01, InpUseDailyProfitPercent=True, InpDailyProfitPercent=1.0, InpMaxDrawdown=-50.0)
    t = time.time(); B = base(); print("dados", time.time() - t)
    return par, B

if __name__ == "__main__":
    selftest()
