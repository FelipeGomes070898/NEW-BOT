"""Controlador do painel: baixar periodo, escolher periodo de teste (estilo StrategyQuant) e iniciar/parar.
Um unico trabalho por vez (download OU teste), executado em thread dentro do kernel do Colab."""
import copy
import json
import os
import threading
import time
import traceback
import pandas as pd
import bootstrap  # noqa
import ai_duo as ai_mod
import cpu_manager
import data_inventory
import bar_store
import tick_store
import importers
import live_monitor
import orchestrator
import walk_forward as wf

PRESETS = {
    "rapido": dict(population=200, generations=2, top_k_validation=30, top_k_vault=5, min_trades_screen=20, n_sims=1000),
    "padrao": {},
    "profundo": dict(population=3000, generations=6, top_k_validation=300, top_k_vault=20, n_sims=10000),
}


def _ms(date_str, end=False):
    t = pd.Timestamp(date_str)
    return int(t.timestamp() * 1000) + (86_400_000 - 1 if end else 0)


class Controller:
    def __init__(self, root, cfg, ds_loader=None, test_mode=False):
        self.root, self.cfg, self.test_mode = root, cfg, test_mode
        self.symbol = cfg["settings"]["symbol"]
        self.ds_loader = ds_loader
        self.job = {"state": "idle"}
        self.mon = None
        self._stop_dl = False
        self._inv = (0.0, None)
        self._ai = (0.0, None)
        self.idle_dir = os.path.join(root, "09_RUNS", "_panel")
        os.makedirs(self.idle_dir, exist_ok=True)

    # ---- leitura ----
    @property
    def live_dir(self):
        return self.mon.dir if self.mon else self.idle_dir

    def inventory(self):
        if time.time() - self._inv[0] > 4 or self._inv[1] is None:
            inv = sorted(bar_store.inventory_entries(self.root, self.symbol), key=lambda e: e["source"] != "master_m1") + data_inventory.inventory(self.root, self.symbol)
            if self.ds_loader and not inv:
                ds = self.ds_loader("test")
                inv = [{"source": "test", "provenance": "synthetic_test_only", "files": 0, "days": 0,
                        "ticks": int(len(ds.t)), "size_bytes": 0, "orig_bytes": 0, "t_first": int(ds.t[0]),
                        "t_last": int(ds.t[-1]), "months": [], "suspect_days": [], "processed_ok": True}]
            self._inv = (time.time(), inv)
        pc = self.cfg["settings"]["periods"]
        res = cpu_manager.worker_limits(self.cfg["settings"]["parallel"], cpu_manager.detect_resources())
        return {"sources": self._inv[1], "resources": res, "defaults": pc, "presets": list(PRESETS),
                "symbol": self.symbol, "search_defaults": self.cfg["settings"]["search"],
                "bars": bar_store.available(self.root, self.symbol)}

    def preview(self, p):
        a, b = _ms(p["date_from"]), _ms(p["date_to"], True)
        per = wf.make_periods(a, b, int(p["holdout_months"]), float(p["is_frac"]), int(p["folds"]),
                              int(p["embargo_days"]))
        return [{"name": k, "start": v[0], "end": v[1], "days": round((v[1] - v[0]) / 86_400_000, 1)}
                for k, v in per.items()]

    def ai_info(self, refresh=False):
        """Chaves detectadas (nunca expostas) e modelos Gemini descobertos na chave. Cache de 10 min."""
        if not refresh and self._ai[1] is not None and time.time() - self._ai[0] < 600:
            return self._ai[1]
        ck = bool(os.environ.get("ANTHROPIC_API_KEY"))
        gk = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        info = {"claude": {"key": ck, "model": self.cfg["settings"]["ai"]["claude_model"]},
                "gemini": {"key": bool(gk), "auto": None, "candidates": [], "error": None}}
        if gk:
            try:
                g = ai_mod.Gemini(gk, "auto", 20)
                info["gemini"]["auto"] = g.discover()
                info["gemini"]["candidates"] = g.candidates[:12]
            except Exception as e:  # noqa
                info["gemini"]["error"] = repr(e)[:160]
        self._ai = (time.time(), info)
        return info

    def job_status(self):
        j = dict(self.job)
        j["live"] = bool(self.mon)
        return j

    # ---- acoes ----
    def _busy(self):
        return self._thread_alive()

    def _thread_alive(self):
        t = getattr(self, "_thread", None)
        return bool(t and t.is_alive())

    def start_download(self, start, end):
        if self._busy():
            return {"ok": False, "error": "ja existe um trabalho em andamento"}
        self._stop_dl = False
        self.job = {"state": "running", "kind": "download", "note": f"baixando {start} a {end}", "progress": {}}
        self._thread = threading.Thread(target=self._download, args=(start, end), daemon=True)
        self._thread.start()
        return {"ok": True}

    def _download(self, start, end):
        try:
            def prog(d):
                self.job["progress"] = d
            failed = importers.dukascopy_download(self.root, self.symbol, start, end, progress=prog,
                                                  should_stop=lambda: self._stop_dl, log=lambda *a: None)
            self._inv = (0.0, None)
            note_extra = ""
            try:   # acrescenta o que foi baixado ao historico M1 unico (so fora do periodo que a HFM ja cobre)
                if "hfm_m1" in bar_store.available(self.root, self.symbol):
                    mm = bar_store.build_master(self.root, self.symbol, int(self.cfg["market"]["digits"]), log=lambda *a: None)
                    note_extra = f" | historico M1 unico: {mm['n_bars']:,} velas"
                    self._inv = (0.0, None)
            except Exception as e:  # noqa
                note_extra = f" | M1 unico nao atualizado: {e!r}"[:160]
            self.job.update(state="stopped" if self._stop_dl else "done", failed=len(failed),
                            note=("download interrompido" if self._stop_dl else "download concluido") + note_extra)
        except Exception as e:
            self.job.update(state="error", error=f"{e!r}", trace=traceback.format_exc()[-1500:])

    def start_test(self, p):
        if self._busy():
            return {"ok": False, "error": "ja existe um trabalho em andamento"}
        src = p["source"]
        self.job = {"state": "running", "kind": "test", "note": "preparando dados", "params": p}
        self.mon = live_monitor.LiveMonitor(
            os.path.join(self.root, "09_RUNS", f"run_{time.strftime('%Y%m%d_%H%M%S')}", "live"),
            time.strftime("run_%Y%m%d_%H%M%S"), test_mode=self.test_mode)
        self.mon.phase("Preparando dados (cache binario)")
        self._thread = threading.Thread(target=self._run_test, args=(p, src, self.mon), daemon=True)
        self._thread.start()
        return {"ok": True, "run_id": self.mon.s["run_id"]}

    def _run_test(self, p, src, mon):
        try:
            if self.ds_loader:
                ds = self.ds_loader(src)
            elif src in bar_store.BAR_PROVENANCE:
                ds = bar_store.BaseBars.load(self.root, self.symbol, src, int(self.cfg["market"]["digits"]))
                mon.event("dados", f"{src}: {len(ds):,} velas reais (resultado PRELIMINAR; nao aprova robos)")
            else:
                inv = {s["source"]: s for s in data_inventory.inventory(self.root, self.symbol)}
                if src not in inv:
                    raise ValueError(f"fonte '{src}' sem dados importados")
                if inv[src]["suspect_days"] and not p.get("allow_suspect"):
                    raise ValueError(f"{len(inv[src]['suspect_days'])} dia(s) incompletos em {src}: complete o download "
                                     f"(ex.: {inv[src]['suspect_days'][0]}) ou marque 'permitir dias incompletos'")
                if not inv[src]["processed_ok"]:
                    tick_store.build_processed(self.root, self.symbol, src, int(self.cfg["market"]["digits"]))
                ds = tick_store.TickDataset.load(self.root, self.symbol, src)
            period = (_ms(p["date_from"]), _ms(p["date_to"], True))
            cfg2 = copy.deepcopy(self.cfg)
            cfg2["settings"]["periods"].update(holdout_months=int(p["holdout_months"]), in_sample_frac=float(p["is_frac"]),
                                               validation_folds=int(p["folds"]), embargo_days=int(p["embargo_days"]))
            ov = dict(PRESETS.get(p.get("preset", "padrao"), {}))
            nsims = ov.pop("n_sims", None)
            if nsims:
                cfg2["settings"]["monte_carlo"]["n_sims"] = nsims
            for k in ("population", "generations"):
                if p.get(k):
                    ov[k] = int(p[k])
            lim = cpu_manager.worker_limits(self.cfg["settings"]["parallel"], cpu_manager.detect_resources())
            nw = int(p.get("workers") or lim["default"])
            nw = max(1, min(nw, lim["max_cpu"]))
            mon.event("cpu", f"usando {nw} de {lim['max_cpu']} nucleos (RAM permite ate {lim['max_ram']})")
            duo = None
            if p.get("use_ai") and self.cfg["settings"]["ai"].get("enabled", True):
                gm = p.get("gemini_model")
                duo = ai_mod.AIDuo.from_env(self.cfg["settings"]["ai"],
                                            gemini_model=None if gm in (None, "", "auto") else gm)
                duo.attach(mon, os.path.join(self.root, "09_RUNS", mon.s["run_id"]))
                names = ", ".join(f"{a.name}={a.model}" for a in duo.ais) or "nenhuma IA disponivel (confira as chaves)"
                mon.event("ia", "IAs ativas: " + names)
            res = orchestrator.run_pipeline(self.root, mon.s["run_id"], cfg2, source=src, ds=ds, period=period, n_workers=nw, ai_duo=duo,
                                            quick=bool(p.get("quick", True)), monitor=mon, overrides=ov, prescreen=bool(p.get("prescreen", True)),
                                            test_mode=self.test_mode, log=lambda *a: None)
            self.job.update(state="done", note="teste concluido", summary=res["summary"])
        except live_monitor.StopRequested:
            mon.finish(None, phase="interrompido", text="Interrompido pelo usuario")
            self.job.update(state="stopped", note="teste interrompido")
        except Exception as e:
            mon.event("erro", repr(e))
            mon.finish(None, phase="erro", text=repr(e))
            self.job.update(state="error", error=repr(e), trace=traceback.format_exc()[-1500:])

    def stop(self):
        self._stop_dl = True
        if self.mon and self.job.get("kind") == "test" and self.job.get("state") == "running":
            self.mon.request_stop()
        return {"ok": True}
