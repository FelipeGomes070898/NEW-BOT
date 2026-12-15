"""Camada que liga genoma -> sinais -> simulador de ticks -> metricas, sobre uma fatia de dados REAIS."""
import numpy as np
import bootstrap  # noqa
import bars as bars_mod
import indicators
import strategy_spec as ss
import tick_engine
import metrics as met


class SliceContext:
    """Fatia de ticks reais + barras e indicadores em cache por timeframe."""

    def __init__(self, ds):
        self.ds = ds
        self.t = np.asarray(ds.t)
        self.bid = np.asarray(ds.bid)
        self.ask = np.asarray(ds.ask)
        self._bars = {}
        self._ind = {}
        self.days = len(np.unique(self.t // 86_400_000)) if len(self.t) else 0

    def bars(self, tf):
        if tf not in self._bars:
            self._bars[tf] = bars_mod.build_bars(self.t, self.bid, self.ask, tf)
            self._ind[tf] = indicators.IndicatorCache(self._bars[tf])
        return self._bars[tf], self._ind[tf]


def simulate(genome, ctx, costs, with_trades=False):
    b, cache = ctx.bars(genome.tf)
    if len(b["close"]) < 50:
        return {"n_trades": 0, "net": 0.0, "pf": 0.0, "insufficient_data": True}
    sig, sl, tp = ss.build_signals(genome, cache)
    tr = tick_engine.run_ticks(ctx.bid, ctx.ask, b, sig, sl, tp, genome.max_hold, costs)
    m = met.compute_metrics(tr, ctx.t, costs.equity0, ctx.days)
    if with_trades:
        m["_trades"] = tr
    return m
