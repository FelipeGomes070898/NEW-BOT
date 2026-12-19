"""FÁBRICA DE REGRAS DE VELAS (IQ Option, 1 min): gera e testa MILHARES/MILHÕES de regras e só deixa passar as que resistem a 5 filtros.
Regra = combinação de 1 a 4 condições de ângulos diferentes. Ex.: "últimas velas ALTA,BAIXA,ALTA + RSI14 baixo + sessão Londres => COMPRA".
Funil: 1) TREINO (acerto acima do equilíbrio, com significância forte)  2) VALIDAÇÃO (continua acima do equilíbrio)
       3) ESTABILIDADE (acima do equilíbrio em vários pedaços do tempo)  4) HOLDOUT (visto só no fim)  +  CONTROLE (cor embaralhada = só sorte)."""
import os, sys, json, math, time, random
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import velas_feat as VF

W = {}      # dados compartilhados com os processos (fork)

def pnorm_cauda(z): return 0.5 * math.erfc(z / math.sqrt(2))

def preparar(d, payout, embaralhar=False, semente=0):
    """features + condições (máscaras booleanas) + alvo; retorna dict"""
    X, G, cor = VF.features(d); ok = VF.mascara_valida(d, X); n = len(d)
    nxt = cor.shift(-1).to_numpy(); tmin = d["datetime"].to_numpy("datetime64[m]").astype(np.int64)
    cont = np.zeros(n, bool); cont[:-1] = (tmin[1:] - tmin[:-1]) <= 5
    doji = np.zeros(n, bool); doji[:-1] = (d["close"].to_numpy()[1:] == d["open"].to_numpy()[1:])
    val = ok & cont & ~np.isnan(nxt) & ~doji; up = (np.nan_to_num(nxt) > 0.5) & val
    if embaralhar:
        rg = np.random.default_rng(semente); ix = np.where(val)[0]; u = up.copy(); u[ix] = rg.permutation(up[ix]); up = u
    a, b = int(n * 0.6), int(n * 0.8)
    conds = []; masks = []; grupo_de = {c: g for g, cs in G.items() for c in cs}
    for f in X.columns:
        x = X[f].to_numpy(); xt = x[:a][val[:a]]
        if len(xt) == 0: continue
        un = np.unique(xt)
        if len(un) <= 8:
            for v in un: conds.append((f, float(v) - 0.5, float(v) + 0.5)); masks.append((x > v - 0.5) & (x <= v + 0.5) & val)
        else:
            e = np.unique(np.quantile(xt, [0.2, 0.4, 0.6, 0.8]))
            if len(e) < 4: continue
            lim = [-np.inf, *e.tolist(), np.inf]
            for i in range(5): conds.append((f, lim[i], lim[i + 1])); masks.append((x > lim[i]) & (x <= lim[i + 1]) & val)
            conds.append((f, -np.inf, float(e[1]))); masks.append((x <= e[1]) & val); conds.append((f, float(e[2]), np.inf)); masks.append((x > e[2]) & val)
    M = np.stack(masks)                                  # (condições, velas)
    por_feat = {}
    for i, c in enumerate(conds): por_feat.setdefault(c[0], []).append(i)
    return dict(M=M, up=up, val=val, conds=conds, por_feat=por_feat, feats=list(por_feat), grupo=grupo_de, a=a, b=b, n=n, p0=1 / (1 + payout), X=X, G=G)

def _stats(m, up, lo, hi):
    mm = m[lo:hi]; n = int(np.count_nonzero(mm))
    if n == 0: return 0, 0
    return n, int(np.count_nonzero(mm & up[lo:hi]))

def _melhor_lado(n, u):
    return (u, 1) if u * 2 >= n else (n - u, -1)      # (acertos, direção) direção +1 = COMPRA

def _teste(args):
    seed, qtd, min_n, z_min = args
    rg = random.Random(seed); M, up, pf, feats = W["M"], W["up"], W["por_feat"], W["feats"]; a, p0 = W["a"], W["p0"]; achou = []; testadas = 0
    sd = math.sqrt(p0 * (1 - p0))
    for _ in range(qtd):
        k = rg.choices((1, 2, 3, 4), (0.1, 0.3, 0.4, 0.2))[0]; fs = rg.sample(feats, k); ids = tuple(sorted(rg.choice(pf[f]) for f in fs))
        m = M[ids[0]][:a]
        for i in ids[1:]: m = m & M[i][:a]
        n = int(np.count_nonzero(m)); testadas += 1
        if n < min_n: continue
        u = int(np.count_nonzero(m & up[:a])); w, dr = _melhor_lado(n, u)
        z = (w / n - p0) / (sd / math.sqrt(n))
        if z >= z_min: achou.append((ids, dr, n, w, z))
    return testadas, achou

def _regra_txt(conds, ids, dr):
    t = []
    for i in ids:
        f, lo, hi = conds[i]
        if lo == -np.inf: t.append(f"{f} ≤ {hi:.4g}")
        elif hi == np.inf: t.append(f"{f} > {lo:.4g}")
        elif hi - lo == 1.0 and float(lo * 2) % 1 == 0 and abs((lo + hi) / 2 - round((lo + hi) / 2)) < 1e-9: t.append(f"{f} = {int(round((lo + hi) / 2))}")
        else: t.append(f"{f} entre {lo:.4g} e {hi:.4g}")
    return " E ".join(t) + (" ⇒ COMPRA" if dr == 1 else " ⇒ VENDA")

def rodar(csv, payout=0.85, minutos=10, cores=None, saida=None, log=print, prog=None, controle=True):
    """prog: função chamada com dict de progresso (para o painel)"""
    t0 = time.time(); d = VF.carregar_csv(csv); cores = max(1, int(cores or os.cpu_count() or 1)); p0 = 1 / (1 + payout)
    log(f"=== FÁBRICA DE REGRAS DE VELAS | {len(d)} velas | equilíbrio {p0*100:.2f}% | {minutos} min | {cores} núcleo(s) ===")
    out = {}
    for nome, emb in (("REAL", False), ("CONTROLE", True)):
        if emb and not controle: continue
        W.clear(); W.update(preparar(d, payout, emb, 1)); a, b, n = W["a"], W["b"], W["n"]
        log(f"[{nome}] {len(W['conds'])} condições de {len(W['feats'])} indicadores; treino {int(W['val'][:a].sum())} | validação {int(W['val'][a:b].sum())} | holdout {int(W['val'][b:].sum())} velas")
        budget = minutos * 60 * (1.0 if not emb else 0.25); fim = time.time() + budget
        tot = 0; passou1 = {}; lote = 4000; seed = 1000 if not emb else 777000; st = dict(testadas=0, treino=0, validacao=0, estavel=0, holdout=0)
        import multiprocessing as mp; ctx = mp.get_context("fork"); pool = ctx.Pool(cores) if cores > 1 else None
        def uma(args): return _teste(args)
        try:
            while time.time() < fim:
                tarefas = [(seed + i, lote, 300, 3.5) for i in range(cores * 2)]; seed += cores * 2
                res = pool.map(_teste, tarefas) if pool else [uma(t) for t in tarefas]
                for te, ach in res:
                    st["testadas"] += te
                    for ids, dr, n_, w, z in ach: passou1[(ids, dr)] = (n_, w, z)
                st["treino"] = len(passou1)
                if prog: prog(dict(fase=nome, **st, seg=int(time.time() - t0), por_min=int(st["testadas"] / max((time.time() - t0) / 60, 1e-9))))
        finally:
            if pool: pool.close(); pool.join()
        log(f"[{nome}] testadas {st['testadas']:,} regras | passaram no TREINO: {len(passou1)}")
        # 2) validação  3) estabilidade  4) holdout
        M, up = W["M"], W["up"]; cand = []
        for (ids, dr), (n1, w1, z1) in passou1.items():
            m = M[ids[0]]
            for i in ids[1:]: m = m & M[i]
            nv, uv = _stats(m, up, a, b); wv = uv if dr == 1 else nv - uv
            if nv < 100: continue
            zv = (wv / nv - p0) / (math.sqrt(p0 * (1 - p0)) / math.sqrt(nv))
            if zv < 1.64: continue
            # estabilidade: 6 pedaços de treino+validação, acima do equilíbrio em >= 4
            ped = np.linspace(0, b, 7).astype(int); bons = 0; usados = 0
            for j in range(6):
                nj, uj = _stats(m, up, ped[j], ped[j + 1]); wj = uj if dr == 1 else nj - uj
                if nj >= 30: usados += 1; bons += int(wj / nj > p0)
            cand.append(dict(ids=ids, dr=dr, n_tr=n1, tr=w1 / n1, z_tr=z1, n_va=nv, va=wv / nv, z_va=zv, ped_ok=bons, ped_n=usados))
        st["validacao"] = len(cand); est = [c for c in cand if c["ped_n"] >= 4 and c["ped_ok"] >= max(4, c["ped_n"] - 2)]; st["estavel"] = len(est)
        log(f"[{nome}] passaram na VALIDAÇÃO: {len(cand)} | estáveis no tempo: {len(est)}")
        ho = []
        for c in est:
            m = M[c["ids"][0]]
            for i in c["ids"][1:]: m = m & M[i]
            nh, uh = _stats(m, up, b, n); wh = uh if c["dr"] == 1 else nh - uh; c.update(n_ho=nh, ho=(wh / nh if nh else 0.0), w_ho=wh); ho.append(c)
        # holdout agregado: 1 sinal por vela (maioria entre as regras que disparam; precisa >=2 regras concordando)
        agg = None
        if ho:
            voto = np.zeros(n - b, int)
            for c in ho:
                m = M[c["ids"][0]]
                for i in c["ids"][1:]: m = m & M[i]
                voto += m[b:].astype(int) * c["dr"]
            for kmin in (1, 2, 3):
                sel = np.abs(voto) >= kmin; ns = int(sel.sum())
                if ns:
                    ws = int(((voto[sel] > 0) & up[b:][sel]).sum() + ((voto[sel] < 0) & ~up[b:][sel] & W["val"][b:][sel]).sum()); lo, hi = VFwilson(ws, ns)
                    if agg is None or kmin == 1 or ns >= 100: agg = dict(kmin=kmin, n=ns, w=ws, taxa=ws / ns, lo=lo, hi=hi, roi=(ws * payout - (ns - ws)) / ns)
        galeR = None
        if ho and agg:
            import gale_plano as GP
            sel = np.where(np.abs(voto) >= agg["kmin"])[0] + b; drc = np.sign(voto[sel - b]).astype(int); op, cl = d["open"].to_numpy(float), d["close"].to_numpy(float)
            galeR = {"sem gale": GP.simular(op, cl, sel, drc, payout, 0), "1 gale (dobra)": GP.simular(op, cl, sel, drc, payout, 1, "dobra"), "2 gales (dobra 1-2-4)": GP.simular(op, cl, sel, drc, payout, 2, "dobra"), "2 gales (recupera tudo)": GP.simular(op, cl, sel, drc, payout, 2, "recuperar")}
        if galeR:
            for k, v in galeR.items():
                if v.get("ciclos"): log(f"[{nome}] GALE {k}: {v['ciclos']} ciclos, ganhos {v['taxa_ciclo']*100:.1f}%, lucro {v['lucro']:+.1f} (x valor base), maior queda {v['drawdown']:.1f}, pior sequência de ciclos perdidos {v['pior_sequencia_perdidos']}, maior entrada {v['maior_entrada']:.1f}x")
        st["holdout"] = sum(1 for c in ho if c["n_ho"] >= 50 and c["ho"] > p0)
        log(f"[{nome}] no HOLDOUT, regras individuais acima do equilíbrio: {st['holdout']} de {len(ho)}" + (f" | conjunto votando: {agg['n']} operações, acerto {agg['taxa']*100:.2f}% (IC95% {agg['lo']*100:.1f}-{agg['hi']*100:.1f}%)" if agg else ""))
        out[nome] = dict(st=st, regras=ho, agg=agg, gale=galeR, W=dict(conds=W["conds"]), tempo=time.time() - t0)
        if prog: prog(dict(fase=nome + " ok", **st, seg=int(time.time() - t0), por_min=0))
    R = out["REAL"]; ctl = out.get("CONTROLE")
    passou = bool(R["agg"] and R["agg"]["n"] >= 100 and R["agg"]["lo"] > p0)
    por_mi = lambda s: s["estavel"] / max(s["testadas"], 1) * 1e6
    log(f"\nCOMPARAÇÃO: regras estáveis por milhão de testes: REAL {por_mi(R['st']):.1f}" + (f" | CONTROLE (só sorte) {por_mi(ctl['st']):.1f}" if ctl else ""))
    veredito = "HÁ regras acima do equilíbrio no holdout (confirme em demo antes de acreditar)" if passou else "NÃO há vantagem comprovada"
    log(f"VEREDITO: {veredito}.")
    res = dict(veredito=veredito, passou=passou, equilibrio=p0, velas=len(d), testadas=R["st"]["testadas"], funil=R["st"], controle=(ctl["st"] if ctl else None), gale=R.get("gale"), agg=R["agg"], controle_agg=(ctl["agg"] if ctl else None),
               top=[dict(txt=_regra_txt(R["W"]["conds"], c["ids"], c["dr"]), tr=c["tr"], n_tr=c["n_tr"], va=c["va"], n_va=c["n_va"], ho=c["ho"], n_ho=c["n_ho"], ped=f"{c['ped_ok']}/{c['ped_n']}") for c in sorted(R["regras"], key=lambda c: -(c["z_tr"] + c["z_va"]))[:20]], robo=None)
    if saida:
        os.makedirs(saida, exist_ok=True)
        regras = [dict(conds=[dict(f=R["W"]["conds"][i][0], lo=(None if R["W"]["conds"][i][1] == -np.inf else R["W"]["conds"][i][1]), hi=(None if R["W"]["conds"][i][2] == np.inf else R["W"]["conds"][i][2])) for i in c["ids"]], dir=c["dr"], tr=round(c["tr"], 4), va=round(c["va"], 4), ho=round(c["ho"], 4), txt=_regra_txt(R["W"]["conds"], c["ids"], c["dr"])) for c in R["regras"]]
        json.dump(dict(regras=regras, passou=passou, payout=payout), open(os.path.join(saida, "regras_iq.json"), "w"), indent=1, ensure_ascii=False)
        import shutil; here = os.path.dirname(os.path.abspath(__file__)); shutil.copy(os.path.join(here, "velas_feat.py"), saida); shutil.copy(os.path.join(here, "gale_plano.py"), saida)
        open(os.path.join(saida, "robo_iq_regras.py"), "w", encoding="utf-8").write(open(os.path.join(here, "robo_iq_regras_modelo.py"), encoding="utf-8").read().replace("__PAYOUT__", str(payout)))
        res["robo"] = os.path.join(saida, "robo_iq_regras.py"); json.dump(res, open(os.path.join(saida, "resultado_fabrica.json"), "w"), indent=1, default=str)
        log(f"\nROBÔ PYTHON (regras) gerado: {saida}/robo_iq_regras.py + regras_iq.json + velas_feat.py ({len(regras)} regras)")
    return res

def VFwilson(w, n, z=1.96):
    p = w / n; den = 1 + z * z / n; ce = (p + z * z / (2 * n)) / den; m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den; return ce - m, ce + m

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("csv"); ap.add_argument("--payout", type=float, default=0.85); ap.add_argument("--min", type=float, default=2); ap.add_argument("--cores", type=int, default=None); ap.add_argument("--saida", default=None)
    a = ap.parse_args(); rodar(a.csv, a.payout, a.min, a.cores, a.saida)
