"""Estado ao vivo do motor para o painel externo. Escrito SO pelo processo principal (leve):
status.json (atomico) + events.jsonl. Nao altera nenhum resultado; apenas observa."""
import json
import os
import threading
import time
import bootstrap  # noqa
import strategy_spec as ss


def _short(gd):
    p = ", ".join(f"{k}={v}" for k, v in gd["p"].items())
    return f"{gd['family']} {gd['tf']} | {p} | SL {gd['sl_atr']}xATR, TP {gd['tp_rr']}R, {gd['max_hold']} barras"


class StopRequested(Exception):
    pass


class LiveMonitor:
    def __init__(self, live_dir, run_id, flush_s=0.8, test_mode=False, info=None):
        os.makedirs(live_dir, exist_ok=True)
        self.dir, self.flush_s, self.lock = live_dir, flush_s, threading.Lock()
        self.t0 = time.time()
        self._last_flush = 0.0
        self._events_f = open(os.path.join(live_dir, "events.jsonl"), "a", encoding="utf-8")
        self.s = {"run_id": run_id, "test_mode": bool(test_mode), "started": self.t0, "phase": "iniciando",
                  "detail": "", "gen": 0, "gen_total": 0, "done": 0, "total": 0, "rate": 0.0, "rate_hist": [],
                  "counts": {"tested": 0, "passed_screen": 0, "survived_validation": 0, "finalists": 0,
                            "A": 0, "B": 0, "C": 0, "REPROVADA": 0},
                  "families": {}, "leaderboard": [], "recent": [], "validated": [], "finalists": [],
                  "feed": [], "info": info or {}, "finished": False, "updated": self.t0}
        self._ph_t0, self._ph_n0, self._last_rate_t = self.t0, 0, self.t0
        self._stop = False
        self.flush(True)

    # ---- fases e progresso ----
    def phase(self, name, total=0, detail="", gen=None, gen_total=None):
        with self.lock:
            self.s.update(phase=name, total=int(total), done=0, detail=detail, rate=0.0)
            if gen is not None:
                self.s["gen"] = gen
            if gen_total is not None:
                self.s["gen_total"] = gen_total
            self._ph_t0 = time.time()
        self.event("fase", name + (f" ({total} itens)" if total else ""))
        self.flush(True)

    def tick(self, n=1):
        with self.lock:
            self.s["done"] += n
            self._rate()
        self.flush()

    def _rate(self):
        now = time.time()
        el = now - self._ph_t0
        if el > 0.5:
            self.s["rate"] = round(self.s["done"] / el, 2)
        if now - self._last_rate_t > 2:
            self._last_rate_t = now
            self.s["rate_hist"] = (self.s["rate_hist"] + [self.s["rate"]])[-120:]

    def counts(self, **kw):
        with self.lock:
            self.s["counts"].update(kw)
        self.flush()

    # ---- robos ----
    def robot(self, gd, m, fitness, stage="IS"):
        """Chamado a cada robo avaliado na triagem in-sample."""
        ok = fitness is not None
        why = ""
        if not ok:
            if m.get("error"):
                why = "erro na avaliacao"
            elif m.get("n_trades", 0) < 1:
                why = "sem operacoes"
            elif m.get("ruined"):
                why = "ruina simulada"
            elif m["net"] <= 0 or m["pf"] <= 1:
                why = "nao lucra apos custos"
            else:
                why = "poucas operacoes"
        row = {"hash": gd.get("hash") or ss.Genome.from_dict(gd).hash(), "family": gd["family"], "tf": gd["tf"],
               "desc": _short(gd), "ok": ok, "why": why, "fitness": round(fitness, 3) if ok else None,
               "pf": round(m.get("pf", 0), 2), "net": round(m.get("net", 0), 1), "n": m.get("n_trades", 0),
               "dd": round(m.get("max_dd_pct", 0), 1), "gen": gd.get("meta", {}).get("gen", 0),
               "origin": gd.get("meta", {}).get("origin", ""), "t": time.time()}
        with self.lock:
            self.s["done"] += 1
            self.s["counts"]["tested"] += 1
            fam = self.s["families"].setdefault(gd["family"], {"tested": 0, "passed": 0, "best": None})
            fam["tested"] += 1
            if ok:
                self.s["counts"]["passed_screen"] += 1
                fam["passed"] += 1
                fam["best"] = max(fam["best"] or -9, row["fitness"])
                lb = self.s["leaderboard"]
                lb.append(row)
                lb.sort(key=lambda r: -r["fitness"])
                del lb[15:]
            self.s["recent"] = ([row] + self.s["recent"])[:40]
            self._rate()
        self.flush()

    def validated(self, rows):
        with self.lock:
            self.s["validated"] = rows[:15]
            self.s["counts"]["survived_validation"] = len(rows)
        self.flush(True)

    def finalist(self, row):
        with self.lock:
            self.s["finalists"].append(row)
            self.s["counts"]["finalists"] = len(self.s["finalists"])
            self.s["counts"][row["tier"]] = self.s["counts"].get(row["tier"], 0) + 1
        self.event("final", f"{row['family']} {row['hash']}: faixa {row['tier']}")
        self.flush(True)

    def event(self, kind, text):
        ev = {"t": time.time(), "kind": kind, "text": text}
        with self.lock:
            self.s["feed"] = ([ev] + self.s["feed"])[:60]
            self._events_f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            self._events_f.flush()
        self.flush()

    def request_stop(self):
        self._stop = True
        self.event("parar", "Parada solicitada: encerrando apos o item atual")

    def should_stop(self):
        return self._stop

    def check_stop(self):
        if self._stop:
            raise StopRequested()

    def finish(self, summary=None, phase="concluido", text="Execucao concluida"):
        with self.lock:
            self.s.update(finished=True, phase=phase, summary=summary)
        self.event("fim", text)
        self.flush(True)

    # ---- gravacao ----
    def flush(self, force=False):
        now = time.time()
        if not force and now - self._last_flush < self.flush_s:
            return
        with self.lock:
            self._last_flush = now
            self.s["updated"] = now
            tmp = os.path.join(self.dir, "status.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.s, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(self.dir, "status.json"))
