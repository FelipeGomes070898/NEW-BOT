"""Robustez: vizinhanca de parametros, estresse de custos e checagem entre fontes de dados."""
import copy
import numpy as np
import bootstrap  # noqa
from strategy_spec import PARAM_SPACE, EXIT_SPACE, repair
import execution_simulator as sim


def neighbors(g, max_n=12, seed=0):
    rng = np.random.default_rng(seed)
    out, seen = [], {g.hash()}
    specs = [("p", k, v) for k, v in PARAM_SPACE[g.family].items()] + [("x", k, v) for k, v in EXIT_SPACE.items()]
    for kind, k, (lo, hi, typ, st) in specs:
        for sgn in (-1, 1):
            c = copy.deepcopy(g)
            cur = c.p[k] if kind == "p" else getattr(c, k)
            nv = min(max(cur + sgn * st, lo), hi)
            nv = int(nv) if typ is int else round(float(nv), 6)
            if kind == "p":
                c.p[k] = nv
            else:
                setattr(c, k, nv)
            c = repair(c)
            if c.hash() not in seen:
                seen.add(c.hash())
                out.append(c)
    rng.shuffle(out)
    return out[:max_n]


def neighbor_plateau(g, ctxs, costs, max_n=12):
    """Fracao de vizinhos lucrativos (liquido > 0 e PF > 1) em cada contexto."""
    res = {}
    nb = neighbors(g, max_n)
    for name, ctx in ctxs.items():
        ok = 0
        for c in nb:
            m = sim.simulate(c, ctx, costs)
            ok += int(m["n_trades"] > 0 and m["net"] > 0 and m["pf"] > 1.0)
        res[name] = ok / max(len(nb), 1)
    res["n_neighbors"] = len(nb)
    return res


def cost_stress(g, ctxs, costs, stress_cfg):
    sc = costs.stressed(stress_cfg)
    tot, n = 0.0, 0
    for ctx in ctxs.values():
        m = sim.simulate(g, ctx, sc)
        tot += m["net"]
        n += m["n_trades"]
    return {"net_stressed": float(tot), "n_trades": int(n), "passes": bool(tot > 0 and n > 0)}


def cross_source(g, ctx_other, costs):
    m = sim.simulate(g, ctx_other, costs)
    return {"net": m["net"], "pf": m["pf"], "n_trades": m["n_trades"],
            "passes": bool(m["n_trades"] > 0 and m["net"] > 0)}
