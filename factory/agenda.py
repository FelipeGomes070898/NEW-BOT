"""ROBOS DE POSICOES AGENDADAS (ordens pendentes em escada com fechamento por cesta) - XAUUSD e EURUSD, velas M1.

Ideia: ao ligar (ou quando um sinal aparece) o robo coloca uma ESCADA de ordens pendentes em volta de um ponto de referencia (a "ancora"):
  acima e abaixo, nas distancias d1, d1+passo, d1+2*passo...  cada degrau com seu lote (ex.: 0,01 em 100, 0,02 em 200, ...).
  modo "stop"  : compra-stop acima e venda-stop abaixo (rompimento: a vela bate na ordem e continua)
  modo "limit" : venda-limit acima e compra-limit abaixo (reversao: a vela bate na ordem e RETROCEDE)
Modos da escada: 0 STOP, 1 LIMIT (distancias fixas), 2 FIBONACCI (retracoes da ultima oscilacao + extensoes; para alta e para baixa), 3 PIVOT (R1-R3 / S1-S3 do dia anterior).
Filtros de regime: mercado em ALTA, em BAIXA ou LATERAL; sinais de inicio de pregao (horario) e outros.
Quando o lucro somado da cesta (posicoes abertas) chega no alvo em dolares, fecha TUDO e apaga as pendentes que sobraram; depois de uma pausa
procura uma nova ancora (sinal) e monta a escada de novo. Opcional: stop da cesta em dolares, tempo maximo do ciclo e recolocar se ninguem foi tocado.

Simulador: vela M1 com caminho O-L-H-C (ou O-H-L-C se a vela fechou de alta), compra enche no ASK (bid+spread), venda no BID, gaps entram no preenchimento
a preco pior, o alvo/stop da cesta sao resolvidos no preco exato (a cesta e linear entre dois preenchimentos). Compilado com numba (muito rapido).
A fabrica testa milhares de combinacoes: familias de sinal (com e sem indicadores), distancias, lotes, alvo, stop... e passa pelo funil
TREINO -> ESTRESSE (spread/derrapagem piores) -> VALIDACAO -> TESTE -> HOLDOUT -> META."""
import config as CF
import os, json, time, math, threading, random, io, zipfile
import numpy as np, pandas as pd
from functools import lru_cache
from numba import njit

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SIMB = {"XAUUSD": dict(point=0.01, contrato=100.0, spread_div=100.0, pts=[100, 150, 200, 250, 300, 400, 500], d1p=[100, 100, 150, 200, 300], lot=0.01),
        "EURUSD": dict(point=0.00001, contrato=100000.0, spread_div=1.0, pts=[30, 50, 80, 100, 150, 200, 300], d1p=[50, 80, 100, 150, 200], lot=0.01)}
SPLIT = [("TREINO", 0.0, 0.50), ("VALID", 0.50, 0.70), ("TESTE", 0.70, 0.85), ("HOLDOUT", 0.85, 1.0)]

# ------------------------------------------------------------------ dados
class Dados:
    def __init__(self, simbolo, csv):
        d = pd.read_csv(csv); t = pd.to_datetime(d.datetime, format="%Y.%m.%d %H:%M"); info = SIMB[simbolo]; self.simbolo = simbolo; self.info = info
        self.t = t.values; self.o = d.open.values.astype(np.float64); self.h = d.high.values.astype(np.float64); self.l = d.low.values.astype(np.float64); self.c = d.close.values.astype(np.float64)
        self.sp = np.maximum(d.spread.values.astype(np.float64), 0.0) * info["point"] if simbolo != "XAUUSD" else np.maximum(d.spread.values.astype(np.float64), 0.0) / info["spread_div"]
        med = float(np.median(self.sp[self.sp > 0])) if (self.sp > 0).any() else info["point"] * 20; self.sp = np.where(self.sp <= 0, med, self.sp); self.n = len(self.c)
        s = pd.Series
        c, h, l = s(self.c), s(self.h), s(self.l); tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
        self.atr14 = tr.ewm(alpha=1 / 14, adjust=False).mean().values; self.atr60 = tr.ewm(alpha=1 / 60, adjust=False).mean().values; self.atr300 = tr.ewm(alpha=1 / 300, adjust=False).mean().values
        ts = pd.DatetimeIndex(self.t); self.hr = ts.hour.values; self.mi = ts.minute.values; self.dow = ts.dayofweek.values; self.dia = ts.normalize().values
        e240 = pd.Series(self.c).ewm(span=240, adjust=False).mean(); sl = ((e240 - e240.shift(60)) / np.maximum(self.atr60, 1e-12)).values; self.reg = np.zeros(self.n, np.int8)      # 1 alta, 2 baixa, 3 lateral
        self.reg[(sl > 0.4) & (self.c > e240.values)] = 1; self.reg[(sl < -0.4) & (self.c < e240.values)] = 2; self.reg[np.abs(sl) < 0.25] = 3
        dd = pd.DataFrame({"d": self.dia, "h": self.h, "l": self.l, "c": self.c}); g = dd.groupby("d").agg(h=("h", "max"), l=("l", "min"), c=("c", "last")).shift(1)      # dia anterior
        self.ph = dd.d.map(g.h).values.astype(np.float64); self.pl = dd.d.map(g.l).values.astype(np.float64); self.pc = dd.d.map(g.c).values.astype(np.float64)
        self.bounds = {k: (int(self.n * a), int(self.n * z)) for k, a, z in SPLIT}
        self.dias = {k: max(1, len(np.unique(self.dia[a:z]))) for k, (a, z) in self.bounds.items()}
        self.ini = str(ts[0])[:10]; self.fim = str(ts[-1])[:10]

def regime_adx(D, forcado=0):
    """regime do pacote do usuario (GridAgendado v2): ADX(14)/+DI/-DI + EMA50 em velas M5; 1 alta, 2 baixa, 3 lateral, 0 transicao (nao opera). Cada vela M1 usa a ultima vela M5 FECHADA."""
    if forcado > 0: return np.full(D.n, forcado, np.int8)
    if getattr(D, "_rg", None) is not None: return D._rg
    ix = pd.DatetimeIndex(D.t); df = pd.DataFrame({"o": D.o, "h": D.h, "l": D.l, "c": D.c}, index=ix)
    r5 = df.resample("5min").agg({"o": "first", "h": "max", "l": "min", "c": "last"}).dropna(); h, l, c = r5.h.values, r5.l.values, r5.c.values; cp = np.concatenate([[c[0]], c[:-1]])
    up = np.diff(h, prepend=h[0]); dn = -np.diff(l, prepend=l[0]); pdm = np.where((up > dn) & (up > 0), up, 0.0); mdm = np.where((dn > up) & (dn > 0), dn, 0.0); tr = np.maximum(h - l, np.maximum(np.abs(h - cp), np.abs(l - cp)))
    ew = lambda x: pd.Series(x).ewm(alpha=2 / 15, adjust=False).mean().values; at = np.maximum(ew(tr), 1e-12); pdi = 100 * ew(pdm) / at; mdi = 100 * ew(mdm) / at; adx = ew(100 * np.abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-12)); e50 = pd.Series(c).ewm(span=50, adjust=False).mean().values
    r = np.zeros(len(c), np.int8); r[adx < 20] = 3; r[(adx >= 25) & (pdi > mdi) & (c > e50)] = 1; r[(adx >= 25) & (mdi > pdi) & (c < e50)] = 2
    k = r5.index.searchsorted(ix.floor("5min"), side="left"); D._rg = r[np.clip(k - 1, 0, len(r) - 1)].astype(np.int8); return D._rg

_D = {}
def carregar(simbolo, csv):
    k = (simbolo, csv)
    if k not in _D: _D[k] = Dados(simbolo, csv)
    return _D[k]

def _ema(D, n): return pd.Series(D.c).ewm(span=int(n), adjust=False).mean().values
def _rsi(D, n):
    d = np.diff(D.c, prepend=D.c[0]); up = pd.Series(np.maximum(d, 0)).ewm(alpha=1 / n, adjust=False).mean().values; dn = pd.Series(np.maximum(-d, 0)).ewm(alpha=1 / n, adjust=False).mean().values
    return 100 - 100 / (1 + up / np.maximum(dn, 1e-12))

FAMS = {"sempre": {}, "esticado": {"n": [60, 240, 720], "k": [1.0, 1.5, 2.0, 3.0]}, "rsi": {"n": [7, 14, 30], "lo": [20, 25, 30], "hi": [70, 75, 80]},
        "vela_grande": {"k": [2.0, 3.0, 4.0]}, "compressao": {"r": [0.5, 0.7, 0.85]}, "horario": {"h": [0, 1, 2, 3, 7, 8, 9, 10, 13, 14, 15, 16, 17, 20]}}
FAM_ID = {k: i for i, k in enumerate(FAMS)}

def sinal_fam(D, fam, p):
    if fam == "sempre": return np.ones(D.n, bool)
    if fam == "esticado": return np.abs(D.c - _ema(D, p["n"])) > p["k"] * D.atr60
    if fam == "rsi": r = _rsi(D, p["n"]); return (r < p["lo"]) | (r > p["hi"])
    if fam == "vela_grande": return (D.h - D.l) > p["k"] * D.atr14
    if fam == "compressao": return D.atr14 / np.maximum(D.atr300, 1e-12) < p["r"]
    if fam == "horario": return (D.hr == int(p["h"])) & (D.mi == 0)
    return np.ones(D.n, bool)

def filtros(D, f):
    m = np.ones(D.n, bool)
    if f.get("h0", 0) != 0 or f.get("h1", 24) != 24:
        a, z = f.get("h0", 0), f.get("h1", 24); m &= ((D.hr >= a) & (D.hr < z)) if a < z else ((D.hr >= a) | (D.hr < z))
    v = f.get("vol", 0)
    if v: r = D.atr14 / np.maximum(D.atr300, 1e-12); m &= (r > 1) if v == 1 else (r < 1)
    if f.get("reg"): m &= D.reg == f["reg"]
    if f.get("spmax"): m &= D.sp <= f["spmax"] * D.info["point"]
    if f.get("sexta"): m &= ~((D.dow == 4) & (D.hr >= 18))
    if f.get("spread"): m &= D.sp < 0.3 * D.atr60
    return m

def ancora(D, a):
    return D.c if a == 0 else ((D.h + D.l) / 2 if a == 1 else _ema(D, 60))

@lru_cache(maxsize=48)
def _arr(key_D, fam, pp, fl, anc):
    D = _D[key_D]; p = dict(pp); f = dict(fl)
    return sinal_fam(D, fam, p) & filtros(D, f), ancora(D, anc)

@lru_cache(maxsize=16)
def _niv(key_D, mode, fw):
    D = _D[key_D]
    if mode in (2, 4):
        H = pd.Series(D.h).rolling(int(fw), min_periods=int(fw)).max().values; L = pd.Series(D.l).rolling(int(fw), min_periods=int(fw)).min().values; ok = (np.nan_to_num(H - L) >= 2 * D.atr60) if mode == 2 else (np.nan_to_num(H - L) > 0)
        return np.nan_to_num(H), np.nan_to_num(L), D.c, ok
    if mode == 3:
        ok = ~np.isnan(D.ph) & ((D.ph - D.pl) >= 2 * D.atr60); return np.nan_to_num(D.ph), np.nan_to_num(D.pl), np.nan_to_num(D.pc), ok
    return D.c, D.c, D.c, np.ones(D.n, bool)

def niveis(D, spec):
    k = next(k for k, v in _D.items() if v is D); g = spec["lad"]; return _niv(k, g["mode"], g.get("fw", 240))

def arrays(D, spec):
    k = next(k for k, v in _D.items() if v is D)
    sg, an = _arr(k, spec["fam"], tuple(sorted(spec["p"].items())), tuple(sorted(spec["filt"].items())), spec["anc"])
    md = spec["lad"]["mode"]
    if md >= 2: sg = sg & niveis(D, spec)[3]
    if md >= 4: sg = sg & (D.mi % 5 == 4)      # o robo do pacote arma 1x por vela M5 nova
    return sg, an

# ------------------------------------------------------------------ simulador (numba)
@njit(cache=True, nogil=True)
def _f(Q, C0, nsw, K, x, spj): return K * (Q * x + C0 - nsw * spj)

@njit(cache=True, nogil=True)
def rodar_ciclos(o, h, l, c, sp, U, sig, anc, X0, X1, X2, RG, HR, lo, hi, P, res):
    mode = int(P[0]); N = int(P[1]); d1 = P[3]; ds = P[4]; gr = P[5]; lot0 = P[6]; linc = P[7]; lmul = P[8]; lotmax = P[9]; tp = P[10]; slu = P[11]
    mb = int(P[12]); rebar = int(P[13]); cool = int(P[14]); K = P[15]; slip = P[16]; smul = P[17]; side = int(P[18]); comm = P[19]; rgside = int(P[20]); pexp = int(P[21]); hfim = int(P[22]); fimp = int(P[23]); ptv = P[24]
    M = 2 * N; lots = np.empty(N); dist = np.empty(N)
    for k in range(N):
        w = lot0 * (1.0 + k * linc) * (lmul ** k); w = np.floor(w * 100.0 + 0.5) / 100.0
        if w < 0.01: w = 0.01
        if w > lotmax: w = lotmax
        lots[k] = w
        dist[k] = d1 if k == 0 else dist[k - 1] + ds * (gr ** (k - 1))
    FIB = np.array([0.236, 0.382, 0.5, 0.618, 0.786, 1.0]); EXT = np.array([0.272, 0.618, 1.0, 1.272, 1.618, 2.0])
    L = np.empty(M); sd = np.empty(M); wl = np.empty(M); up = np.empty(M, np.bool_); fl = np.empty(M, np.bool_); act = np.empty(M, np.bool_)
    ncyc = 0; maxc = res.shape[0]; i = lo
    while i < hi - 3 and ncyc < maxc:
        if not sig[i]:
            i += 1; continue
        rg = RG[i]
        if rgside == 1 and rg == 0:      # regime de TRANSICAO: nao arma
            i += 1; continue
        a = anc[i]; u = U[i]; si = sp[i] * smul; e = i + 1; na = 0; nbz = 0; nsz = 0
        if mode == 4:      # v2.13: uniao dos niveis Fibo medidos das duas pontas; abaixo do preco = Buy Limit, acima = Sell Limit; lote por PROXIMIDADE
            Hs = X0[i]; Ls = X1[i]; Rg = Hs - Ls; cand = np.empty(10); nc = 0; bl = np.empty(10); sl2 = np.empty(10)
            for ii in range(5):
                for zz in range(2):
                    v = (Hs - Rg * FIB[ii]) if zz == 0 else (Ls + Rg * FIB[ii]); dup = False
                    for jj in range(nc):
                        if abs(cand[jj] - v) < ptv * 0.6: dup = True
                    if not dup: cand[nc] = v; nc += 1
            for jj in range(nc):
                v = cand[jj]
                if v < c[i] + si: bl[nbz] = v; nbz += 1
                elif v > c[i]: sl2[nsz] = v; nsz += 1
            for aa in range(nbz):
                for bb in range(aa + 1, nbz):
                    if bl[bb] > bl[aa]: t_ = bl[aa]; bl[aa] = bl[bb]; bl[bb] = t_
            for aa in range(nsz):
                for bb in range(aa + 1, nsz):
                    if sl2[bb] < sl2[aa]: t_ = sl2[aa]; sl2[aa] = sl2[bb]; sl2[bb] = t_
        for k in range(N):
            for q in range(2):
                m = 2 * k + q; upq = (q == 0)
                has = True
                if mode <= 1 or mode == 5: lev = a + dist[k] * u if upq else a - dist[k] * u
                elif mode == 2:      # FIBONACCI: retracoes da ultima oscilacao (alta ou baixa) e extensoes alem do extremo
                    Hs = X0[i]; Ls = X1[i]; Rg = Hs - Ls; upsw = (c[i] - Ls) >= 0.5 * Rg; kk = min(k, 5)
                    if upq: lev = Hs + EXT[kk] * Rg if upsw else Ls + FIB[kk] * Rg
                    else: lev = Hs - FIB[kk] * Rg if upsw else Ls - EXT[kk] * Rg
                elif mode == 4:
                    lev = 0.0
                    if upq:
                        if k < nsz: lev = sl2[k]
                        else: has = False
                    else:
                        if k < nbz: lev = bl[k]
                        else: has = False
                else:      # PIVOT do dia anterior: R1-R3 acima, S1-S3 abaixo
                    PH = X0[i]; PL = X1[i]; PC = X2[i]; PP = (PH + PL + PC) / 3.0; rg = PH - PL; kk = min(k, 2)
                    if upq: lev = (2 * PP - PL) if kk == 0 else ((PP + rg) if kk == 1 else (PH + 2 * (PP - PL)))
                    else: lev = (2 * PP - PH) if kk == 0 else ((PP - rg) if kk == 1 else (PL - 2 * (PH - PP)))
                buy = (mode == 0 and upq) or (mode != 0 and (not upq)); sd[m] = 1.0 if buy else -1.0; L[m] = lev; wl[m] = lots[k]; up[m] = upq; fl[m] = False
                ok = has and ((lev > c[i] + si) if upq else (lev < c[i] - si))
                if mode == 5 and rgside == 1 and ((rg == 1 and upq) or (rg == 2 and (not upq))): ok = False
                if side == 1 and not upq: ok = False
                if side == 2 and upq: ok = False
                act[m] = ok
                if ok: na += 1
        if na == 0:
            i += 1; continue
        Q = 0.0; C0 = 0.0; nsw = 0.0; units = 0.0; nfill = 0; mindd = 0.0; prev = c[i]; j = e; ended = False; pnl = 0.0; reason = 0
        expd = False
        while j < hi and j < e + mb:
            if fimp > 0 and hfim > 0 and nfill > 0 and HR[j] >= hfim and HR[e] < hfim and j - e < 1440:      # fecha tudo no fim do pregao
                break
            if (not expd) and ((pexp > 0 and j - e >= pexp) or (pexp == 0 and hfim > 0 and HR[j] >= hfim and HR[e] < hfim)):      # as pendentes nao acionadas EXPIRAM (as posicoes abertas continuam)
                expd = True
                for m in range(M): act[m] = act[m] and fl[m]
                if nfill == 0: ended = True; break
            spj = sp[j] * smul
            if c[j] >= o[j]: p1 = l[j]; p2 = h[j]
            else: p1 = h[j]; p2 = l[j]
            # caminho rapido: nenhuma ordem toca e a cesta nao chega no alvo/stop
            rlo = min(prev, l[j]); rhi = max(prev, h[j]); touch = False
            for m in range(M):
                if act[m] and not fl[m]:
                    thr = L[m] - (spj if sd[m] > 0 else 0.0)
                    if up[m]:
                        if rhi >= thr: touch = True; break
                    else:
                        if rlo <= thr: touch = True; break
            if not touch:
                if nfill == 0:
                    prev = c[j]
                    if j - e + 1 >= rebar: ended = True; break
                    j += 1; continue
                v1 = _f(Q, C0, nsw, K, rlo, spj); v2 = _f(Q, C0, nsw, K, rhi, spj); vmin = min(v1, v2); vmax = max(v1, v2)
                if vmin < mindd: mindd = vmin
                if not ((tp > 0 and vmax >= tp) or (slu > 0 and vmin <= -slu)):
                    prev = c[j]; j += 1; continue
            # caminho detalhado: prev -> o -> p1 -> p2 -> c
            for sg in range(4):
                if sg == 0: pa = prev; pb = o[j]
                elif sg == 1: pa = o[j]; pb = p1
                elif sg == 2: pa = p1; pb = p2
                else: pa = p2; pb = c[j]
                if pa == pb: continue
                cur = pa; dirn = 1.0 if pb > pa else -1.0
                while True:
                    best = -1; bthr = 0.0; bd = 1e300
                    for m in range(M):
                        if act[m] and not fl[m]:
                            thr = L[m] - (spj if sd[m] > 0 else 0.0)
                            if (up[m] and cur >= thr) or ((not up[m]) and cur <= thr): okm = True; dd = -1.0; thr = cur      # condicao ja verdadeira (spread mudou de uma vela p/ outra): enche agora
                            elif up[m] and dirn > 0: okm = thr > cur and thr <= pb; dd = thr - cur
                            elif (not up[m]) and dirn < 0: okm = thr < cur and thr >= pb; dd = cur - thr
                            else: okm = False; dd = 0.0
                            if okm and dd < bd: bd = dd; best = m; bthr = thr
                    end = bthr if best >= 0 else pb
                    if nfill > 0:
                        v0 = _f(Q, C0, nsw, K, cur, spj); v1 = _f(Q, C0, nsw, K, end, spj)
                        if v0 < mindd: mindd = v0
                        if v1 < mindd: mindd = v1
                        if tp > 0 and v1 >= tp and Q != 0.0:
                            x = (tp / K - C0 + nsw * spj) / Q; pnl = tp - K * slip * units - comm * units; ended = True; reason = 1
                        elif slu > 0 and (v1 <= -slu or v0 <= -slu) and Q != 0.0:
                            if v0 <= -slu: x = cur
                            else: x = (-slu / K - C0 + nsw * spj) / Q
                            pnl = -slu - K * slip * units - comm * units; ended = True; reason = 2
                        if ended: break
                    if best < 0: break
                    # preenche a ordem 'best'
                    if sd[best] > 0:
                        if mode == 0: E = L[best] + slip if sg != 0 else max(L[best], o[j] + spj)
                        else: E = L[best]
                        Q += wl[best]; C0 -= wl[best] * E
                    else:
                        if mode == 0: E = L[best] - slip if sg != 0 else min(L[best], o[j])
                        else: E = L[best]
                        Q -= wl[best]; C0 += wl[best] * E; nsw += wl[best]
                    units += wl[best]; fl[best] = True; nfill += 1; cur = end
                if ended: break
            if ended: break
            prev = c[j]
            if nfill == 0 and j - e + 1 >= rebar: ended = True; break
            j += 1
        if not ended:      # tempo maximo do ciclo (ou fim dos dados): fecha tudo a mercado
            jj = min(j, hi - 1)
            if nfill > 0:
                pnl = _f(Q, C0, nsw, K, c[jj], sp[jj] * smul) - K * slip * units - comm * units; reason = 3
                v = pnl
                if v < mindd: mindd = v
            j = jj
        if nfill > 0:
            res[ncyc, 0] = i; res[ncyc, 1] = j; res[ncyc, 2] = pnl; res[ncyc, 3] = mindd; res[ncyc, 4] = units; res[ncyc, 5] = nfill; res[ncyc, 6] = reason; ncyc += 1
        i = j + 1 + cool
    return ncyc

# ------------------------------------------------------------------ especificacao e estatisticas
def P_of(D, spec, stress=1.0):
    g = spec["lad"]; return np.array([g["mode"], g["N"], 0, g["d1"], g["ds"], g["gr"], g["lot0"], g["linc"], g["lmul"], g["lotmax"], g["tp"], g["sl"], g["mb"], g["rebar"], g["cool"], D.info["contrato"],
                                      (D.info["point"] * g.get("slip", round(CF.SLIPPAGE_USD / D.info["point"]) if D.simbolo == "XAUUSD" else 3)) * (2.0 if stress > 1 else 1.0), 1.5 if stress > 1 else 1.0, g.get("side", 0), g.get("comm", CF.COMMISSION_USD_PER_001_RT * 100.0), 0.0, g.get("pexp", 0), g.get("hfim", 0), 1.0 if g.get("fimp") else 0.0, D.info["point"]], np.float64)

def U_of(D, spec):
    return np.full(D.n, D.info["point"]) if spec["lad"]["un"] == 0 else D.atr60

def simular(D, spec, per, stress=1.0):
    lo, hi = D.bounds[per] if isinstance(per, str) else per; sig, anc = arrays(D, spec); res = np.zeros((min(400000, hi - lo + 2), 7))
    x0, x1, x2, _ = niveis(D, spec); rg = regime_adx(D, spec["lad"].get("rgf", 0)) if spec["lad"]["mode"] >= 4 else np.zeros(D.n, np.int8); n = rodar_ciclos(D.o, D.h, D.l, D.c, D.sp, U_of(D, spec), sig, anc, x0, x1, x2, rg, D.hr, lo, hi, P_of(D, spec, stress), res); return res[:n]

def stats(D, r, per):
    dias = D.dias[per] if isinstance(per, str) else max(1, int((per[1] - per[0]) / 1440 * 5 / 7))
    if len(r) == 0: return dict(n=0, liq=0.0, dia=0.0, pf=0.0, dd=0.0, win=0.0, pior=0.0, maior_ciclo=0, lotes=0.0)
    pnl = r[:, 2]; g = pnl[pnl > 0].sum(); p = -pnl[pnl < 0].sum(); cum = np.cumsum(pnl); before = cum - pnl; low = before + r[:, 3]; pk = np.maximum.accumulate(np.concatenate([[0.0], cum]))[:-1]
    dd = float(max(0.0, (pk - low).max())); return dict(n=int(len(r)), liq=round(float(pnl.sum()), 2), dia=round(float(pnl.sum()) / dias, 3), pf=round(float(g / p) if p > 0 else 9.99, 3), dd=round(dd, 2), win=round(float((pnl > 0).mean()), 3),
                                                        pior=round(float(pnl.min()), 2), maior_ciclo=int((r[:, 1] - r[:, 0]).max()), lotes=round(float(r[:, 4].max()), 2))

def descreve(spec):
    g = spec["lad"]; f = spec["filt"]; un = "pts" if g["un"] == 0 else "xATR"
    sinal = spec["fam"] + (" " + ",".join(f"{k}={v}" for k, v in spec["p"].items()) if spec["p"] else ""); fl = ",".join((f"regime={['', 'ALTA', 'BAIXA', 'LATERAL'][v]}" if k == "reg" else f"{k}={v}") for k, v in f.items() if v not in (0, False, 24) and not (k == "h0" and v == 0)) or "sem filtro"
    esc = {0: f"STOP (rompe) | {g['N']} degraus/lado de {g['d1']:g} +{g['ds']:g}{un}", 1: f"LIMIT (retrai) | {g['N']} degraus/lado de {g['d1']:g} +{g['ds']:g}{un}", 2: f"FIBONACCI (swing {g.get('fw', 240)} min, {g['N']} níveis/lado)", 3: f"PIVOT dia anterior ({g['N']} níveis/lado)", 4: f"FIBO DOIS LADOS (swing {g.get('fw', 1440)} min, linhas fixas até {g.get('hfim', 20)}h{', fecha tudo no fim' if g.get('fimp') else ''})", 5: f"LIMIT dois lados, sem Fibo ({g['N']} degraus de {g['d1']:g} +{g['ds']:g}{un}, linhas até {g.get('hfim', 20)}h)"}[g["mode"]] + (f" | pendentes expiram {g['pexp']} min" if g.get("pexp") else "")
    return ((f"[{spec['nome']}] " if spec.get("nome") else "") + f"{spec['sim']} {esc} | lote {g['lot0']:g} +{g['linc']:g}/degrau x{g['lmul']:g} | alvo US${g['tp']:g}"
            f" stop US${g['sl']:g} | max {g['mb']} min | sinal: {sinal} | âncora {['fechamento', 'meio da vela', 'EMA60'][spec['anc']]} | {fl}")

# ------------------------------------------------------------------ geracao / mutacao
def fixN(g):
    if g["mode"] == 2: g["N"] = min(g["N"], 6)
    if g["mode"] == 3: g["N"] = min(g["N"], 3)
    if g["mode"] == 4: g["N"] = min(g["N"], 5)      # Fibonacci so tem 10 niveis (5 por lado)
    if g["mode"] == 5: g["N"] = min(g["N"], 10)
    return g

def compat(s):
    """robos dos modos 4/5 rodam no EA do pacote do usuario (GridAgendado_v2.mq5 v2.13): so sinal 'sempre', janela de horas simples, dois lados, sem filtros extras"""
    g = s["lad"]
    if g["mode"] in (2, 3): s["anc"] = 0      # estes modos nao usam a ancora
    if g["mode"] >= 4:
        s["fam"] = "sempre"; s["p"] = {}; s["anc"] = 0; f = s["filt"]; f.update(vol=0, sexta=0, spread=0, reg=0); g["un"] = 0; g["gr"] = 1.0; g["lmul"] = 1.0; g["rebar"] = 99999; g["N"] = min(g["N"], 10 if g["mode"] == 5 else 5)
        g["hfim"] = g.get("hfim", 20) or 20; g.setdefault("fimp", 0); g.setdefault("pexp", 0)
        if f.get("h0", 0) >= f.get("h1", 24) or (f.get("h0", 0), f.get("h1", 24)) == (0, 24): f["h0"], f["h1"] = 8, g["hfim"]
        f["h1"] = min(f["h1"], g["hfim"])
        if f["h0"] >= f["h1"]: f["h0"] = max(0, f["h1"] - 3)
    return s

def rand_lad(rng, sim):
    S = SIMB[sim]; mode = rng.choice([0, 0, 1, 1, 2, 2, 2, 3, 4, 4, 5]); N = rng.choice([3, 4, 5, 6, 8, 10]); un = rng.choice([0, 0, 1])
    if un == 0: d1 = rng.choice(S["d1p"]); ds = rng.choice(S["pts"])
    else: d1 = rng.choice([0.3, 0.5, 0.75, 1.0, 1.5]); ds = rng.choice([0.3, 0.5, 0.75, 1.0])
    g = dict(mode=mode, N=N, d1=d1, ds=ds, gr=rng.choice([1.0, 1.0, 1.1, 1.25]), lot0=rng.choice([0.01, 0.01, 0.02]), linc=rng.choice([0.0, 0.0, 0.5, 1.0, 1.0]), lmul=rng.choice([1.0, 1.0, 1.0, 1.2]), lotmax=rng.choice([0.1, 0.2, 0.5]),
             tp=rng.choice([1, 2, 3, 3, 5, 8, 12]), sl=rng.choice([0, 20, 40, 80, 150, 300]), mb=rng.choice([60, 120, 240, 480, 720, 1440]), rebar=rng.choice([30, 60, 120, 240, 99999]), cool=rng.choice([0, 1, 5, 15, 30, 60]), un=un, side=rng.choice([0, 0, 0, 1, 2]), fw=rng.choice([120, 240, 480, 1440]), rgf=rng.choice([0, 0, 0, 1, 2, 3]), pexp=rng.choice([0, 0, 0, 30, 60, 120]), hfim=rng.choice([18, 20, 22]), fimp=rng.choice([0, 0, 1]))
    if rng.random() < 0.6: g["tp"] = rng.choice([2, 3, 4, 5, 6, 8]); g["sl"] = round(g["tp"] * rng.choice([1.2, 1.5, 2, 2.5, 3]), 1)      # exige 55-70% de acerto para empatar
    if g["mode"] == 4: g["fw"] = rng.choice([720, 1440, 1440, 2880])
    return fixN(g)

def rand_spec(rng, sim):
    fam = rng.choice(list(FAMS)); p = {k: rng.choice(v) for k, v in FAMS[fam].items()}
    if fam == "rsi" and p["lo"] >= p["hi"]: p["lo"], p["hi"] = 25, 75
    f = dict(h0=0, h1=24, vol=0, sexta=0, spread=0, reg=0)
    if rng.random() < 0.45: f["reg"] = rng.choice([1, 2, 3])      # so opera com o mercado em alta / baixa / lateral
    if rng.random() < 0.5: a = rng.choice([0, 1, 6, 7, 8, 12, 13, 14]); f["h0"] = a; f["h1"] = (a + rng.choice([3, 4, 6, 8, 10])) % 24 or 24
    if rng.random() < 0.3: f["vol"] = rng.choice([1, 2])
    if rng.random() < 0.4: f["sexta"] = 1
    if rng.random() < 0.3: f["spread"] = 1
    if rng.random() < 0.3: f["spmax"] = SIMB[sim]["pts"][0] // 2 if sim == "EURUSD" else 60
    return compat(dict(sim=sim, fam=fam, p=p, filt=f, anc=rng.choice([0, 0, 1, 2]), lad=rand_lad(rng, sim)))

CH = dict(N=[3, 4, 5, 6, 8, 10], tp=[1, 2, 3, 5, 8, 12], sl=[0, 20, 40, 80, 150, 300], mb=[60, 120, 240, 480, 720, 1440], rebar=[30, 60, 120, 240, 99999], cool=[0, 1, 5, 15, 30, 60], lot0=[0.01, 0.02, 0.03], linc=[0.0, 0.5, 1.0, 1.5],
          lmul=[1.0, 1.1, 1.2], gr=[1.0, 1.1, 1.25], lotmax=[0.1, 0.2, 0.5], mode=[0, 1, 2, 3, 4, 5], side=[0, 0, 1, 2], fw=[120, 240, 480, 720, 1440, 2880], pexp=[0, 0, 30, 60, 120], hfim=[18, 20, 22], fimp=[0, 0, 1])
def mutate(spec, rng):
    s = json.loads(json.dumps(spec)); g = s["lad"]; sim = s["sim"]; S = SIMB[sim]
    for _ in range(rng.choice([1, 1, 2, 3])):
        w = rng.choice(["lad", "lad", "lad", "d", "fam", "filt", "anc"])
        if w == "lad": k = rng.choice(list(CH)); g[k] = rng.choice(CH[k]); fixN(g)
        elif w == "d":
            if g["un"] == 0: g["d1"] = rng.choice(S["d1p"]); g["ds"] = rng.choice(S["pts"])
            else: g["d1"] = rng.choice([0.3, 0.5, 0.75, 1.0, 1.5]); g["ds"] = rng.choice([0.3, 0.5, 0.75, 1.0])
        elif w == "fam":
            if rng.random() < 0.5 and FAMS[s["fam"]]: k = rng.choice(list(FAMS[s["fam"]])); s["p"][k] = rng.choice(FAMS[s["fam"]][k])
            else: n = rand_spec(rng, sim); s["fam"] = n["fam"]; s["p"] = n["p"]
        elif w == "filt": n = rand_spec(rng, sim); s["filt"] = n["filt"]
        else: s["anc"] = rng.choice([0, 1, 2])
    if s["fam"] == "rsi" and s["p"]["lo"] >= s["p"]["hi"]: s["p"]["lo"], s["p"]["hi"] = 25, 75
    s["filt"].setdefault("reg", 0); g.setdefault("fw", 240); fixN(g); return compat(s)

def modelo_usuario(sim, d1=None, ds=None, N=6, lot0=0.01, tp=3.0, mode=0, sl=0, mb=720):
    S = SIMB[sim]; d1 = d1 or S["d1p"][0]; ds = ds or d1
    return dict(sim=sim, fam="sempre", p={}, filt=dict(h0=0, h1=24, vol=0, sexta=1, spread=0, reg=0), anc=0, lad=dict(mode=mode, N=N, d1=d1, ds=ds, gr=1.0, lot0=lot0, linc=1.0, lmul=1.0, lotmax=0.5, tp=tp, sl=sl, mb=mb, rebar=99999, cool=1, un=0, side=0, fw=240))

def pacote_usuario(sim):
    """os presets do pacote GridAgendado v2.13 do usuario (dois lados, linhas fixas ate 20h), reproduzidos no simulador"""
    spm = 60 if sim == "XAUUSD" else 30; out = []
    def mk(nome, mode=4, h1=11, fw=1440, side=0, fimp=0):
        sp = modelo_usuario(sim, d1=100, ds=100, N=5, lot0=0.01, tp=3.0, mode=1, sl=15, mb=100000); g = sp["lad"]; g.update(mode=mode, pexp=0, hfim=20, fimp=fimp, fw=fw, linc=1.0, cool=1, rebar=99999, side=side)
        sp["filt"] = dict(h0=8, h1=h1, vol=0, sexta=0, spread=0, reg=0, spmax=spm); sp["nome"] = nome; return sp
    if sim == "XAUUSD":
        out += [mk("01 dois lados Fibo + janela 3h"), mk("03 só Buy Limit (baixo)", side=2), mk("04 só Sell Limit (cima)", side=1), mk("05 dois lados, pregão todo", h1=20), mk("06 CONTROLE sem Fibo", mode=5), mk("08 fecha tudo às 20h", fimp=1)]
    else: out += [mk("02 dois lados Fibo + janela 3h"), mk("07 swing 48h", fw=2880), mk("06 CONTROLE sem Fibo", mode=5)]
    return out

def sementes(sim):
    """ideias iniciais testadas logo de cara: fibonacci / pivot / regimes / abertura de pregao (a fabrica depois evolui em volta delas)"""
    out = []; S = SIMB[sim]
    for mode, N in ((2, 4), (2, 6), (3, 3)):
        for reg in (0, 1, 2, 3):
            for fam, p in (("sempre", {}), ("horario", {"h": 8}), ("horario", {"h": 14}), ("vela_grande", {"k": 3.0})):
                for tp in (3, 6):
                    sp = modelo_usuario(sim, mode=1, tp=tp, N=N); sp["lad"].update(mode=mode, fw=240 if mode == 2 else 240, sl=60, mb=480, cool=5, un=0); sp["fam"] = fam; sp["p"] = dict(p); sp["filt"]["reg"] = reg; sp["lad"]["linc"] = 0.5; out.append(sp)
    return out

# ------------------------------------------------------------------ funil
def escala(D, spec, st_dev, bank, dd_pct):
    """quantas vezes o lote pode crescer mantendo o pior recuo (US$) dentro de dd_pct% da banca e a margem < 50% da banca"""
    dd = max(st_dev["dd"], 1e-9); m = int((bank * dd_pct / 100.0) / dd); lots = max(st_dev["lotes"], 0.01)
    marg = lots * D.info["contrato"] * float(np.median(D.c)) / 100.0      # alavancagem 1:100 (estimativa)
    while m > 1 and marg * m > bank * 0.5: m -= 1
    return m

def perfil(D, r, m=1):
    """regras do usuario: % de ciclos ganhos, % de meses e de dias positivos (lote escalado m)"""
    if len(r) == 0: return dict(win=0.0, meses_pos=0.0, dias_pos=0.0, meses=0)
    fim = np.minimum(r[:, 1].astype(np.int64), D.n - 1); mes = pd.DatetimeIndex(D.t[fim]).to_period("M").astype(str).values; dia = D.dia[fim]; pnl = r[:, 2] * m
    sm = pd.Series(pnl).groupby(mes).sum(); sd = pd.Series(pnl).groupby(dia).sum()
    return dict(win=round(float((pnl > 0).mean()), 3), meses_pos=round(float((sm > 0).mean()), 3), dias_pos=round(float((sd > 0).mean()), 3), meses=int(len(sm)))

def avaliar(D, spec, cfg):
    """retorna (etapa_alcancada, nota, detalhes). etapas: 0 morreu no treino, 1 treino, 2 estresse, 3 validacao, 4 teste, 5 holdout, 6 META"""
    bank = cfg["bank"]; det = {}; t0 = time.time()
    r = simular(D, spec, "TREINO"); st = stats(D, r, "TREINO"); det["TREINO"] = st
    if st["n"] < 25 or st["liq"] <= 0 or st["pf"] < 1.1 or st["dd"] > bank * cfg["dd_pct"] / 100 * 3: return 0, st["dia"] - st["dd"] / 100000, det
    rs = simular(D, spec, "TREINO", stress=2.0); ss = stats(D, rs, "TREINO"); det["ESTRESSE"] = ss
    if ss["liq"] <= 0 or ss["pf"] < 1.03: return 1, st["dia"], det
    for k, mn in (("VALID", 1.05), ("TESTE", 1.0), ("HOLDOUT", 1.0)):
        x = stats(D, simular(D, spec, k), k); det[k] = x
        if x["n"] < 8 or x["liq"] <= 0 or x["pf"] < mn or x["dd"] > bank * cfg["dd_pct"] * 2 / 100: return {"VALID": 2, "TESTE": 3, "HOLDOUT": 4}[k], st["dia"] + x["dia"], det
    allr = stats(D, simular(D, spec, (0, D.n)), (0, D.n)); m = escala(D, spec, allr, bank, cfg["dd_pct"])
    pf = perfil(D, simular(D, spec, (0, D.n)), m); k01 = 0.01 / max(spec["lad"]["lot0"], 0.01); det["ciclos_dia"] = round(allr["n"] / max(1, D.dias["TREINO"] + D.dias["VALID"] + D.dias["TESTE"] + D.dias["HOLDOUT"]), 2); det["dia_lote001"] = round(allr["dia"] * k01, 2); det["TUDO"] = allr; det["escala"] = m; det["perfil"] = pf
    if m < 1: return 4, st["dia"] - allr["dd"] / 1000.0, det      # o pior recuo (flutuante) passa do limite da banca: nao serve nem com o lote minimo
    det["dia_escalado"] = round(allr["dia"] * m, 2); det["dd_escalado"] = round(allr["dd"] * m, 1); det["dia_holdout_esc"] = round(det["HOLDOUT"]["dia"] * m, 2)
    ok = det["dia_escalado"] >= cfg["meta"] and det["dia_holdout_esc"] > 0 and pf["win"] >= cfg.get("win_min", 0.70) and pf["meses_pos"] >= cfg.get("mes_min", 0.70) and det["dia_lote001"] >= cfg.get("min_dia01", 5.0)
    return (6 if ok else 5), det["dia_escalado"] * (0.5 + pf["meses_pos"]), det

# ------------------------------------------------------------------ fabrica
class FabricaAgenda:
    def __init__(self, simbolo, csv, cfg=None, threads=2, log=print, base=None):
        self.D = carregar(simbolo, csv); self.sim = simbolo; self.cfg = dict(bank=1000.0, meta=30.0, dd_pct=25.0); self.cfg.update(cfg or {}); self.threads = threads; self.log = log
        self.rodando = False; self.parar = False; self.testados = 0; self.t0 = time.time(); self.funil = [0] * 7; self.hall = []; self.elite = []; self.id = 0; self.lock = threading.Lock(); self.vistos = set(); self.usuario = None; self.base = base
        self.erro = ""; self.fila = []; self.pacote = []

    def aceitar(self, spec, et, nota, det, origem):
        with self.lock:
            self.id += 1; self.funil[et] += 1; r = dict(id=self.id, etapa=et, nota=round(float(nota), 3), origem=origem, desc=descreve(spec), spec=spec, det=det)
            dup = any(x["desc"] == r["desc"] for x in self.elite + self.hall)
            if dup and et < 6: return r
            if et >= 3 or (et >= 2 and len(self.elite) < 8): self.elite.append(r); self.elite.sort(key=lambda x: (-x["etapa"], -x["nota"])); self.elite = self.elite[:40]
            if et >= 5: self.hall.append(r); self.hall.sort(key=lambda x: (-x["etapa"], -x["nota"])); self.hall = self.hall[:60]
            return r

    def worker(self, k):
        rng = random.Random(time.time() * 1000 + k * 7919)
        while not self.parar:
            try:
                u = rng.random()
                if self.fila: spec = self.fila.pop(); orig = "ideia pronta (fibonacci/pivot/regime)"
                elif self.elite and u < 0.5: base = rng.choice(self.elite[:12])["spec"]; spec = mutate(base, rng); orig = "evolução"
                elif self.base and u < 0.6: spec = mutate(self.base, rng); orig = "variação do seu modelo"
                else: spec = rand_spec(rng, self.sim); orig = "aleatório"
                key = json.dumps(spec, sort_keys=True)
                if key in self.vistos: continue
                self.vistos.add(key)
                et, nota, det = avaliar(self.D, spec, self.cfg); self.testados += 1; self.aceitar(spec, et, nota, det, orig)
            except Exception as e:
                self.erro = repr(e); time.sleep(0.5)

    def start(self, minutos=0):
        if self.rodando: return
        self.rodando = True; self.parar = False; self.t0 = time.time()
        def go():
            try:
                if self.usuario is None:
                    self.usuario = None
                self.fila = sementes(self.sim); random.Random(1).shuffle(self.fila); self.carregar_antigos()
                ts = [threading.Thread(target=self.worker, args=(k,), daemon=True) for k in range(self.threads)]; [t.start() for t in ts]
                while not self.parar and (minutos <= 0 or time.time() - self.t0 < minutos * 60):
                    time.sleep(1)
                    if int(time.time()) % 60 == 0: self.salvar()
                self.parar = True; [t.join(timeout=60) for t in ts]
            finally: self.rodando = False
        threading.Thread(target=go, daemon=True).start()

    def pasta(self):
        d = os.path.join(HERE, "aprovados", "agendadas"); os.makedirs(d, exist_ok=True); return os.path.join(d, f"{self.sim}_hall.json")

    def salvar(self):
        try:
            with self.lock: top = [dict(r, det=r["det"]) for r in (self.hall[:30] + self.elite[:15])]
            json.dump(top, open(self.pasta(), "w"), default=lambda o: o.item() if hasattr(o, "item") else str(o))
        except Exception as e: self.erro = "salvar: " + repr(e)

    def carregar_antigos(self):
        try:
            for r in json.load(open(self.pasta())):
                if r.get("spec", {}).get("sim") == self.sim: self.fila.append(r["spec"])      # re-testa os melhores de antes com os dados atuais
        except Exception: pass

    def avaliar_pacote(self):
        self.pacote = []
        for sp in pacote_usuario(self.sim):
            et, nota, det = avaliar(self.D, sp, self.cfg); self.pacote.append(dict(id=-(len(self.pacote) + 1), etapa=et, nota=round(float(nota), 3), origem="seu pacote", desc=descreve(sp), spec=sp, det=det))
            self.aceitar(sp, et, nota, det, "seu pacote (preset)")

    def avaliar_usuario(self, spec):
        et, nota, det = avaliar(self.D, spec, self.cfg); self.base = spec; self.usuario = dict(etapa=et, nota=round(float(nota), 3), desc=descreve(spec), spec=spec, det=det); return self.usuario

    def snapshot(self):
        seg = max(1, time.time() - self.t0); slim = lambda r: dict(id=r["id"], etapa=r["etapa"], nota=r["nota"], origem=r["origem"], desc=r["desc"], det=r["det"])
        return dict(rodando=self.rodando, simbolo=self.sim, testados=self.testados, por_min=round(self.testados / seg * 60, 1), funil=self.funil, dados=f"{self.D.ini} → {self.D.fim} ({self.D.n} velas M1)", cfg=self.cfg,
                    hall=[slim(r) for r in self.hall[:30]], elite=[slim(r) for r in self.elite[:15]], usuario=(dict(self.usuario, spec=None) if self.usuario else None), pacote=[slim(r) for r in self.pacote], erro=self.erro)

    def achar(self, rid):
        for r in self.hall + self.elite + self.pacote:
            if r["id"] == rid: return r
        if self.usuario and rid == 0: return dict(id=0, spec=self.usuario["spec"], desc=self.usuario["desc"], det=self.usuario["det"], etapa=self.usuario["etapa"])
        return None

# ------------------------------------------------------------------ exportar MT5
def set_pacote(spec, esc, rid):
    g = spec["lad"]; f = spec["filt"]; n = g["N"]; lots = [max(0.01, round(g["lot0"] * (1 + k * g["linc"]) * g["lmul"] ** k, 2)) for k in range(n)]; lots = [round(w * max(1, esc), 2) for w in lots]
    dist = [g["d1"] + k * g["ds"] for k in range(n)]; h0, h1, hf = f.get("h0", 8), f.get("h1", 20), g.get("hfim", 20); lados = {0: 0, 2: 1, 1: 2}[g.get("side", 0)]      # EA: 1 = so Buy Limit (embaixo), 2 = so Sell Limit (em cima)
    L = ["; gerado pela Fábrica (posições agendadas) para o robô GridAgendado_v2.mq5 (v2.13) do seu pacote - gráfico M5", f"InpDistancias={','.join(str(int(x)) for x in dist)}", f"InpLotes={','.join(f'{w:.2f}' for w in lots)}", f"InpAlvoLucroUSD={g['tp'] * max(1, esc):.2f}",
         f"InpPerdaMaxUSD={(g['sl'] if g['sl'] > 0 else 9999) * max(1, esc):.2f}", f"InpExpiracaoMin={int(g.get('pexp', 0))}", f"InpCooldownSeg={max(1, int(g['cool'])) * 60}", f"InpMaxSpreadPontos={int(f.get('spmax', 0))}", f"InpHoraInicio={h0}", f"InpHoraFim={hf}",
         f"InpMagic={8700000 + int(abs(rid)) % 99999}", "InpComentario=GridAgendadoV2", "InpDesvioPontos=30", f"InpFecharNoFimPregao={'true' if g.get('fimp') else 'false'}", "InpUsarRegime=true", "InpForcarRegime=0", "InpADXPeriodo=14", "InpADXTendencia=25.0", "InpADXLateral=20.0", "InpEMAPeriodo=50",
         f"InpUsarFibo={'true' if g['mode'] == 4 else 'false'}", "InpFiboNiveis=0.236,0.382,0.500,0.618,0.786", f"InpFiboBarras={int(g.get('fw', 1440)) // 5}", f"InpSoNaJanelaPregao={'true' if h1 < hf else 'false'}", f"InpJanelaPregaoHoras={max(1, h1 - h0)}", f"InpLados={lados}"]
    return "\n".join(L) + "\n"

def zip_ea(D, r, cfg):
    import export_agenda as EX
    spec = r["spec"]; esc = int(r["det"].get("escala", 1)) if r.get("etapa", 0) >= 5 else 1; nome = f"Agenda_{spec['sim']}_{r['id']}"
    st = r["det"]; pac = spec["lad"]["mode"] >= 4; mq = None if pac else EX.gen(spec, r["id"], r["desc"], esc)
    rel = [f"ROBO DE POSICOES AGENDADAS #{r['id']} - {spec['sim']}", "", r["desc"], "", f"Etapa alcançada no funil: {r['etapa']} de 6 (5 = passou holdout, 6 = bateu a meta)", f"Dados usados: {D.ini} a {D.fim} (M1). Simulação com spread real, spread x1,5 e derrapagem no estresse.", ""]
    for k in ("TREINO", "ESTRESSE", "VALID", "TESTE", "HOLDOUT", "TUDO"):
        if k in st: x = st[k]; rel.append(f"{k:9s}: {x['n']} ciclos | líquido US${x['liq']} | US${x['dia']}/dia | PF {x['pf']} | pior recuo US${x['dd']} | acerto {x['win']*100:.0f}% | maior lote aberto {x['lotes']} | ciclo mais longo {x['maior_ciclo']} min")
    if "escala" in st: rel += ["", f"Escala sugerida: lote x{st['escala']} (lotes do EA já saem multiplicados) -> US${st['dia_escalado']}/dia, pior recuo US${st['dd_escalado']} (banca de referência US${cfg['bank']:.0f}, recuo máx {cfg['dd_pct']:.0f}%)"]
    rel += ["", "ATENÇÃO: grade de pendentes pode ter cauda de perda grande (movimento forte sem retorno). Use SÓ EM DEMO, com o stop da cesta ligado. Simulação ≠ garantia."]
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        if pac:
            z.writestr(nome + ".set", set_pacote(spec, esc, r["id"])); z.write(os.path.join(HERE, "ea_usuario", "GridAgendado_v2.mq5"), "GridAgendado_v2.mq5")
            rel += ["", "COMO USAR: este robô usa o EA GridAgendado_v2.mq5 do SEU pacote (copiado aqui, sem alterações). Compile-o no MetaEditor, abra o gráfico M5 e carregue o arquivo .set deste zip em Entradas > Carregar."]
        else: z.writestr(nome + ".mq5", mq)
        z.writestr("LEIA-ME.txt", "\n".join(rel))
    return nome, bio.getvalue()


def codigo_ea(D, r, cfg):
    """texto para copiar e colar no MetaEditor: lista de (titulo, nome_arquivo, texto)"""
    import export_agenda as EX
    spec = r["spec"]; esc = int(r["det"].get("escala", 1)) if r.get("etapa", 0) >= 5 else 1
    if spec["lad"]["mode"] >= 4:
        mq = open(os.path.join(HERE, "ea_usuario", "GridAgendado_v2.mq5"), encoding="utf-8", errors="replace").read()
        return [("1) Arquivo .set (Entradas > Carregar, ou copie os valores)", f"Agenda_{spec['sim']}_{r['id']}.set", set_pacote(spec, esc, r["id"])), ("2) Robô do seu pacote (GridAgendado_v2.mq5 v2.13, sem alterações)", "GridAgendado_v2.mq5", mq)]
    return [("Código do robô (.mq5)", f"Agenda_{spec['sim']}_{r['id']}.mq5", EX.gen(spec, r["id"], r["desc"], esc))]
