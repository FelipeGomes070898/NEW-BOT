"""Validacao em TICKS REAIS (bid/ask da HFM, 16/11-10/12/2026, barras de 1 segundo) das cestas de grid e dos robos simples.
Mesmas regras do grid_trade da fabrica, mas o caminho do preco dentro da vela e o real: a compra entra no ASK, a venda sai no BID,
niveis/TP/SL/trailing sao disparados segundo a segundo. Pnl em US$ por lote 0,01 (igual ao resto da fabrica)."""
import os, numpy as np, pandas as pd
import config as fabconfig      # fonte unica de constantes: factory/config.py
HERE = os.path.dirname(os.path.abspath(__file__))
_Z = None

def _z():
    global _Z
    if _Z is None:
        z = np.load(os.path.join(HERE, "..", "ticks_1s.npz")); _Z = {k: z[k] for k in z.files}
    return _Z

def window(d):
    """(lo, hi) indices de barras M5 que ficam dentro do periodo de ticks"""
    z = _z(); a = pd.Timestamp(int(z["s"][0]), unit="s") + pd.Timedelta(hours=1); b = pd.Timestamp(int(z["s"][-1]), unit="s") - pd.Timedelta(hours=6)
    return int(d.idx.searchsorted(a)), int(d.idx.searchsorted(b))

def _views(side):
    z = _z()
    if side == 1: return z["ao"], z["al"], z["bh"], z["bl"], z["bc"], z["ah"]      # preco de compra (open/low), saida (high/low/close), ask high
    return -z["bo"], -z["bh"], -z["al"], -z["ah"], -z["ac"], -z["bl"]

def grid_tick(i, side, g, d, units, M_BARS=288):
    """cesta iniciada no open da barra i+1; devolve (pnl, risco, segundo_saida, dd_flutuante, unidades) ou None"""
    z = _z(); S = z["s"]; A = d.A[i]
    if i + 2 >= d.n: return None
    t0 = int(d.idx[i + 1].value // 10 ** 9); e = int(np.searchsorted(S, t0, side="left"))
    if e >= len(S) - 10: return None
    t1 = t0 + int(g.get("mb", M_BARS)) * 300; j = int(np.searchsorted(S, t1, side="left")); j = min(max(j, e + 5), len(S))
    bo, lowbuy_full, hs_full, ls_full, cl_full, up_full = _views(side)
    e0 = bo[e]; lowbuy = lowbuy_full[e:j]; hs = hs_full[e:j]; ls = ls_full[e:j]; cl = cl_full[j - 1]; M = j - e
    Lv = int(g["levels"]); u = units; sm = g.get("smult", 1.0)
    offs = A * g["step"] * np.concatenate([[0.0], np.cumsum([sm ** q for q in range(Lv - 1)])])
    if g.get("mode") == "v2":
        lp = e0 - offs; tpd = g["gtp"] * A; sld = g["slm"] * tpd; risk = float(sum(u[k] * sld for k in range(Lv))); big = 10 ** 9; tf = [0]
        for k in range(1, Lv):
            m = lowbuy <= lp[k]; tf.append(int(np.argmax(m)) if m.any() else M)
        fl = np.zeros(M); pnl = 0.0; units = 0; last = 0
        for k in range(Lv):
            if tf[k] >= M or (k > 0 and tf[k] >= last): break
            s0 = tf[k]; tpp = lp[k] + tpd; slp = lp[k] - sld; a0 = s0 if k == 0 else s0 + 1
            h1 = ls[s0:] <= slp; isl = int(np.argmax(h1)) if h1.any() else big
            h2 = hs[a0:] >= tpp; itp = (a0 - s0 + int(np.argmax(h2))) if h2.any() else big
            if isl == big and itp == big: x = M - 1 - s0; px = float(cl)
            elif isl <= itp: x = isl; px = slp
            else: x = itp; px = tpp
            pnl += u[k] * (px - lp[k]); units += u[k]; fl[s0:s0 + x + 1] += u[k] * (ls[s0:s0 + x + 1] - lp[k]); last = max(last, s0 + x)
        return float(pnl), risk, int(S[min(e + last, len(S) - 1)]), float(min(fl.min(), 0.0)), units
    if g.get("mode") == "pir":
        upask = (z["ah"] if side == 1 else -z["bl"])[e:j]
        lp = e0 + offs; slp0 = e0 - g["gsl"] * A; trail = g["gsl"] * A; risk = float(sum(u[k] * (lp[k] - slp0) for k in range(Lv)))
        rmp = np.concatenate([[-np.inf], np.maximum.accumulate(hs)[:-1]]); stop = np.maximum(slp0, rmp - trail); hit = ls <= stop
        if hit.any(): ex = int(np.argmax(hit)); exit_px = float(stop[ex])
        else: ex = M - 1; exit_px = float(cl)
        tf = [0]
        for k in range(1, Lv):
            m = upask >= lp[k]; tf.append(int(np.argmax(m)) if m.any() else M)
        filled = [k for k in range(Lv) if k == 0 or (tf[k] < ex if hit.any() else tf[k] <= ex)]
        pnl = sum(u[k] * (exit_px - lp[k]) for k in filled); fl = np.zeros(ex + 1)
        for k in filled: fl[tf[k]:] += u[k] * (ls[tf[k]:ex + 1] - lp[k])
        return float(pnl), risk, int(S[e + ex]), float(fl.min()), sum(u[k] for k in filled)
    lp = e0 - offs; slp = lp[-1] - g["gsl"] * A; risk = float(sum(u[k] * (lp[k] - slp) for k in range(Lv))); sh = g.get("shrink", 1.0); be = g.get("be")
    tpk = [(0.1 if (be and k >= 1) else max(0.15, g["gtp"] * sh ** k)) * A for k in range(Lv)]
    tf = [0]
    for k in range(1, Lv):
        m = lowbuy <= lp[k]; tf.append(int(np.argmax(m)) if m.any() else M)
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
        if td > 0:
            rm = np.maximum.accumulate(np.maximum(hs[tpbar:], tpp)); stop = np.concatenate([[tpp], rm[:-1]]) - td; hit2 = ls[tpbar + 1:] <= stop[1:]
            if hit2.any(): kk = int(np.argmax(hit2)) + 1; ex = tpbar + kk; exit_px = float(stop[kk])
            else: ex = M - 1; exit_px = float(cl)
        pnl = sum(u[k] * (exit_px - lp[k]) for k in filled)
    elif tsl < M: ex = tsl; filled = [k for k in range(Lv) if tf[k] <= tsl]; pnl = sum(u[k] * (slp - lp[k]) for k in filled)
    else: ex = M - 1; filled = [k for k in range(Lv) if tf[k] < M]; pnl = sum(u[k] * (cl - lp[k]) for k in filled)
    fl = np.zeros(ex + 1)
    for k in filled: fl[tf[k]:] += u[k] * (ls[tf[k]:ex + 1] - lp[k])
    return float(pnl), risk, int(S[min(e + ex, len(S) - 1)]), float(fl.min()), sum(u[k] for k in filled)

def simple_tick(i, side, tp, sl, d, hold=None):
    if hold is None: hold = fabconfig.N_AHEAD      # saida por tempo padrao do motor (config.py)
    z = _z(); S = z["s"]; A = d.A[i]
    if i + 2 >= d.n: return None
    t0 = int(d.idx[i + 1].value // 10 ** 9); e = int(np.searchsorted(S, t0, side="left"))
    if e >= len(S) - 10: return None
    j = min(max(int(np.searchsorted(S, t0 + hold * 300, side="left")), e + 5), len(S))
    bo, _, hs, ls, cl, _ = _views(side); px = bo[e]
    ht = hs[e:j] >= px + tp * A; hl = ls[e:j] <= px - sl * A
    it = int(ht.argmax()) if ht.any() else 10 ** 9; il = int(hl.argmax()) if hl.any() else 10 ** 9
    if it == 10 ** 9 and il == 10 ** 9: return float(cl[j - 1] - px), sl * A, int(S[j - 1]), 0.0, 1
    if il <= it: return -sl * A, sl * A, int(S[e + il]), 0.0, 1
    return tp * A, sl * A, int(S[e + it]), 0.0, 1

def tick_validate(spec, d, spec_masks, units_fn):
    """roda o robo nos ticks reais. devolve dict com cestas, pnl (US$, lote 0,01), pior flutuante, e o pnl que a simulacao em velas deu no MESMO periodo"""
    lo, hi = window(d); li, si = spec_masks(spec)
    sig = sorted([(int(i), 1) for i in li if lo <= i < hi] + [(int(i), -1) for i in si if lo <= i < hi]); out = []; nxt = 0
    u = units_fn(spec["grid"]) if "grid" in spec else None
    for i, side in sig:
        if int(d.idx[i + 1].value // 10 ** 9) < nxt: continue
        r = grid_tick(i, side, spec["grid"], d, u) if "grid" in spec else simple_tick(i, side, spec["tp"], spec["sl"], d)
        if r is None: continue
        out.append(r); nxt = r[2] + 1
    pn = np.array([x[0] for x in out]) if out else np.zeros(0)
    return dict(n=len(out), pnl=round(float(pn.sum()), 2), win=round(float((pn > 0).mean() * 100), 1) if len(pn) else 0.0, worst=round(min([x[3] for x in out], default=0.0), 2),
                maxloss=round(float(pn.min()), 2) if len(pn) else 0.0, lo=lo, hi=hi)
