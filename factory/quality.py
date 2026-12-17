"""Barreira de QUALIDADE (laboratorio quantitativo): metricas profissionais no periodo todo, estabilidade por periodo (walk-forward em 5 janelas),
estabilidade mensal, Sharpe diario e comportamento por regime de mercado (tendencia/lateral, volatilidade alta/baixa)."""
import numpy as np

def series(spec, d, E, stress=0.0):
    if "grid" in spec:
        tr = E.grid_run(spec, 0, d.dev, stress=stress); idx = np.array([x[0] for x in tr], dtype=int); pnl = np.array([x[1] for x in tr], dtype=float)
    else:
        seq = E.sequential(E.trades(spec, 0, d.dev, stress)); idx = seq[:, 0].astype(int) if len(seq) else np.zeros(0, dtype=int); pnl = (seq[:, 1] * spec["sl"] * d.A[idx]).astype(float) if len(seq) else np.zeros(0)
    return idx, pnl

def metrics(spec, d, E, CFG):
    idx, pnl = series(spec, d, E, CFG["exec_stress"]); n = len(pnl)
    if n == 0: return dict(ok=False, n=0, txt="sem operações")
    w, l = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum(); pf = float(w / l) if l > 0 else 9.0
    ts = d.idx[idx]; ym = ts.year * 100 + ts.month; ums = np.unique(ym); mp = np.array([pnl[ym == m].sum() for m in ums]); mpos = float((mp > 0).mean()); worst_m = float(mp.min())
    days = d.idx.normalize(); ud = np.unique(days.values); di = np.searchsorted(ud, ts.normalize().values); dp = np.bincount(di, weights=pnl, minlength=len(ud))
    dd_ = np.unique(d.idx[:d.dev].normalize().values); dm = dd_.astype("datetime64[M]"); dpa = np.bincount(np.searchsorted(dd_, ts.normalize().values), weights=pnl, minlength=len(dd_))      # lucro por dia de negociacao (dia sem operacao conta como NAO positivo)
    dpos = float(np.mean([(dpa[dm == m] > 0).mean() for m in np.unique(dm)]))
    dp = dp[dp != 0] if (dp != 0).sum() > 30 else dp; sharpe = float(dp.mean() / dp.std() * np.sqrt(252)) if dp.std() > 0 else 0.0
    edges = np.linspace(0, d.dev, 6).astype(int); fold = []
    for a, b in zip(edges[:-1], edges[1:]):
        m = (idx >= a) & (idx < b); fold.append(float(pnl[m].sum()) if m.any() else 0.0)
    fpos = int(sum(1 for x in fold if x > 0)); exp_ = float(pnl.mean())
    reg = {}
    for nm in ("ADX>20", "ADX<20", "vol alta", "vol baixa"):
        mk = np.asarray(d.F[nm][0])[idx].astype(bool); reg[nm] = round(float(pnl[mk].sum()), 1)
    ok = bool(n >= CFG["q_trades"] and pf >= CFG["q_pf"] and exp_ > 0 and sharpe >= CFG["q_sharpe"] and mpos >= CFG["q_months"] and dpos >= CFG.get("q_days", 0.0) and fpos >= CFG["q_folds"])
    txt = f"{n} operações | PF {pf:.2f} | Sharpe {sharpe:.2f} | dias positivos no mês {dpos * 100:.0f}% | meses positivos {mpos * 100:.0f}% (pior mês US${worst_m:.1f}) | janelas positivas {fpos}/5 | por regime: " + ", ".join(f"{k} {v:+.0f}" for k, v in reg.items())
    return dict(ok=ok, n=int(n), pf=round(pf, 2), sharpe=round(sharpe, 2), mpos=round(mpos, 2), dpos=round(dpos, 3), worst_month=round(worst_m, 1), folds=[round(x, 1) for x in fold], fpos=fpos, exp=round(exp_, 3), regime=reg, txt=txt)
