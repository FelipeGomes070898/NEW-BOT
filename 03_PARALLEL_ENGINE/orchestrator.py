"""Pipeline completo: gerar -> triagem in-sample (paralelo) -> evoluir -> validar em janelas futuras ->
robustez/custos -> COFRE (uma vez) -> Monte Carlo -> ranking por regras -> relatorios -> EA MQL5.
Retomavel: tudo e gravado no SQLite a medida que sai."""
import csv
import json
import os
import time
import numpy as np
import bootstrap  # noqa
import tick_store
import cost_model
import execution_simulator as sim
import worker_pool
import cpu_manager
import task_scheduler as ts
import strategy_spec as ss
import strategy_generator as sg
import strategy_evolution as se
import strategy_analyzer as sa
import walk_forward as wf
import monte_carlo as mc
import robustness as rb
import scoring
import ranking
import ea_generator
import live_monitor
import ai_duo as ai_mod
import bar_store
import metrics as met_mod
import notifier


def _log_default(*a):
    print(*a, flush=True)


def _prescreen_setup(root, sym, cfg, ds, per, log, base=None, enabled=True):
    """Pre-triagem em barras M1 reais da HFM, SO no periodo ANTERIOR ao in-sample dos ticks (sem vazar nada para
    validacao/cofre). Retorna (BarContext, params) ou None."""
    pcfg = cfg["settings"].get("prescreen", {})
    if not enabled or not pcfg.get("enabled", True):
        return None
    if base is None:
        if "hfm_m1" not in bar_store.available(root, sym):
            return None
        base = bar_store.BaseBars.load(root, sym, "hfm_m1", cfg["market"]["digits"])
    end = int(per["IS"][0]) - int(pcfg.get("gap_days", 2)) * 86_400_000
    b = base.slice_ms(int(base.t[0]), end)
    ctx = sim.BarContext(b)
    if ctx.days < int(pcfg.get("min_days", 120)):
        log(f"pre-triagem M1 desligada: so {ctx.days} dias de historico antes do in-sample (minimo {pcfg.get('min_days', 120)})")
        return None
    log(f"pre-triagem M1: {ctx.days} dias reais da HFM anteriores ao in-sample")
    return ctx, pcfg


def run_pipeline(root, run_id, cfg, source=None, ds=None, n_workers=None, log=_log_default,
                 test_mode=False, overrides=None, monitor=None, period=None, quick=False, ai_duo=None,
                 prescreen=True, prescreen_base=None):
    settings, market, risk = cfg["settings"], cfg["market"], cfg["risk"]
    sc = dict(settings["search"])
    sc.update(overrides or {})
    sym = settings["symbol"]
    if ds is None:
        if source in bar_store.BAR_PROVENANCE:
            ds = bar_store.BaseBars.load(root, sym, source, cfg["market"]["digits"])
        else:
            ds = tick_store.TickDataset.load(root, sym, source)
    bar_mode = hasattr(ds, "bo")
    if period:
        ds = ds.slice_ms(int(period[0]), int(period[1]))
        if len(ds.t) == 0:
            raise ValueError("nenhum tick no periodo escolhido")
    local = bool(test_mode or quick or bar_mode)      # velas = PRELIMINAR: cofre/relatorios ficam na execucao, nenhum EA exportado
    prov = str(ds.meta.get("provenance", "")).lower()
    if prov in tick_store.FORBIDDEN_PROVENANCE and not test_mode:
        raise tick_store.FakeDataError("dados simulados nao sao aceitos")
    run_dir = os.path.join(root, "09_RUNS", run_id)
    os.makedirs(run_dir, exist_ok=True)
    store = ts.ResultStore(run_dir)
    vault_path = os.path.join(run_dir if local else os.path.join(root, "09_RUNS"),
                              f"vault_log_{sym}_{source or 'test'}.json")
    vault = wf.Vault(vault_path)

    costs = cost_model.from_config(market, risk)
    res = cpu_manager.plan_workers(settings["parallel"], cpu_manager.detect_resources())
    nw = n_workers or res["workers"]
    pc = settings["periods"]
    per = wf.make_periods(int(ds.t[0]), int(ds.t[-1]), pc["holdout_months"], pc["in_sample_frac"],
                          pc["validation_folds"], pc["embargo_days"])
    fold_names = [k for k in per if k.startswith("F")]
    log(f"recursos: {res} | workers={nw}")
    ctxs = {k: sim.make_context(ds.slice_ms(*per[k])) for k in ["IS"] + fold_names}
    for k, c in ctxs.items():
        log(f"  {k}: {c.days} dias, {len(c.t):,} {'velas' if bar_mode else 'ticks'}")
    pre = None if bar_mode else _prescreen_setup(root, sym, cfg, ds, per, log, prescreen_base, prescreen)
    all_ctx = dict(ctxs)
    if pre:
        all_ctx["PRE"] = pre[0]
    worker_pool.setup(all_ctx, costs)
    mon = monitor or live_monitor.LiveMonitor(os.path.join(run_dir, "live"), run_id, test_mode=test_mode)
    mon.s["info"].update(resources=res, source=source or "teste", provenance=prov, resolution="velas" if bar_mode else "ticks",
                         slices={k: f"{c.days} dias, {len(c.t):,} {'velas' if bar_mode else 'ticks'}" for k, c in ctxs.items()})
    mon.s["info"]["warnings"] = [w for w in cfg.get("warnings", [])] + ["swap/rollover NAO modelado"]
    mon.flush(True)
    if ai_duo:
        ai_duo.attach(mon, run_dir)
        mon.s["info"]["warnings"].append("IAs (Claude + Gemini) so propoem e revisam com dados in-sample; aprovacao e por regras estatisticas")

    warnings = list(cfg.get("warnings", []))
    warnings.append("swap/rollover NAO modelado; compare com o Strategy Tester do MT5 antes de operar")
    if test_mode:
        warnings.append("EXECUCAO DE TESTE com dados nao reais: resultados sem validade")
    if bar_mode:
        warnings.append("RESOLUCAO DE VELA (M1/1s): resultado PRELIMINAR com regra pessimista (SL antes do TP na mesma vela); "
                        "nao ve a ordem real dos ticks e o sistema antigo superestimou o lucro ~5x em velas. Nenhum EA e exportado: "
                        "confirme os finalistas nos ticks (HFM/Dukascopy) antes de qualquer decisao")
        if ds.meta.get("mixed_sources"):
            warnings.append("historico mistura HFM e extensao Dukascopy (brokers diferentes em periodos diferentes): confira o spread")
    if quick:
        warnings.append("MODO RAPIDO: o cofre NAO e registrado globalmente; use so para testar o funcionamento, nao para aprovar robos")
    ts.write_manifest(run_dir, {"run_id": run_id, "source": source, "provenance": prov, "periods": per,
                                "resources": res, "search": sc, "costs": costs.__dict__, "warnings": warnings,
                                "started": time.strftime("%Y-%m-%d %H:%M:%S")})

    # ---------- Fase 1: geracao e evolucao (fitness SOMENTE in-sample) ----------
    seed = int(settings["random_seed"])
    min_tr = int(sc["min_trades_screen"])
    for gen in range(int(sc["generations"])):
        is_rows = store.get_phase("IS")
        prior = {h for h, (gd, m) in is_rows.items() if gd["meta"].get("gen", -1) < gen}
        if pre:
            prior |= store.done("PRE")      # o que ja foi reprovado na pre-triagem nao volta a ser gerado
        if gen == 0:
            pop = sg.generate_population(int(sc["population"]), seed)
        else:
            scored = [(ss.Genome.from_dict(gd), scoring.fitness(m, min_tr)) for h, (gd, m) in is_rows.items()
                      if gd["meta"].get("gen", -1) < gen]
            scored = [(g, f) for g, f in scored if f is not None]
            pop = se.next_generation(scored, int(sc["population"]), seed + gen, prior,
                                     sc["elite_frac"], sc["mutation_rate"])
        if ai_duo and ai_duo.ais:
            have = {g.hash() for g in pop}
            brief = ai_mod.build_briefing({h: (gd, m) for h, (gd, m) in is_rows.items()
                                           if gd["meta"].get("gen", -1) < gen})
            extra = [g for g in ai_duo.propose(gen, brief, prior | have) if g.hash() not in have]
            pop = pop + extra
        for g in pop:
            g.meta["gen"] = gen
        if pre:   # pre-triagem: descarta o que perde claramente no historico M1 anterior (barato; nunca aprova)
            pdone = store.done("PRE")
            pend_pre = [(g.to_dict(), "PRE", None, False) for g in pop if g.hash() not in pdone]
            if pend_pre:
                mon.phase("Pre-triagem em velas M1 reais da HFM (historico anterior)", total=len(pend_pre), gen=gen,
                          gen_total=int(sc["generations"]), detail=f"geracao {gen + 1}")
                pmap = {ss.Genome.from_dict(t[0]).hash(): t[0] for t in pend_pre}
                for h, _, m in worker_pool.run_parallel(pend_pre, nw, int(settings["parallel"]["chunk_size"])):
                    mon.check_stop()
                    store.put(h, "PRE", pmap[h], m)
                store.commit()
            prows = store.get_phase("PRE")
            keep = lambda m: (m.get("n_trades", 0) >= int(pre[1].get("min_trades", 30)) and m.get("net", 0) > 0
                              and m.get("pf", 0) >= float(pre[1].get("min_pf", 1.0)) and not m.get("ruined"))
            n0 = len(pop)
            pop = [g for g in pop if g.hash() in prows and keep(prows[g.hash()][1])]
            log(f"  pre-triagem M1: {len(pop)} de {n0} seguem para o teste em ticks")
            mon.event("pre-triagem", f"geracao {gen + 1}: {len(pop)} de {n0} passaram na pre-triagem M1")
        done = store.done("IS")
        pending = [g for g in pop if g.hash() not in done]
        gmap = {g.hash(): g.to_dict() for g in pending}
        log(f"geracao {gen}: {len(pop)} genomas ({len(pending)} pendentes)")
        mon.phase(f"Gerando e testando robos (in-sample)", total=len(pending), gen=gen, gen_total=int(sc["generations"]),
                  detail=f"geracao {gen + 1}: {len(pop)} genomas")
        t0 = time.time()
        for i, (h, _, m) in enumerate(worker_pool.run_parallel([(g.to_dict(), "IS", None, False) for g in pending],
                                                               nw, int(settings["parallel"]["chunk_size"]))):
            mon.check_stop()
            store.put(h, "IS", gmap[h], m)
            mon.robot(gmap[h], m, scoring.fitness(m, min_tr))
            if (i + 1) % 500 == 0:
                log(f"  {i + 1}/{len(pending)}  {(i + 1) / (time.time() - t0):.1f} estrategias/s")
        store.commit()

    is_rows = store.get_phase("IS")
    scored = [(h, gd, m, scoring.fitness(m, min_tr)) for h, (gd, m) in is_rows.items()]
    scored = sorted([x for x in scored if x[3] is not None], key=lambda x: -x[3])
    n_tested = len(is_rows)
    log(f"in-sample: {n_tested} testadas, {len(scored)} passaram na triagem")
    mon.counts(tested=n_tested, passed_screen=len(scored))
    if ai_duo:
        ai_duo.note_screen_results({h for h, _, _, _ in scored})
    mon.event("triagem", f"{len(scored)} de {n_tested} passaram na triagem in-sample")

    # ---------- Fase 2: validacao em janelas posteriores (parametros fixos) ----------
    top = scored[: int(sc["top_k_validation"])]
    mon.phase("Validacao em janelas futuras", total=len(top) * len(fold_names))
    for fn in fold_names:
        done = store.done(fn)
        pend = [(gd, fn, None, True) for h, gd, m, f in top if h not in done]
        gmap = {h: gd for h, gd, m, f in top}
        for h, _, m in worker_pool.run_parallel(pend, nw, 4):
            mon.check_stop()
            store.put(h, fn, gmap[h], m)
            mon.tick()
        store.commit()
    cands = []
    for h, gd, m_is, fit in top:
        folds = [store.get(h, fn)[1] for fn in fold_names]
        pos = sum(1 for f in folds if f["n_trades"] >= 10 and f["net"] > 0)
        pooled = scoring.pooled_stats([f.get("R") for f in folds])
        if sum(f["net"] for f in folds) > 0 and pos / len(folds) >= 0.5:
            cands.append({"h": h, "genome": gd, "is": m_is, "folds": folds, "val": pooled, "fit": fit})
    cands.sort(key=lambda c: -c["val"]["tstat"])
    log(f"validacao: {len(cands)} sobreviveram de {len(top)}")
    mon.validated([{"hash": c["h"], "family": c["genome"]["family"], "tf": c["genome"]["tf"],
                    "t": round(c["val"]["tstat"], 2), "n": c["val"]["n"],
                    "pos": sum(1 for f in c["folds"] if f["n_trades"] >= 10 and f["net"] > 0),
                    "net": round(sum(f["net"] for f in c["folds"]), 1)} for c in cands])
    mon.event("validacao", f"{len(cands)} de {len(top)} sobreviveram as janelas futuras")

    # ---------- Fase 3: custos e vizinhanca ----------
    ctx_nb = {"IS": ctxs["IS"]}
    pool_ctx = {k: ctxs[k] for k in fold_names}
    kept = []
    mon.phase("Custos estressados e vizinhanca de parametros", total=len(cands[: int(sc["top_k_vault"]) * 3]))
    for c in cands[: int(sc["top_k_vault"]) * 3]:
        mon.check_stop()
        mon.tick()
        g = ss.Genome.from_dict(c["genome"])
        c["stress"] = rb.cost_stress(g, pool_ctx, costs, risk["stress"])
        if not c["stress"]["passes"]:
            continue
        c["plateau"] = rb.neighbor_plateau(g, ctx_nb, costs, max_n=10)
        kept.append(c)
    finalists = kept[: int(sc["top_k_vault"])]
    log(f"finalistas para o cofre: {len(finalists)}")

    # ---------- Fase 4: COFRE (uma vez por estrategia) ----------
    mon.phase("COFRE: teste final de uso unico + Monte Carlo", total=len(finalists))
    vctx = sim.make_context(ds.slice_ms(*per["VAULT"]))
    log(f"  VAULT: {vctx.days} dias, {len(vctx.t):,} {'velas' if bar_mode else 'ticks'}")
    results, skipped_contam = [], []
    for c in finalists:
        mon.check_stop()
        h = c["h"]
        g = ss.Genome.from_dict(c["genome"])
        stored = store.get(h, "VAULT")
        if stored is None:
            if vault.used(h, per["VAULT"]):
                skipped_contam.append(h)   # ja consumiu o cofre em outra execucao sem resultado guardado
                continue
            vault.consume([h], per["VAULT"])
            vm = sim.simulate(g, vctx, costs)
            store.put(h, "VAULT", c["genome"], vm)
            store.commit()
        else:
            vm = stored[1]
        c["vault"] = vm
        Rpool = [r for f in c["folds"] for r in (f.get("R") or [])] + list(vm.get("R") or [])
        c["mc"] = mc.monte_carlo(Rpool, costs.risk_pct, costs.equity0, risk["ruin_equity_frac"],
                                 int(cfg["settings"]["monte_carlo"]["n_sims"]), seed=seed)
        c["vault_t"] = scoring.pooled_stats([vm.get("R")])["tstat"]
        results.append(c)
        mon.tick()

    # ---------- Fase 5: ranking por regras + relatorios ----------
    perf = os.path.join(run_dir, "reports_TEST" if test_mode else ("reports_PRELIM" if bar_mode and not quick else "reports_QUICK")) if local else os.path.join(root, "08_REPORTS", "performance")
    rej = os.path.join(run_dir, "reports_TEST_rejected" if test_mode else ("reports_PRELIM_rejected" if bar_mode and not quick else "reports_QUICK_rejected")) if local else os.path.join(root, "08_REPORTS", "rejected_strategies")
    os.makedirs(perf, exist_ok=True)
    os.makedirs(rej, exist_ok=True)
    rows = []
    for c in results:
        tier, why = ranking.classify(c, risk, max(vault.n_trials, 1))
        if bar_mode and tier in ("A", "B"):
            tier, why = "C", list(why) + ["limitada a faixa C: resolucao de vela e preliminar (confirme em ticks)"]
        g = ss.Genome.from_dict(c["genome"])
        rec = {"hash": c["h"], "tier": tier, "reasons": why, "describe": g.describe(), "genome": c["genome"],
               "diagnosis": sa.diagnose(c["vault"]), "is": _slim(c["is"]), "folds": [_slim(f) for f in c["folds"]],
               "vault": _slim(c["vault"]), "mc": c["mc"], "stress": c["stress"], "plateau": c["plateau"],
               "quality": met_mod.quality_report(sim.simulate(g, vctx, costs, with_trades=True).get("_trades", {"pnl": []}), vctx.t),
               "vault_t": c["vault_t"], "daily_goal_usd": risk["daily_goal_usd"], "warnings": warnings,
               "data_source": source, "provenance": prov, "n_screened": n_tested}
        out_dir = perf if tier != "REPROVADA" else rej
        with open(os.path.join(out_dir, f"{tier}_{c['h']}.json"), "w") as f:
            json.dump(rec, f, indent=1, default=str)
        with open(os.path.join(out_dir, f"{tier}_{c['h']}.md"), "w", encoding="utf-8") as f:
            f.write(_markdown(rec))
        ea_path = None
        if tier in ("A", "B") and not local:
            ea_path = ea_generator.write_ea(g, market, risk, os.path.join(root, "07_MQL5", "APPROVED_EAS"), tier)
        mon.finalist({"tier": tier, "hash": c["h"], "family": g.family, "n": c["vault"]["n_trades"],
                      "pf": round(c["vault"]["pf"], 2), "net": round(c["vault"]["net"], 1), "t": round(c["vault_t"], 2),
                      "dd95": round(c["mc"].get("dd_p95_pct", 0), 1) if c["mc"].get("ok") else None,
                      "ruin": f"{c['mc'].get('ruin_prob', 0):.1%}" if c["mc"].get("ok") else None,
                      "daily": round(c["vault"]["mean_daily"], 2), "why": "; ".join(why)})
        rows.append({"tier": tier, "hash": c["h"], "family": g.family, "tf": g.tf, "vault_net": c["vault"]["net"],
                     "vault_pf": c["vault"]["pf"], "vault_trades": c["vault"]["n_trades"],
                     "vault_t": round(c["vault_t"], 2), "mc_dd95": c["mc"].get("dd_p95_pct"),
                     "ruin": c["mc"].get("ruin_prob"), "mean_daily": c["vault"]["mean_daily"], "ea": ea_path})
    rows.sort(key=lambda r: ("ABC".find(r["tier"]) if r["tier"] in "ABC" else 9, -r["vault_t"]))
    if ai_duo and ai_duo.ais and rows:
        mon.phase("Parecer das IAs sobre os finalistas (somente relatorio)")
        fin = [{"hash": r["hash"], "faixa": r["tier"], "familia": r["family"], "tf": r["tf"], "ops_cofre": r["vault_trades"],
                "pf_cofre": round(r["vault_pf"], 2), "liquido_cofre_usd": round(r["vault_net"], 1),
                "t_cofre": r["vault_t"], "dd95_mc_pct": r["mc_dd95"], "prob_ruina": r["ruin"]} for r in rows]
        op = ai_duo.opinion(fin, perf, run_id)
        if op:
            mon.event("ia", "parecer das IAs salvo em " + os.path.basename(op))
    csv_path = os.path.join(perf, f"ranking_{run_id}.csv")
    if rows:
        with open(csv_path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    summary = {"tested_in_sample": n_tested, "passed_screen": len(scored), "survived_validation": len(cands),
               "finalists": len(finalists), "vault_contaminated_skipped": skipped_contam,
               "tiers": {t: sum(1 for r in rows if r["tier"] == t) for t in ("A", "B", "C", "REPROVADA")},
               "vault_trials_total": vault.n_trials, "ranking_csv": csv_path if rows else None}
    with open(os.path.join(run_dir, "run_summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    log(json.dumps(summary, indent=1))
    mon.finish(summary)
    if cfg["settings"].get("notify", {}).get("enabled", True) and notifier.configured():
        ok, info = notifier.send(notifier.run_summary_text(run_id, summary, rows, source, quick))
        log(f"Telegram: {'enviado' if ok else 'falhou: ' + info}")
    return {"summary": summary, "ranking": rows, "run_dir": run_dir}


def _slim(m):
    return {k: v for k, v in m.items() if k != "R"}


def _markdown(r):
    v, g = r["vault"], r["genome"]
    lo, hi = r["daily_goal_usd"]
    L = [f"# Estrategia {r['hash']} - Faixa {r['tier']}", "", r["describe"], "",
         "## Resultado no COFRE (periodo nunca usado na selecao)",
         f"- Operacoes: {v['n_trades']} | Liquido: US$ {v['net']:.2f} | PF: {v['pf']:.2f} | Acerto: {v['win_rate']:.1%}",
         f"- Drawdown max: {v['max_dd_pct']:.1f}% | t-stat(R): {r['vault_t']:.2f}",
         f"- Lucro medio por dia: US$ {v['mean_daily']:.2f} | mediana: US$ {v['median_daily']:.2f} | "
         f"dias +/-: {v['pos_days']}/{v['neg_days']} | pior dia: US$ {v['worst_day']:.2f}",
         f"- Meta de pesquisa US$ {lo}-{hi}/dia (indicador, nao obrigacao)", "",
         "## Monte Carlo (fora da amostra)", f"- {json.dumps(r['mc'])}", "",
         "## Estabilidade no cofre", f"- {r.get('quality', {}).get('txt', 'n/d')}", "",
         "## Estresse de custos / vizinhanca", f"- {json.dumps(r['stress'])}", f"- {json.dumps(r['plateau'])}", "",
         "## Diagnostico automatico", *[f"- {d}" for d in r["diagnosis"]], "",
         "## Motivo da classificacao", *[f"- {x}" for x in r["reasons"]], "",
         "## Avisos", *[f"- {w}" for w in r["warnings"]], "",
         f"Fonte de dados: {r['data_source']} ({r['provenance']}). "
         "**Nao esta aprovada para operar** ate passar no Strategy Tester do MT5 com ticks reais da HFM."]
    return "\n".join(L)
