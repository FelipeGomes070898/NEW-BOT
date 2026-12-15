import numpy as np
import bootstrap  # noqa


def monte_carlo(R, risk_pct, equity0=1000.0, ruin_frac=0.5, n_sims=5000, seed=1, max_len=2000):
    """Reamostragem (bootstrap) dos multiplos de R das operacoes FORA da amostra, com risco fixo
    por operacao e composicao. Estima DD (p95), retorno (p5) e probabilidade de ruina."""
    R = np.asarray(R, dtype=np.float64)
    n = len(R)
    if n < 10:
        return {"ok": False, "reason": "poucas operacoes"}
    rng = np.random.default_rng(seed)
    L = min(max(n, 50), max_len)
    f = risk_pct / 100.0
    idx = rng.integers(0, n, size=(n_sims, L))
    eq = equity0 * np.cumprod(np.clip(1.0 + f * R[idx], 0.0, None), axis=1)
    peak = np.maximum.accumulate(np.concatenate([np.full((n_sims, 1), equity0), eq], axis=1), axis=1)[:, 1:]
    dd = (peak - eq) / peak * 100
    ruin = (eq.min(axis=1) <= ruin_frac * equity0).mean()
    ret = (eq[:, -1] / equity0 - 1) * 100
    return {"ok": True, "n_trades_source": int(n), "horizon_trades": int(L),
            "dd_p50_pct": float(np.percentile(dd.max(axis=1), 50)),
            "dd_p95_pct": float(np.percentile(dd.max(axis=1), 95)),
            "ret_p5_pct": float(np.percentile(ret, 5)), "ret_p50_pct": float(np.percentile(ret, 50)),
            "prob_loss": float((ret < 0).mean()), "ruin_prob": float(ruin)}
