"""Gerador de hipoteses: amostra genomas por familia com semente reprodutivel, remove duplicatas."""
import numpy as np
import bootstrap  # noqa
from strategy_spec import (Genome, PARAM_SPACE, EXIT_SPACE, MAX_HOLD, SESSIONS, TFS, repair)


def _draw(rng, spec):
    lo, hi, kind, step = spec
    if kind is int:
        vals = np.arange(lo, hi + 1, step)
        return int(rng.choice(vals))
    vals = np.round(np.arange(lo, hi + 1e-9, step), 6)
    return float(rng.choice(vals))


def random_genome(rng, family=None):
    fam = family or str(rng.choice(list(PARAM_SPACE)))
    p = {k: _draw(rng, v) for k, v in PARAM_SPACE[fam].items()}
    g = Genome(family=fam, tf=str(rng.choice(TFS)), p=p,
               sl_atr=_draw(rng, EXIT_SPACE["sl_atr"]), tp_rr=_draw(rng, EXIT_SPACE["tp_rr"]),
               atr_n=_draw(rng, EXIT_SPACE["atr_n"]), max_hold=int(rng.choice(MAX_HOLD)),
               session=int(rng.integers(0, len(SESSIONS))), meta={"origin": "random"})
    return repair(g)


def generate_population(n, seed, exclude_hashes=(), families=None):
    """Familias em rodizio para cobrir todas as hipoteses. Duplicatas e ja-testados sao descartados."""
    rng = np.random.default_rng(seed)
    fams = families or list(PARAM_SPACE)
    seen = set(exclude_hashes)
    out = []
    tries = 0
    while len(out) < n and tries < n * 50:
        tries += 1
        g = random_genome(rng, fams[len(out) % len(fams)])
        h = g.hash()
        if h in seen:
            continue
        seen.add(h)
        out.append(g)
    return out
