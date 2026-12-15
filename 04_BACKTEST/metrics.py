import numpy as np
import bootstrap  # noqa


def compute_metrics(tr, t_ms, equity0, days_total):
    """tr: saida de run_ticks. t_ms: tempos dos ticks da fatia. days_total: dias com dados na fatia."""
    n = len(tr["pnl"])
    m = {"n_trades": int(n), "skipped_lot": tr["skipped_lot"], "skipped_margin": tr["skipped_margin"],
         "ruined": tr["ruined"], "days_total": int(days_total)}
    if n == 0:
        m.update(net=0.0, pf=0.0, win_rate=0.0, expectancy=0.0, tstat_R=0.0, max_dd_abs=0.0, max_dd_pct=0.0,
                 mean_daily=0.0, median_daily=0.0, pos_days=0, neg_days=0, worst_day=0.0, best_day=0.0,
                 mean_R=0.0, daily_sharpe=0.0)
        return m
    pnl = np.asarray(tr["pnl"])
    R = pnl / np.asarray(tr["risk_usd"])
    gw, gl = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
    eq = equity0 + np.cumsum(pnl)
    peak = np.maximum.accumulate(np.concatenate(([equity0], eq)))[1:]
    dd = peak - eq
    sd = R.std(ddof=1) if n > 1 else 0.0
    day = np.asarray(t_ms[np.asarray(tr["exit_i"])]) // 86_400_000
    ud, inv = np.unique(day, return_inverse=True)
    dpnl = np.bincount(inv, weights=pnl)
    full = np.zeros(max(days_total, len(ud)))
    full[:len(dpnl)] = dpnl
    m.update(net=float(pnl.sum()), gross_win=float(gw), gross_loss=float(gl),
             pf=float(gw / gl) if gl > 0 else (99.0 if gw > 0 else 0.0),
             win_rate=float((pnl > 0).mean()), expectancy=float(pnl.mean()), mean_R=float(R.mean()),
             tstat_R=float(R.mean() / (sd / np.sqrt(n))) if sd > 0 else 0.0,
             max_dd_abs=float(dd.max()), max_dd_pct=float((dd / peak).max() * 100),
             mean_daily=float(full.mean()), median_daily=float(np.median(full)),
             pos_days=int((dpnl > 0).sum()), neg_days=int((dpnl < 0).sum()),
             worst_day=float(dpnl.min()), best_day=float(dpnl.max()),
             daily_sharpe=float(full.mean() / full.std() * np.sqrt(252)) if full.std() > 0 else 0.0,
             R=R.astype(np.float32).tolist() if n <= 20000 else None)
    return m
