"""Minerador MULTI-ÂNGULO para opções binárias (1 min): em vez de um padrão só, vários 'analistas' olham a vela por ângulos diferentes
(sequência, formato, momentum, reversão, volatilidade, horário, contexto). Cada analista é um modelo treinado no TREINO; o sinal só sai quando
a confiança é alta E vários analistas concordam. Limiares escolhidos na VALIDAÇÃO; nota final no HOLDOUT (visto uma vez).
Controle: o mesmo processo com a cor da próxima vela EMBARALHADA mostra quanto 'acerto' aparece só por sorte."""
import os, sys, json, math, time
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import velas_feat as VF
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

def wilson(w, n, z=1.96):
    if n == 0: return (0.0, 0.0)
    p = w / n; den = 1 + z * z / n; ce = (p + z * z / (2 * n)) / den; m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (ce - m, ce + m)

def _modelo(): return HistGradientBoostingClassifier(max_iter=120, learning_rate=0.05, max_depth=4, min_samples_leaf=400, l2_regularization=5.0, random_state=0)

def treinar(X, G, y, idx_tr, log=print):
    """um modelo por ângulo + um com tudo; retorna dict nome->modelo"""
    ms = {}
    for g, cols in list(G.items()) + [("todos", list(X.columns))]:
        m = _modelo(); m.fit(X.iloc[idx_tr][cols].to_numpy(), y[idx_tr]); ms[g] = (cols, m)
    return ms

def probs(ms, X):
    return {g: m.predict_proba(X[cols].to_numpy())[:, 1] for g, (cols, m) in ms.items()}

def sinal(P, grupos, t_conf, k_min, t_ang=0.505):
    """P: probs por modelo (prob. de ALTA). Retorna +1 (COMPRA), -1 (VENDA) ou 0"""
    pa = P["todos"]; acordo_alta = sum((P[g] > t_ang).astype(int) for g in grupos); acordo_baixa = sum((P[g] < 1 - t_ang).astype(int) for g in grupos)
    s = np.zeros(len(pa), np.int8)
    s[(pa >= 0.5 + t_conf) & (acordo_alta >= k_min)] = 1; s[(pa <= 0.5 - t_conf) & (acordo_baixa >= k_min)] = -1
    return s

def resultado(s, y, payout):
    sel = s != 0; n = int(sel.sum())
    if n == 0: return dict(n=0, w=0, taxa=0.0, roi=-1.0, lo=0.0, hi=0.0)
    w = int(((s[sel] == 1) & (y[sel] == 1) | (s[sel] == -1) & (y[sel] == 0)).sum()); lo, hi = wilson(w, n)
    return dict(n=n, w=w, taxa=w / n, roi=(w * payout - (n - w)) / n, lo=lo, hi=hi)

def escolher(P, grupos, y, payout, min_n=300):
    """grid de limiares escolhido na VALIDAÇÃO: maior limite inferior do IC (ou seja, o mais 'seguro')"""
    best = None
    for tc in (0.00, 0.01, 0.02, 0.03, 0.04, 0.05):
        for k in (1, 2, 3, 4, 5, 6):
            r = resultado(sinal(P, grupos, tc, k), y, payout)
            if r["n"] >= min_n and (best is None or r["lo"] > best[0]["lo"]): best = (r, tc, k)
    return best

def pipeline(d, payout=0.85, embaralhar=False, semente=0, log=print):
    t0 = time.time(); X, G, cor = VF.features(d); ok = VF.mascara_valida(d, X)
    y = np.full(len(d), -1, np.int8); nxt = cor.shift(-1).to_numpy(); tmin = d["datetime"].to_numpy("datetime64[m]").astype(np.int64)
    cont = np.zeros(len(d), bool); cont[:-1] = (tmin[1:] - tmin[:-1]) <= 5
    doji = np.zeros(len(d), bool); doji[:-1] = (d["close"].to_numpy()[1:] == d["open"].to_numpy()[1:])
    val = ok & cont & ~np.isnan(nxt) & ~doji; y = np.where(val, np.nan_to_num(nxt), -1).astype(np.int8)
    if embaralhar:
        rg = np.random.default_rng(semente); ix = np.where(val)[0]; y = y.copy(); y[ix] = rg.permutation(y[ix])
    n = len(d); a, b = int(n * 0.6), int(n * 0.8)
    itr, iva, iho = [np.where(val[lo:hi])[0] + lo for lo, hi in ((0, a), (a, b), (b, n))]
    log(f"  velas úteis: treino {len(itr)} | validação {len(iva)} | holdout {len(iho)}  ({time.time()-t0:.0f}s para calcular as características)")
    ms = treinar(X, G, y, itr, log); grupos = list(G.keys())
    Pva = probs(ms, X.iloc[iva]); Pho = probs(ms, X.iloc[iho])
    ang = {g: resultado(np.where(Pva[g] > 0.5, 1, -1).astype(np.int8), y[iva], payout) for g in ["todos"] + grupos}
    best = escolher(Pva, grupos, y[iva], payout)
    out = dict(ms=ms, G=G, grupos=grupos, ang_val={g: dict(taxa=v["taxa"]) for g, v in ang.items()}, itr=itr, iva=iva, iho=iho)
    if not best: log("  nenhum limiar com operações suficientes na validação"); out.update(val=None, ho=None, tc=None, k=None); return out
    rv, tc, k = best; s_ho = sinal(Pho, grupos, tc, k); rh = resultado(s_ho, y[iho], payout); out['s_ho'] = s_ho
    out.update(val=rv, ho=rh, tc=tc, k=k, passou=bool(rh["n"] >= 100 and rh["lo"] > 1 / (1 + payout)))
    return out

def meses(d, iho, s, y, payout):
    sel = s != 0; ac = ((s == 1) & (y == 1)) | ((s == -1) & (y == 0)); m = d["datetime"].to_numpy()[iho][sel].astype("datetime64[M]")
    df = pd.DataFrame({"m": m, "r": np.where(ac[sel], payout, -1.0)}).groupby("m").r.sum(); return float((df > 0).mean()) if len(df) else 0.0, len(df)

def rodar(csv, payout=0.85, saida=None, log=print):
    import joblib
    d = VF.carregar_csv(csv); p0 = 1 / (1 + payout)
    log(f"=== MINERADOR MULTI-ÂNGULO | {len(d)} velas ({str(d['datetime'].iloc[0])[:10]} a {str(d['datetime'].iloc[-1])[:10]}) | payout {payout*100:.0f}% | equilíbrio {p0*100:.2f}% ===")
    log("DADOS REAIS:"); R = pipeline(d, payout, False, 0, log)
    for g in ["todos"] + R["grupos"]:
        log(f"  ângulo {g:<13} acerto médio na validação (sem filtro): {R['ang_val'][g]['taxa']*100:.2f}%   {VF.GRUPOS_NOMES.get(g, 'todos os ângulos juntos')}")
    if R["val"]:
        pf = lambda r: f"{r['n']} operações, acerto {r['taxa']*100:.2f}% (IC95% {r['lo']*100:.1f}-{r['hi']*100:.1f}%), lucro {r['roi']*100:+.2f}%/op"
        log(f"  limiar escolhido na validação: confiança ≥ {50+R['tc']*100:.0f}% e ≥ {R['k']} ângulos concordando")
        log(f"  VALIDAÇÃO: {pf(R['val'])}"); log(f"  HOLDOUT (nota final): {pf(R['ho'])}")
    log("CONTROLE (cor da próxima vela embaralhada = sem padrão nenhum):")
    ctl = []
    for sd in range(2):
        C = pipeline(d, payout, True, sd, lambda *a, **k: None); ctl.append(C)
        if C["ho"] and C["ho"]["n"]: log(f"  controle {sd+1}: HOLDOUT {C['ho']['taxa']*100:.2f}% em {C['ho']['n']} operações (IC95% {C['ho']['lo']*100:.1f}-{C['ho']['hi']*100:.1f}%)")
    ok = bool(R.get("passou")); veredito = ("HÁ sinal acima do equilíbrio no holdout (confirme em demo antes de acreditar)" if ok else "NÃO há vantagem comprovada")
    log(f"\nVEREDITO: {veredito}.")
    galeM = None
    if R.get("ho") and R["ho"]["n"] > 0:
        import gale_plano as GP
        s_ho = R["s_ho"]; sel = np.where(s_ho != 0)[0]; ix = R["iho"][sel]; drc = s_ho[sel].astype(int); op, cl = d["open"].to_numpy(float), d["close"].to_numpy(float)
        galeM = {"sem gale": GP.simular(op, cl, ix, drc, payout, 0), "1 gale (dobra)": GP.simular(op, cl, ix, drc, payout, 1, "dobra"), "2 gales (dobra 1-2-4)": GP.simular(op, cl, ix, drc, payout, 2, "dobra"), "2 gales (recupera tudo)": GP.simular(op, cl, ix, drc, payout, 2, "recuperar")}
        for k, v in galeM.items():
            if v.get("ciclos"): log(f"  GALE {k}: {v['ciclos']} ciclos, ganhos {v['taxa_ciclo']*100:.1f}%, lucro {v['lucro']:+.1f} (x valor base), maior queda {v['drawdown']:.1f}, pior sequência de ciclos perdidos {v['pior_sequencia_perdidos']}, maior entrada {v['maior_entrada']:.1f}x")
    res = dict(gale=galeM, veredito=veredito, passou=ok, equilibrio=p0, velas=len(d), de=str(d["datetime"].iloc[0])[:10], ate=str(d["datetime"].iloc[-1])[:10],
               angulos={g: R["ang_val"][g]["taxa"] for g in R["ang_val"]}, val=R["val"], ho=R["ho"], conf=(50 + R["tc"] * 100) if R["tc"] is not None else None, k=R["k"],
               controle=[c["ho"] for c in ctl], robo=None)
    if saida:
        os.makedirs(saida, exist_ok=True); import shutil
        here = os.path.dirname(os.path.abspath(__file__))
        # o robô só opera se passou no holdout; se não passou, vai com 'modo_aprender=True' (só mostra sinais e confere, sem prometer nada)
        joblib.dump(dict(ms=R["ms"], G=R["G"], grupos=R["grupos"], tc=R["tc"], k=R["k"], payout=payout, passou=ok), os.path.join(saida, "modelo_iq.joblib"), compress=3)
        shutil.copy(os.path.join(here, "velas_feat.py"), saida); shutil.copy(os.path.join(here, "gale_plano.py"), saida)
        txt = open(os.path.join(here, "robo_iq_multi_modelo.py"), encoding="utf-8").read().replace("__PAYOUT__", str(payout))
        open(os.path.join(saida, "robo_iq_multi.py"), "w", encoding="utf-8").write(txt); res["robo"] = os.path.join(saida, "robo_iq_multi.py")
        log(f"\nROBÔ PYTHON (multi-ângulo) gerado em: {saida}  (robo_iq_multi.py + modelo_iq.joblib + velas_feat.py: copie os 3 para a mesma pasta no PC)")
        json.dump(res, open(os.path.join(saida, "resultado_multi.json"), "w"), indent=1, default=str)
    return res

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("csv"); ap.add_argument("--payout", type=float, default=0.85); ap.add_argument("--saida", default=None)
    a = ap.parse_args(); rodar(a.csv, a.payout, a.saida)
