"""Evolucao controlada: elitismo + mutacao de passo unico + cruzamento dentro da mesma familia.
A aptidao usada aqui deve vir SOMENTE do periodo in-sample (nunca da validacao nem do cofre)."""
import copy
import numpy as np
import bootstrap  # noqa
from strategy_spec import Genome, PARAM_SPACE, EXIT_SPACE, MAX_HOLD, SESSIONS, TFS, repair
from strategy_generator import random_genome


def _step(rng, v, spec):
    lo, hi, kind, st = spec
    nv = v + rng.choice([-1, 1]) * st * int(rng.integers(1, 3))
    nv = min(max(nv, lo), hi)
    return int(nv) if kind is int else float(round(nv, 6))


def mutate(g, rng, rate=0.3):
    c = copy.deepcopy(g)
    c.meta = {"origin": "mutation", "parent": g.hash()}
    names = list(PARAM_SPACE[g.family]) + list(EXIT_SPACE) + ["max_hold", "session", "tf"]
    for nm in names:
        if rng.random() > rate / 2:
            continue
        if nm in c.p:
            c.p[nm] = _step(rng, c.p[nm], PARAM_SPACE[g.family][nm])
        elif nm in EXIT_SPACE:
            setattr(c, nm, _step(rng, getattr(c, nm), EXIT_SPACE[nm]))
        elif nm == "max_hold":
            c.max_hold = int(rng.choice(MAX_HOLD))
        elif nm == "session":
            c.session = int(rng.integers(0, len(SESSIONS)))
        elif nm == "tf":
            c.tf = str(rng.choice(TFS))
    return repair(c)


def crossover(a, b, rng):
    if a.family != b.family:
        return mutate(a, rng)
    c = copy.deepcopy(a)
    c.meta = {"origin": "crossover", "parents": [a.hash(), b.hash()]}
    for k in c.p:
        if rng.random() < 0.5:
            c.p[k] = b.p[k]
    for k in ("sl_atr", "tp_rr", "atr_n", "max_hold", "session", "tf"):
        if rng.random() < 0.5:
            setattr(c, k, getattr(b, k))
    return repair(c)


def next_generation(scored, n_new, seed, seen_hashes, elite_frac=0.1, mutation_rate=0.3, fresh_frac=0.1):
    """scored: lista [(Genome, score)] ja filtrada (score finito). Retorna novos genomas inedito."""
    rng = np.random.default_rng(seed)
    scored = sorted(scored, key=lambda x: -x[1])
    k = max(2, int(len(scored) * 0.25))
    pool = [g for g, _ in scored[:k]]
    out, seen = [], set(seen_hashes)
    tries = 0
    while len(out) < n_new and tries < n_new * 30:
        tries += 1
        r = rng.random()
        if not pool or r < fresh_frac:
            g = random_genome(rng)
        elif r < 0.6:
            g = mutate(pool[int(rng.integers(len(pool)))], rng, mutation_rate)
        else:
            g = crossover(pool[int(rng.integers(len(pool)))], pool[int(rng.integers(len(pool)))], rng)
        h = g.hash()
        if h not in seen:
            seen.add(h)
            out.append(g)
    return out
