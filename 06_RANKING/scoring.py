import numpy as np
import bootstrap  # noqa


def fitness(m, min_trades):
    """Aptidao para EVOLUCAO (somente in-sample): t-stat dos multiplos de R, penalizando DD e poucas ops.
    None = descartada (nao entra na reproducao)."""
    if m.get("error") or m.get("ruined") or m.get("n_trades", 0) < min_trades:
        return None
    if m["net"] <= 0 or m["pf"] <= 1.0:
        return None
    dd = min(max(m["max_dd_pct"], 1.0), 99.0)
    return float(m["tstat_R"] * (1 - dd / 100.0) * min(1.0, m["n_trades"] / (3.0 * min_trades)))


def pooled_stats(R_lists):
    R = np.concatenate([np.asarray(r, dtype=np.float64) for r in R_lists if r]) if any(R_lists) else np.zeros(0)
    n = len(R)
    if n < 2:
        return {"n": int(n), "mean_R": 0.0, "tstat": 0.0}
    sd = R.std(ddof=1)
    return {"n": int(n), "mean_R": float(R.mean()), "tstat": float(R.mean() / (sd / np.sqrt(n))) if sd > 0 else 0.0}
