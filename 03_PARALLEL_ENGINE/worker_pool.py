"""Pool de processos (fork) com dados em memoria compartilhada (mmap + barras pre-aquecidas no pai)."""
import multiprocessing as mp
import bootstrap  # noqa
import strategy_spec as ss
import execution_simulator as sim

G = {"ctx": {}, "costs": None}   # preenchido no processo pai ANTES do fork


def setup(contexts, costs, prewarm_tfs=("M5", "M15", "M30", "H1")):
    """contexts: {nome_da_fatia: SliceContext}. Barras sao calculadas uma vez no pai e herdadas."""
    for c in contexts.values():
        for tf in prewarm_tfs:
            c.bars(tf)
    G["ctx"], G["costs"] = contexts, costs


def eval_task(task):
    """task = (genome_dict, slice_name, stress_cfg_or_None, keep_trades)"""
    gd, sl, stress, keep = task
    g = ss.Genome.from_dict(gd)
    costs = G["costs"].stressed(stress) if stress else G["costs"]
    try:
        m = sim.simulate(g, G["ctx"][sl], costs, with_trades=False)
    except Exception as e:  # um erro numa estrategia nao derruba o lote
        m = {"error": repr(e), "n_trades": 0, "net": 0.0, "pf": 0.0}
    if not keep:
        m.pop("R", None)
    return g.hash(), sl, m


def run_parallel(tasks, n_workers, chunksize=32):
    """Gera (hash, slice, metrics). n_workers=1 roda no proprio processo (testes/depuracao)."""
    if n_workers <= 1 or len(tasks) < 2:
        for t in tasks:
            yield eval_task(t)
        return
    ctx = mp.get_context("fork")
    with ctx.Pool(n_workers) as pool:
        for r in pool.imap_unordered(eval_task, tasks, chunksize=chunksize):
            yield r
