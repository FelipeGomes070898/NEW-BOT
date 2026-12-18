"""APRIMORAR MEU ROBO: o usuario envia o .mq5 e o .set; o sistema emula o robo (meurobo_core), busca parametros melhores
(evolucao) e valida os melhores no mesmo funil da fabrica: DESENVOLVIMENTO (busca em 4 blocos) -> ROBUSTEZ (Monte Carlo, vizinhanca de parametros,
custo dobrado) -> HOLDOUT -> META DIARIA em escada. No fim gera .mq5 com os valores novos, .set, relatorio e curva esperada, em zip."""
import os, io, re, json, time, math, random, threading, zipfile, hashlib
import numpy as np
import meurobo_core as mc

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "aprovados", "meurobo")

# (min, max, tipo)  tipo: f = decimal, f2 = decimal 2 casas, i = inteiro, b = liga/desliga, tf = timeframe em minutos
SPACE = {
    "InpSLTpMult": (0.8, 6.0, "f"), "InpBasketStopPct": (1.0, 10.0, "f"), "InpDailyLossStopPct": (2.0, 15.0, "f"), "InpMaxLotAbs": (0.01, 0.5, "f2"), "InpPauseHoursAfterStop": (1, 48, "i"),
    "InpLotSize": (0.01, 0.10, "f2"), "InpDailyProfitPercent": (0.3, 8.0, "f"), "InpMaxDrawdown": (-300.0, -10.0, "f"), "InpAllowSellTrades": (0, 1, "b"),
    "InpUseCandleAnalysis": (0, 1, "b"), "InpCandleTimeframe": (5, 60, "tf"), "InpCandlesToAnalyze": (5, 20, "i"), "InpBullishThreshold": (50.0, 90.0, "f"), "InpMinCandleScore": (30.0, 90.0, "f"),
    "InpAnalyzeVolume": (0, 1, "b"), "InpAnalyzeBodies": (0, 1, "b"),
    "InpUseBreakoutSystem": (0, 1, "b"), "InpResistancePeriod": (10, 60, "i"), "InpBreakoutMinPoints": (5.0, 200.0, "f"), "InpMaxRetracementPercent": (10.0, 100.0, "f"),
    "InpRequireVolumeConfirmation": (0, 1, "b"), "InpVolumeMultiplier": (0.8, 2.5, "f"), "InpBreakoutConfirmBars": (1, 6, "i"),
    "InpAutoReverseOnBreakout": (0, 1, "b"), "InpMinBreakoutForReverse": (10.0, 200.0, "f"), "InpCloseOppositePositions": (0, 1, "b"), "InpOpenReversePosition": (0, 1, "b"), "InpReverseMinScore": (50, 95, "i"),
    "InpUseRSI": (0, 1, "b"), "InpRSIPeriod": (5, 30, "i"), "InpUseMACD": (0, 1, "b"), "InpUseBollinger": (0, 1, "b"), "InpBBPeriod": (10, 40, "i"), "InpBBDeviation": (1.5, 3.0, "f"),
    "InpUseCapitalGrowth": (0, 1, "b"), "InpGrowthFactor": (0.5, 1.5, "f"), "InpMaxLotMultiplier": (1.0, 20.0, "f"), "InpAIControlsLotSize": (0, 1, "b"), "InpRiskPercent": (0.5, 5.0, "f"),
    "InpGridStep": (10.0, 300.0, "f"), "InpMaxPositions": (1, 10, "i"), "InpTakeProfit": (30.0, 600.0, "f"), "InpUseDynamicGrid": (0, 1, "b"),
    "InpUsePartialClose": (0, 1, "b"), "InpUseTrailingStop": (0, 1, "b"), "InpTrailingStart": (20.0, 300.0, "f"), "InpTrailingStep": (10.0, 200.0, "f"),
    "InpUseBreakEven": (0, 1, "b"), "InpBreakEvenStart": (20.0, 300.0, "f"), "InpBreakEvenProfit": (0.0, 100.0, "f"), "InpMaxSpread": (20, 100, "i"), "InpAvoidNews": (0, 1, "b"),
}
LABEL = {"InpAIControlsLotSize": "IA controla o lote (sem IA => lote mínimo)", "InpSLTpMult": "Stop = X × TP", "InpTakeProfit": "Take Profit (pts)", "InpGridStep": "Distância do grid (pts)"}
DEF = dict(goal=30.0, bank=1000.0, minutes=30, haircut=0.5, chart_tf=15, max_dd=25.0, min_pf=1.15, min_months=0.70, min_days=0.20, min_trades=120, cores=2, pause_factory=True)

def fmt(v):
    if isinstance(v, bool): return "true" if v else "false"
    if isinstance(v, int): return str(v)
    if isinstance(v, float): return ("%.6f" % v).rstrip("0").rstrip(".") if v != int(v) else "%.1f" % v
    return str(v)

def clamp(nm, v):
    lo, hi, k = SPACE[nm]
    if k == "b": return bool(v)
    if k == "tf": return int(min((5, 15, 30, 60), key=lambda t: abs(t - v)))
    v = min(hi, max(lo, v))
    return int(round(v)) if k == "i" else round(v, 2)

def norm(par): return {k: (mc.tf_minutes(v) if k == "InpCandleTimeframe" else v) for k, v in par.items()}
def pkey(par): return hashlib.sha1(json.dumps({k: par[k] for k in SPACE}, sort_keys=True, default=str).encode()).hexdigest()[:14]

def mutate(par, rng, space, k=None, parent2=None):
    p = dict(par); names = list(space)
    if parent2 is not None and rng.random() < 0.5:
        for nm in rng.sample(names, max(1, len(names) // 3)): p[nm] = parent2[nm]
    k = k or min(6, 1 + int(rng.expovariate(0.9)))
    for nm in rng.sample(names, min(k, len(names))):
        lo, hi, kind = space[nm]
        if kind == "b": p[nm] = not bool(p[nm])
        elif kind == "tf": p[nm] = rng.choice([5, 15, 30, 60])
        else:
            sc = rng.choice([0.04, 0.12, 0.35]); p[nm] = clamp(nm, float(p[nm]) + rng.gauss(0, 1) * sc * (hi - lo))
    return p

def neighbor(par, rng, space, amp=0.15):
    p = dict(par)
    for nm, (lo, hi, kind) in space.items():
        if kind in ("b", "tf") or rng.random() < 0.4: continue
        v = float(p[nm]); p[nm] = clamp(nm, v * (1 + rng.uniform(-amp, amp)) if abs(v) > 1e-9 else v)
    return p

# ------------------------------------------------------------------ workers (processos)
def _winit():
    mc.base(); par = {k: 0 for k in mc.KEYS}; par.update(InpCandleTimeframe=15, InpCandlesToAnalyze=10, InpResistancePeriod=20, InpBreakoutConfirmBars=2, InpRSIPeriod=14, InpBBPeriod=20, InpBBDeviation=2.0,
                                                           InpVolatilityPeriod=20, InpBaseCapital=1000.0, InpMaxPositions=3, InpMaxLotAbs=0.5, InpLotSize=0.01, InpTakeProfit=80.0, InpGridStep=30.0)
    mc.run(par, 0, 3000)

def w_run(a):
    par, lo, hi, bank, stress, tr = a
    try:
        m = mc.run(par, lo, hi, bank=bank, stress=stress, with_trades=tr)
        return m
    except Exception as e: return dict(ok=False, err=repr(e))

# ------------------------------------------------------------------ avaliacao / criterios
def score(m, cfg):
    if not m.get("ok"): return -2000.0
    if m["ruined"]: return -500.0 * (2.0 - m["alive"])
    if m["n"] < cfg["min_trades"]: return -50.0 + min(m["daily"], 0)
    if m["daily"] <= 0: return m["daily"]
    cons = min(1.0, m["mpos"] / max(cfg["min_months"], 1e-9)) ** 2 * min(1.0, m["dpos"] / max(cfg["min_days"], 1e-9)) * (m["fpos"] / 4.0); dd = 1.0 + max(0.0, m["dd"] - 12.0) / 12.0
    s = m["daily"] * cons / dd
    return s - 5.0 if m["dd"] > cfg["max_dd"] else s

def sig(m): return (round(m.get('net', 0), 1), m.get('n', 0), round(m.get('dd', 0), 2))

def gate_tv(m, cfg):
    return [("PF ≥ %.2f" % cfg["min_pf"], m["pf"] >= cfg["min_pf"], f"PF {m['pf']:.2f}"),
            (f"≥ {cfg['min_trades']} operações", m["n"] >= cfg["min_trades"], f"{m['n']} ops"),
            ("meses positivos ≥ %d%%" % round(cfg["min_months"] * 100), m["mpos"] >= cfg["min_months"], f"{m['mpos'] * 100:.0f}% dos meses"),
            ("dias positivos no mês ≥ %d%%" % round(cfg["min_days"] * 100), m["dpos"] >= cfg["min_days"], f"{m['dpos'] * 100:.0f}% dos dias"),
            ("3 de 4 blocos de tempo no lucro", m["fpos"] >= 3, f"{m['fpos']}/4 blocos"),
            ("queda máxima ≤ %d%%" % cfg["max_dd"], m["dd"] <= cfg["max_dd"] and not m["ruined"], f"{m['dd']:.1f}%")]

class Job:
    def __init__(self, mq5, setx, name, cfg, log=print):
        self.mq5 = mq5; self.setx = setx or ""; self.name = re.sub(r"[^A-Za-z0-9_.-]+", "_", name or "MeuRobo")[:40] or "MeuRobo"; self.cfg = dict(DEF); self.cfg.update(cfg or {})
        mq = mc.parse_mq5(mq5); sp = mc.parse_set(self.setx); self.par = dict(mq); self.par.update(sp); self.cfg_tf = int(self.cfg["chart_tf"])
        self.par["InpCandleTimeframe"] = mc.tf_minutes(sp.get("InpCandleTimeframe", mq.get("InpCandleTimeframe", "PERIOD_M15")), self.cfg_tf)
        for k in mc.KEYS: self.par.setdefault(k, 0)
        self.space = {k: v for k, v in SPACE.items() if k in self.par}
        mx = self.cfg["bank"] / 100 * 0.05; self.space["InpMaxLotAbs"] = (0.01, max(0.01, round(mx, 2)), "f2"); self.space["InpLotSize"] = (0.01, min(0.10, max(0.01, round(mx, 2))), "f2")
        if self.par.get("InpUseMartingale"): pass      # martingale ja ligado pelo usuario: o sistema nao mexe
        self.logf = log; self.lock = threading.Lock(); self.stop = False; self.th = None; self.pool = None; self.t0 = 0.0
        self.st = dict(status="criado", phase="", gen=0, evals=0, elapsed=0, best=None, baseline=None, level=None, days_level=self.cfg["min_days"], goal=self.cfg["goal"], cands=[], variants=[], log=[], done=False, zips={}, warn=[], minutes=self.cfg["minutes"], verdict="")
        self.rng = random.Random(7); self.seen = set(); self.elite = []; self.piped = set(); self.B = mc.base(); self.zips = {}

    # ---- util
    def log(self, m):
        with self.lock:
            self.st["log"].append(time.strftime("%H:%M:%S ") + m); self.st["log"] = self.st["log"][-80:]
        try: self.logf(m)
        except Exception: pass

    def runs(self, jobs):
        """jobs: lista de (par, lo, hi, stress, with_trades) -> metricas (em paralelo)"""
        args = [(p, lo, hi, self.cfg["bank"], s, tr) for (p, lo, hi, s, tr) in jobs]
        if self.pool: out = list(self.pool.map(w_run, args, chunksize=1))
        else: out = [w_run(a) for a in args]
        with self.lock: self.st["evals"] += len(args)
        return out

    def summ(self, m):
        return None if not m or not m.get("ok") else {k: (round(m[k], 3) if isinstance(m[k], float) else m[k]) for k in ("net", "daily", "daily_pct", "dd", "pf", "n", "mpos", "dpos", "fpos", "ruined", "lot_max", "final")}

    def periods(self):
        B = self.B; return dict(TV=(0, B["dev"]), DEV=(0, B["dev"]), HOLD=B["hold"])

    # ---- pipeline completo de um candidato
    def pipeline(self, par, m_tv, tag):
        P = self.periods(); c = self.cfg; stages = []; stop = None; fails = []
        def add(nm, rows):
            nonlocal stop
            ok = all(r[1] for r in rows); stages.append((nm, ok, " · ".join(f"{r[0]}: {r[2]}" for r in rows)))
            if not ok and stop is None: stop = nm; fails.extend(f"{r[0]} ({r[2]})" for r in rows if not r[1])
        add("DESENVOLVIMENTO (jul/2022–abr/2026, 4 blocos)", gate_tv(m_tv, c))
        md, mh, ms = self.runs([(par, *P["DEV"], 0.0, True), (par, *P["HOLD"], 0.0, False), (par, *P["DEV"], 1.0, False)])
        mcx = []
        if md.get("ok") and len(md["trades"]) >= 30:
            import engine
            mcx = engine.mc_checks(md["trades"])
        nb = [neighbor(par, self.rng, self.space) for _ in range(20)]; mn = self.runs([(q, *P["TV"], 0.0, False) for q in nb])
        pos = np.mean([x.get("ok") and x["net"] > 0 for x in mn]); med = float(np.median([x["daily"] for x in mn if x.get("ok")] or [0.0]))
        rows = [(a, b, t) for a, b, t in mcx] + [("vizinhança: ≥70% dos parâmetros próximos lucram", pos >= 0.70, f"{pos * 100:.0f}% lucram"),
                                                  ("vizinhança: mediana ≥ 40% do resultado", med >= 0.4 * max(m_tv["daily"], 1e-9), f"US${med:.2f}/dia vs US${m_tv['daily']:.2f}"),
                                                  ("custo dobrado (spread×2 + deslize): lucro > 0", ms["net"] > 0, f"US${ms['net']:+.0f}")]
        add("ROBUSTEZ", rows)
        add("HOLDOUT (maio–nov/2026, nunca visto na busca)", [("lucro > 0", mh["net"] > 0, f"US${mh['net']:+.0f}"), ("PF ≥ 1.05", mh["pf"] >= 1.05, f"PF {mh['pf']:.2f}"),
                                                              ("queda ≤ %d%%" % c["max_dd"], mh["dd"] <= c["max_dd"] and not mh["ruined"], f"{mh['dd']:.1f}%")])
        est = min(md["daily"], m_tv["daily"]) * c["haircut"] if md.get("ok") else 0.0; lvl = self.st["level"]
        add("META DIÁRIA", [(f"estimativa conservadora (×{c['haircut']}) ≥ US${lvl}/dia", est >= lvl, f"US${est:.2f}/dia ({est / c['bank'] * 100:.2f}% da banca)")])
        passed_core = stop is None or stop == "META DIÁRIA"
        verdict = "APROVADO" if stop is None else ("robusto, abaixo da meta atual" if passed_core else f"parou em {stop}")
        return dict(tag=tag, par=par, stages=stages, stopped=stop, verdict=verdict, est=est, tv=self.summ(m_tv), dev=self.summ(md), hold=self.summ(mh), key=pkey(par), robust=passed_core,
                    fails=fails, trades=md.get("trades"), eq_day=md.get("eq_day"), day_ids=md.get("day_ids"))

    # ---- busca
    def search(self):
        c = self.cfg; P = self.periods(); rng = self.rng; cores = max(1, int(c["cores"])); lam = max(12, cores * 8)
        base = dict(self.par); mb = self.runs([(base, *P["TV"], 0.0, False)])[0]; elite = [dict(par=base, m=mb, s=score(mb, c), key=pkey(base))]; self.seen.add(pkey(base))
        gen = 0; last_pipe = 0
        while not self.stop and time.time() - self.t0 < c["minutes"] * 60:
            gen += 1; kids = []
            pool_top = elite[:30]
            while len(kids) < lam:
                src = elite if rng.random() < 0.2 else pool_top; a = min(rng.sample(src, min(2, len(src))), key=lambda e: -e["s"]); b = rng.choice(pool_top)
                ch = mutate(a["par"], rng, self.space, parent2=b["par"] if rng.random() < 0.25 else None, k=(rng.randint(3, 8) if rng.random() < 0.10 else None))
                k = pkey(ch)
                if k in self.seen: continue
                self.seen.add(k); kids.append(ch)
            res = self.runs([(q, *P["TV"], 0.0, False) for q in kids])
            for q, m in zip(kids, res):
                if m.get("ok"): elite.append(dict(par=q, m=m, s=score(m, c), key=pkey(q), sig=sig(m)))
            elite.sort(key=lambda e: -e["s"]); un = {}; 
            for e in elite: un.setdefault(e.get("sig") or sig(e["m"]), e)      # parametros diferentes com o MESMO comportamento contam uma vez so
            elite = sorted(un.values(), key=lambda e: -e["s"])[:80]; self.elite = elite
            with self.lock:
                self.st.update(gen=gen, elapsed=int(time.time() - self.t0), best=dict(score=round(elite[0]["s"], 3), **(self.summ(elite[0]["m"]) or {})), status=f"geração {gen}")
            if gen == 1 or gen % 5 == 0: self.log(f"geração {gen}: melhor pontuação {elite[0]['s']:.3f} (US${elite[0]['m']['daily']:.2f}/dia, queda {elite[0]['m']['dd']:.1f}%, PF {elite[0]['m']['pf']:.2f}) · testados {self.st['evals']}")
            if gen - last_pipe >= 6:
                last_pipe = gen
                if self.validate_round(elite): break
        self.validate_round(elite, final=True)

    def validate_round(self, elite, final=False):
        """roda o funil completo nos melhores ainda nao validados; devolve True se bateu a meta final"""
        c = self.cfg; cnt = 0
        for e in elite[:12]:
            if self.stop or cnt >= (6 if final else 3): break
            sg = sig(e["m"])
            if e["key"] in self.piped or sg in self.piped or e["s"] <= 0: continue
            self.piped.add(e["key"]); self.piped.add(sg); cnt += 1
            self.log(f"validando candidato (US${e['m']['daily']:.2f}/dia na busca)…")
            r = self.pipeline(e["par"], e["m"], f"c{len(self.piped) // 2 + 1}"); self.allres.append(r)
            with self.lock: self.st["cands"] = (self.st["cands"] + [dict(tag=r["tag"], verdict=r["verdict"], stopped=r["stopped"], est=round(r["est"], 3), stages=r["stages"], tv=r["tv"], hold=r["hold"])])[-30:]
            if r["robust"]:
                self.results.append(r)
                self.log(f"✔ candidato {r['tag']} passou ROBUSTEZ+HOLDOUT: estimativa US${r['est']:.2f}/dia · {r['verdict']}")
                if r["verdict"] == "APROVADO":
                    dl = self.cfg["min_days"]; nd = round(min(0.95, max(dl + 0.10, math.floor((r["tv"]["dpos"] + 1e-9) / 0.10) * 0.10 + 0.10)), 2); self.cfg["min_days"] = nd; self.st["days_level"] = nd
                    self.log(f"NÍVEL DE DIAS POSITIVOS SUBIU: {dl * 100:.0f}% → {nd * 100:.0f}% (por mês)")
                    lvl = self.st["level"]; new = min(c["goal"], round(max(lvl * 1.7, r["est"] * 1.3), 2)); self.st["level"] = new
                    self.log(f"NÍVEL DA META SUBIU: US${lvl} → US${new}/dia (meta final US${c['goal']})")
                    if r["est"] >= c["goal"]: self.log("META FINAL ATINGIDA"); return True
            else: self.log(f"✘ candidato {r['tag']} {r['verdict']} — falhou: " + "; ".join(r["fails"])[:240])
        return False

    # ---- fluxo
    def run(self):
        try:
            self.t0 = time.time(); c = self.cfg; P = self.periods(); self.results = []; self.allres = []
            if self.par.get("InpUseDeepSeek") or self.par.get("InpUseChatGPT"): self.st["warn"].append("O .set liga as IAs (DeepSeek/ChatGPT): elas NÃO são simuladas. O emulador trata o robô como 'sem IA'.")
            from concurrent.futures import ProcessPoolExecutor
            if c["cores"] > 0: self.pool = ProcessPoolExecutor(max_workers=int(c["cores"]), initializer=_winit)
            self.st["status"] = "avaliando o robô original"; self.log("avaliando o robô original (como você usa hoje)…")
            b0 = self.runs([(self.par, *P["DEV"], 0.0, True), (self.par, *P["HOLD"], 0.0, False)]); b = [b0[0], None, b0[0], b0[1]]
            self.base_m = dict(tv=b[0], dev=b[2], hold=b[3]); self.st["baseline"] = {k: self.summ(v) for k, v in self.base_m.items()}
            bd = b[2]["daily"] * c["haircut"] if b[2].get("ok") else 0.0; self.st["level"] = round(min(c["goal"], max(0.5, bd * 1.5 if bd > 0 else 0.5)), 2)
            self.log(f"original: US${b[2]['daily']:+.2f}/dia no período todo · queda {b[2]['dd']:.1f}% · PF {b[2]['pf']:.2f} · {b[2]['n']} ops" + (" · QUEBROU a banca" if b[2]["ruined"] else ""))
            self.st["status"] = "procurando melhorias"; self.search()
            self.finish()
        except Exception as e:
            import traceback; self.log("ERRO: " + repr(e)); self.st["status"] = "erro: " + repr(e); self.logf(traceback.format_exc())
        finally:
            self.st["done"] = True
            if self.pool:
                try: self.pool.shutdown(wait=False, cancel_futures=True)
                except Exception: pass

    def finish(self):
        c = self.cfg; self.st["status"] = "gerando arquivos"; res = sorted(self.results, key=lambda r: -r["est"]); var = []
        appr = [r for r in res if r["verdict"] == "APROVADO"]; rob = [r for r in res if r["robust"]]
        def far(r, chosen): return all(sum(1 for k in self.space if r["par"][k] != x["par"][k]) >= 4 for x in chosen)
        chosen = []
        for pool_ in (appr, rob):
            for r in pool_:
                if len(chosen) >= 3: break
                if r not in chosen and far(r, chosen): chosen.append(r)
        label = "aprovado" if appr else ("robusto-abaixo-da-meta" if chosen else "")
        if not chosen:      # nada passou no funil: entrega o candidato que foi mais longe (mais etapas, depois melhor estimativa), marcado como NAO APROVADO, se for melhor que o original
            cand = [r for r in self.allres if r["dev"] and r["dev"]["net"] > 0]
            if cand:
                r = max(cand, key=lambda r: (sum(1 for s in r["stages"] if s[1]), r["est"])); r["verdict"] = "NÃO APROVADO: " + (r["stopped"] or "?"); chosen = [r]; label = "nao-aprovado"
        for n, r in enumerate(chosen, 1):
            vid = f"V{n}"; r["vid"] = vid; self.zips[vid] = self.build_zip(r, vid)
            var.append(dict(vid=vid, verdict=r["verdict"], est=round(r["est"], 3), dev=r["dev"], hold=r["hold"], tv=r["tv"], changes=self.changes(r["par"])[:14]))
        if chosen:
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
                for vid, b in self.zips.items(): z.writestr(f"{self.name}_APRIMORADO_{vid}.zip", b)
            self.zips["todos"] = bio.getvalue()
        os.makedirs(OUT, exist_ok=True); stamp = time.strftime("%Y%m%d-%H%M%S")
        for vid, b in self.zips.items():
            try: open(os.path.join(OUT, f"{self.name}_{stamp}_{vid}.zip"), "wb").write(b)
            except Exception: pass
        with self.lock:
            self.st["variants"] = var; self.st["zips"] = {k: len(v) for k, v in self.zips.items()}
            self.st["verdict"] = ({"aprovado": "APROVADO: robô aprimorado passou em todas as etapas do nível atual da meta.", "robusto-abaixo-da-meta": "Melhorou e ficou robusto, mas abaixo da meta diária.",
                                   "nao-aprovado": "Melhor encontrado, mas NÃO passou no funil: use só como ponto de partida.", "": "Nenhuma melhoria encontrada que valha a pena."})[label]
            self.st["status"] = "concluído"
        self.log("concluído: " + self.st["verdict"])
        try:
            if self.zips and os.environ.get("TELEGRAM_BOT_TOKEN"):
                import telegram_notify; k = "V1" if "V1" in self.zips else None
                if k: telegram_notify.send(f"🔧 Robô aprimorado: {self.name}\n{self.st['verdict']}\nEstimativa conservadora: US${chosen[0]['est']:.2f}/dia", zip_data=(f"{self.name}_APRIMORADO_V1.zip", self.zips[k]))
        except Exception as e: self.log(f"telegram: {e!r}")

    # ---- saidas
    def changes(self, par):
        out = []
        for k in self.space:
            a, b = self.par.get(k), par.get(k)
            if k == "InpCandleTimeframe": a = mc.tf_minutes(a);
            if a != b and not (isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and abs(float(a) - float(b)) < 1e-9): out.append((k, a, b))
        return out

    def patch_mq5(self, par):
        def sub(m):
            k = m.group(4)
            if k not in self.space or k not in par: return m.group(0)
            v = par[k]
            if k == "InpCandleTimeframe": v = mc.TF_ENUM[int(v)][0]
            else: v = fmt(v)
            return m.group(1) + m.group(2) + m.group(3) + k + m.group(5) + v + m.group(7) + m.group(8)
        out = []
        for ln in self.mq5.splitlines(True):
            body = ln.rstrip("\r\n"); eol = ln[len(body):]; out.append((mc.INPUT_RE.sub(sub, body) if mc.INPUT_RE.match(body) else body) + eol)
        return "".join(out)

    def patch_set(self, par):
        done = set(); out = []
        for ln in self.setx.splitlines():
            s = ln.strip()
            if s and s[0] not in ";#" and "=" in s:
                k, rest = s.split("=", 1)
                if k in self.space and k in par:
                    parts = rest.split("||"); v = par[k]; parts[0] = str(mc.TF_ENUM[int(v)][1]) if k == "InpCandleTimeframe" else fmt(v); done.add(k); ln = k + "=" + "||".join(parts)
                else: done.add(k)
            out.append(ln)
        for k in self.space:
            if k not in done and k in par: out.append(f"{k}=" + (str(mc.TF_ENUM[int(par[k])][1]) if k == "InpCandleTimeframe" else fmt(par[k])))
        return "\r\n".join(out) + "\r\n"

    def build_zip(self, r, vid):
        c = self.cfg; nm = f"{self.name}_APRIMORADO_{vid}"; ch = self.changes(r["par"]); bm = self.base_m; L = []
        def line(t, m): return f"  {t:<26} lucro US${m['net']:+9.2f} · US${m['daily']:+6.2f}/dia ({m['daily_pct']:+.3f}%/dia) · PF {m['pf']:.2f} · queda {m['dd']:.1f}% · meses+ {m['mpos'] * 100:.0f}% · dias+ {m['dpos'] * 100:.0f}% · {m['n']} ops · lote médio {m['lot_avg']:.3f}"
        L += [f"ROBÔ APRIMORADO: {self.name} — variante {vid}", "=" * 78, f"Gerado em {time.strftime('%Y-%m-%d %H:%M')} · símbolo XAUUSD · banca simulada US${c['bank']:.0f} · parâmetros mudados: {len(ch)}", "",
              f"VEREDITO: {r['verdict']}", f"Estimativa conservadora (resultado do emulador × {c['haircut']}): US${r['est']:.2f}/dia = {r['est'] / c['bank'] * 100:.2f}% da banca por dia.", "",
              "ANTES (suas configurações) x DEPOIS (esta variante), no emulador:", ""]
        for nome, key, md in (("Desenvolvimento (2022-07 a 2026-04)", "tv", bm["tv"]), ("Holdout (2026-05 a 2026-11, nunca visto na busca)", "hold", bm["hold"])):
            mm = {"tv": r["tv"], "hold": r["hold"]}[key]
            L += [nome, "  ANTES " + line("", md).strip(), "  DEPOIS " + line("", {**mm, "lot_avg": mm.get("lot_max", 0)}).strip().replace("lote médio", "lote máx"), ""]
        L += ["ETAPAS DO FUNIL", ""]
        for s, ok, t in r["stages"]: L.append(f"  {'✔' if ok else '✘'} {s}: {t}")
        L += ["", "O QUE MUDOU (nome · antes → depois)", ""] + [f"  {k}: {fmt(a) if a is not None else '-'} → {fmt(b)}" for k, a, b in ch]
        L += ["", "OBSERVAÇÕES SOBRE O CÓDIGO DO SEU EA (eu NÃO alterei a lógica, só os valores padrão dos inputs)", "",
              " 1. InpAIControlsLotSize=true sem IA ligada: o multiplicador de lote da IA fica 0, então o lote cai para o mínimo (0.01) SEMPRE;",
              "    InpLotSize, crescimento de capital e InpRiskPercent só passam a valer com essa opção desligada (o sistema testou isso).",
              " 2. InpLotPercentOfBalance e 'currentLotSize' só aparecem no painel: não definem o lote das ordens.",
              " 3. A análise de velas só libera COMPRAS (exige maioria de velas de alta): vendas só saem por rompimento ou por sinais baixistas + velas de alta.",
              " 4. 'lastCandleAnalysis' nunca é atualizado: em DetectMarketDirection ele conta como um sinal neutro fantasma (ex.: RSI+MACD+Bollinger = 4 sinais, não 3).",
              " 5. Break-even, trailing e grid só tratam COMPRAS (usam bid - preço de abertura); vendas ficam só com SL/TP fixos.",
              " 6. No .set, InpCandleTimeframe=0 significa 'timeframe do gráfico'; o código usa M15 de padrão. Nesta variante o timeframe ficou FIXO no valor acima (sem ambiguidade).",
              " 7. InpMaxDrawdown mede a queda a partir do pico DO DIA (não do saldo).", " 8. As posições parciais comparam lucro em US$ com InpTakeProfit×0.6 (que está em pontos).", "",
              "COMO VALIDAR NO MT5 (faça antes de qualquer conta real)", "",
              f"  1. Copie Experts/{nm}.mq5 para MQL5/Experts, compile (o EA inclui JAson.mqh: precisa estar em MQL5/Include).",
              f"  2. Strategy Tester → XAUUSD, o timeframe escolhido no relatório, modelo 'Cada tick com base em ticks reais', depósito US${c['bank']:.0f}, alavancagem da sua conta,",
              f"     Inputs → Load → {nm}.set (ou {nm}_utf8.set).", "  3. Rode primeiro o ROBÔ ORIGINAL com o seu .set no mesmo período e compare com a linha ANTES: se o MT5 divergir muito do emulador, me envie os dois relatórios que eu calibro.",
              "  4. Compare também com curva_emulador.csv (saldo no fim de cada dia).", "",
              "AVISOS HONESTOS", "  • O emulador usa velas M5 do HFM, não ticks: SL e TP na mesma barra contam como SL; a IA não é simulada; margem/stop-out não são simulados.",
              "  • Passar no funil reduz o risco de sobreajuste, mas NÃO garante lucro futuro. Use conta demo primeiro.", "  • Meta diária é alvo da busca, não promessa: com banca de US$1.000 o realista costuma ser bem abaixo de US$30/dia."]
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"Experts/{nm}.mq5", b"\xef\xbb\xbf" + self.patch_mq5(r["par"]).encode("utf-8")); st = self.patch_set(r["par"]); z.writestr(f"{nm}.set", b"\xff\xfe" + st.encode("utf-16-le")); z.writestr(f"{nm}_utf8.set", st)
            z.writestr("RELATORIO.txt", "\n".join(L)); z.writestr("LEIA-ME.txt", f"Variante {vid} do seu robô {self.name}. Leia RELATORIO.txt. Só os valores dos inputs mudaram; a lógica do .mq5 é a original.\n")
            if r.get("eq_day") is not None:
                days = (np.datetime64("1970-01-01") + r["day_ids"].astype("timedelta64[D]")).astype(str)
                z.writestr("curva_emulador.csv", "dia,saldo\n" + "\n".join(f"{d},{v:.2f}" for d, v in zip(days, r["eq_day"])))
            z.writestr("mudancas.json", json.dumps([dict(param=k, antes=a, depois=b) for k, a, b in ch], ensure_ascii=False, indent=1, default=str))
        return bio.getvalue()

    def start(self):
        self.th = threading.Thread(target=self.run, daemon=True); self.th.start()

    def view(self):
        with self.lock:
            s = dict(self.st); s["elapsed"] = int(time.time() - self.t0) if not s["done"] and self.t0 else s["elapsed"]; return s
