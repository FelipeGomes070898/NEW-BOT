"""Relatório simples: para cada FORMAÇÃO de vela (doji, martelo, estrela cadente, engolfo, gap...) e para as famílias populares
(maioria/minoria das últimas velas por posição no bloco de 5 min = MHI e parentes), qual a chance de a PRÓXIMA vela ser ALTA,
medida em treino / validação / holdout, e se passa do ponto de equilíbrio."""
import os, sys, math
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import velas_feat as VF

def _alvo(d, cor):
    n = len(d); nxt = cor.shift(-1).to_numpy(); tmin = d["datetime"].to_numpy("datetime64[m]").astype(np.int64)
    cont = np.zeros(n, bool); cont[:-1] = (tmin[1:] - tmin[:-1]) <= 5
    doji = np.zeros(n, bool); doji[:-1] = (d["close"].to_numpy()[1:] == d["open"].to_numpy()[1:])
    ok = cont & ~np.isnan(nxt) & ~doji; return ok, (np.nan_to_num(nxt) > 0.5)

def relatorio(csv_ou_df, payout=0.85, log=print, min_n=200):
    d = VF.carregar_csv(csv_ou_df) if isinstance(csv_ou_df, str) else csv_ou_df
    X, G, cor = VF.features(d); ok0 = VF.mascara_valida(d, X); ok1, up = _alvo(d, cor); val = ok0 & ok1; n = len(d); a, b = int(n * .6), int(n * .8); p0 = 1 / (1 + payout)
    fatias = (("tr", 0, a), ("va", a, b), ("ho", b, n))
    def linha(nome, m):
        r = dict(nome=nome); mm = m & val
        t = mm[:a]; nt = int(t.sum())
        if nt < min_n: return None
        ut = int((t & up[:a]).sum()); dire = 1 if ut * 2 >= nt else -1; r["dir"] = "COMPRA" if dire == 1 else "VENDA"
        for k, lo, hi in fatias:
            x = mm[lo:hi]; nn = int(x.sum()); u = int((x & up[lo:hi]).sum()); w = u if dire == 1 else nn - u
            r[k] = (w / nn if nn else 0.0); r["n_" + k] = nn
        r["p_alta"] = ut / nt; r["passa"] = bool(r["va"] > p0 and r["ho"] > p0 and r["tr"] > p0); return r
    forms = []
    for f in G["formacoes"]:
        x = X[f].to_numpy()
        if f in ("tam_corpo", "tam_ant", "tam_ant2", "tam_range", "gap_cls"):
            if f not in ("tam_corpo", "gap_cls"): continue
            nomes = {"tam_corpo": ["corpo MUITO PEQUENO", "corpo pequeno", "corpo médio", "corpo grande", "corpo MUITO GRANDE"], "gap_cls": ["GAP de baixa grande", "gap de baixa", "sem gap", "gap de alta", "GAP de alta grande"]}[f]
            for v in range(5):
                r = linha(nomes[v], (x == v))
                if r: forms.append(r)
        elif f == "corpo_vs_media5": continue
        else:
            r = linha(f.replace("_", " "), (x == 1))
            if r: forms.append(r)
    conhec = []
    mp = X["min5"].to_numpy()
    for nn in (3, 5, 7, 11):
        mv = X[f"maioria_verde_{nn}"].to_numpy()
        for pos in range(5):
            for lado, cond in (("MAIORIA", None), ):
                base = (mp == pos)
                r = linha(f"últimas {nn} velas: maioria ALTA, vela fechou no minuto {pos} do bloco de 5", base & (mv == 1))
                if r: conhec.append(r)
                r = linha(f"últimas {nn} velas: maioria BAIXA, vela fechou no minuto {pos} do bloco de 5", base & (mv == 0))
                if r: conhec.append(r)
    for lg in (5, 10, 15, 20, 30, 60):
        x = X[f"cor_gemea_{lg}"].to_numpy()
        for v, nm in ((1, "ALTA"), (0, "BAIXA")):
            r = linha(f"vela de {lg} min atrás foi {nm}", (x == v))
            if r: conhec.append(r)
    forms.sort(key=lambda r: -max(r["tr"], 0)); conhec.sort(key=lambda r: -r["tr"])
    log(f"FORMAÇÕES de velas: {len(forms)} testadas | famílias populares: {len(conhec)} | equilíbrio {p0*100:.2f}%")
    for r in forms[:8]: log(f"  {r['nome']:<34} => {r['dir']} | treino {r['tr']*100:.1f}% ({r['n_tr']}) validação {r['va']*100:.1f}% holdout {r['ho']*100:.1f}%")
    return dict(formacoes=forms[:40], conhecidas=conhec[:40], equilibrio=p0, n_formacoes=len(forms), n_conhecidas=len(conhec), passaram=sum(r["passa"] for r in forms + conhec))
