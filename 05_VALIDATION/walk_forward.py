"""Divisao cronologica de periodos + COFRE (holdout) que so pode ser consumido uma vez por estrategia."""
import json
import os
import time
import pandas as pd
import bootstrap  # noqa


def make_periods(t_first_ms, t_last_ms, holdout_months, is_frac, n_folds, embargo_days):
    t0, t1 = pd.Timestamp(t_first_ms, unit="ms"), pd.Timestamp(t_last_ms, unit="ms")
    emb = pd.Timedelta(days=embargo_days)
    vault_start = t1 - pd.DateOffset(months=holdout_months)
    dev_end = vault_start - emb
    is_end = t0 + (dev_end - t0) * is_frac
    f0 = is_end + emb
    step = (dev_end - f0) / n_folds
    ms = lambda x: int(x.timestamp() * 1000)  # noqa
    per = {"IS": (ms(t0), ms(is_end))}
    for k in range(n_folds):
        per[f"F{k + 1}"] = (ms(f0 + step * k), ms(f0 + step * (k + 1)))
    per["VAULT"] = (ms(vault_start), ms(t1) + 1)
    return per


class Vault:
    """Registra toda avaliacao no periodo de teste final. Reavaliar o MESMO hash e recusado;
    o total de tentativas alimenta a correcao de multiplicidade (Bonferroni)."""

    def __init__(self, path):
        self.path = path
        self.log = {"evaluated": {}, "events": []}
        if os.path.exists(path):
            with open(path) as f:
                self.log = json.load(f)

    def assert_unused(self, hashes):
        used = [h for h in hashes if h in self.log["evaluated"]]
        if used:
            raise RuntimeError(f"{len(used)} estrategia(s) ja consumiram o cofre: {used[:3]}...")

    def consume(self, hashes):
        self.assert_unused(hashes)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        for h in hashes:
            self.log["evaluated"][h] = now
        self.log["events"].append({"when": now, "n": len(hashes)})
        with open(self.path, "w") as f:
            json.dump(self.log, f, indent=1)

    @property
    def n_trials(self):
        return len(self.log["evaluated"])
