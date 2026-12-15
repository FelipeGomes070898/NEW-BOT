"""Fila de resultados persistente (SQLite) com retomada: nada e recalculado apos desconexao do Colab."""
import json
import os
import sqlite3
import bootstrap  # noqa


class ResultStore:
    def __init__(self, run_dir):
        os.makedirs(run_dir, exist_ok=True)
        self.path = os.path.join(run_dir, "results.sqlite")
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS res(
            h TEXT, phase TEXT, genome TEXT, metrics TEXT, PRIMARY KEY(h, phase))""")
        self.db.commit()
        self._n = 0

    def done(self, phase):
        return {r[0] for r in self.db.execute("SELECT h FROM res WHERE phase=?", (phase,))}

    def all_hashes(self):
        return {r[0] for r in self.db.execute("SELECT DISTINCT h FROM res")}

    def put(self, h, phase, genome_dict, metrics, commit_every=200):
        self.db.execute("INSERT OR REPLACE INTO res VALUES(?,?,?,?)",
                        (h, phase, json.dumps(genome_dict), json.dumps(metrics)))
        self._n += 1
        if self._n % commit_every == 0:
            self.db.commit()

    def commit(self):
        self.db.commit()

    def get_phase(self, phase):
        out = {}
        for h, g, m in self.db.execute("SELECT h, genome, metrics FROM res WHERE phase=?", (phase,)):
            out[h] = (json.loads(g), json.loads(m))
        return out

    def get(self, h, phase):
        r = self.db.execute("SELECT genome, metrics FROM res WHERE h=? AND phase=?", (h, phase)).fetchone()
        return (json.loads(r[0]), json.loads(r[1])) if r else None


def write_manifest(run_dir, info):
    with open(os.path.join(run_dir, "run_manifest.json"), "w") as f:
        json.dump(info, f, indent=1, default=str)
