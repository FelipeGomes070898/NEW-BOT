"""Minerador de padroes de velas M1 para opcoes binarias (IQ Option): preve a COR da proxima vela (verde = fecha acima da abertura).
Regra do jogo: payout p (ex.: 0.85) -> so vale a pena se a taxa de acerto passar de 1/(1+p) (85% => 54,05%) e isso precisa se repetir FORA da amostra.
Metodo (sem trapacear): historico dividido no tempo em TREINO (60%) -> VALIDACAO (20%) -> HOLDOUT (20%, visto UMA vez no fim).
  1) no TREINO testa milhares de padroes; guarda so os que passam num teste estatistico com correcao para muitos testes (Bonferroni/fraco);
  2) na VALIDACAO o padrao precisa continuar acima do ponto de equilibrio (teste proprio);
  3) o conjunto final e medido no HOLDOUT, com intervalo de confianca e meses positivos.
Tambem roda um CONTROLE: o mesmo processo em dados embaralhados (sem padrao nenhum) para mostrar quantos 'padroes' passam so por sorte.
ATENCAO: OTC da IQ Option e preco sintetico da corretora (nao e o forex real): este estudo vale para o EURUSD de mercado aberto."""
import os, sys, math, json, time
import numpy as np, pandas as pd

def carregar(csv):
    d = pd.read_csv(csv)
    d.columns = [c.lower() for c in d.columns]
    d["datetime"] = pd.to_datetime(d["datetime"], format="%Y.%m.%d %H:%M", errors="coerce")
    d = d.dropna(subset=["datetime"]).sort_values("datetime").drop_duplicates("datetime").reset_index(drop=True)
    return d

def caracteristicas(d):
    """cada vela recebe, no FECHAMENTO dela, varias 'chaves' (padroes). O alvo e a cor da vela seguinte."""
    o, h, l, c = (d[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    n = len(d); rng = np.maximum(h - l, 1e-9)
    cor = np.where(c > o, 1, np.where(c < o, 0, -1)).astype(np.int8)               # 1 verde, 0 vermelha, -1 doji
    alvo = np.full(n, -1, np.int8); alvo[:-1] = cor[1:]                              # cor da proxima vela
    # so vale operar se a proxima vela existe e e do mesmo dia/sessao continua (lacunas > 5 min quebram a sequencia)
    t = d["datetime"].to_numpy("datetime64[m]").astype(np.int64)
    gap = np.zeros(n, bool); gap[1:] = (t[1:] - t[:-1]) > 5
    seq_ok = ~gap                                                                     # vela tem anterior colada
    ok_hist = np.zeros(n, bool)                                                       # tem as 8 velas anteriores coladas
    run = 0
    for i in range(n):
        run = 0 if gap[i] else run + 1; ok_hist[i] = run >= 8
    alvo_ok = np.zeros(n, bool); alvo_ok[:-1] = ~gap[1:]                              # a proxima vela e colada nesta
    atr = pd.Series(rng).rolling(14, min_periods=14).mean().to_numpy()
    corpo = np.abs(c - o) / np.maximum(atr, 1e-9)
    corpo_b = np.digitize(corpo, [0.35, 0.8, 1.4]).astype(np.int16)                  # 0 minusculo .. 3 enorme
    pos = (c - l) / rng; pos_b = np.digitize(pos, [1 / 3, 2 / 3]).astype(np.int16)    # fecho no terco de baixo/meio/cima
    up_w = (h - np.maximum(o, c)) / rng; lo_w = (np.minimum(o, c) - l) / rng
    sombra_b = ((up_w > 0.4).astype(np.int16) * 2 + (lo_w > 0.4).astype(np.int16))   # 0 sem .. 3 as duas
    delta = pd.Series(c).diff(); up = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean(); dn = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = (100 - 100 / (1 + up / np.maximum(dn, 1e-12))).to_numpy(); rsi_b = np.digitize(rsi, [30, 45, 55, 70]).astype(np.int16)
    ema = pd.Series(c).ewm(span=20, adjust=False).mean().to_numpy(); dist = np.digitize((c - ema) / np.maximum(atr, 1e-9), [-1.2, -0.4, 0.4, 1.2]).astype(np.int16)
    hora = d["datetime"].dt.hour.to_numpy(); bloco = (hora // 4).astype(np.int16)    # 6 blocos de 4 h
    def lag(a, k):
        r = np.zeros_like(a); r[k:] = a[:-k] if k else a; return r
    def seq_cor(k):                                                                   # ultimas k cores -> numero
        v = np.zeros(n, np.int32)
        for i in range(k): v += (lag(cor, i).astype(np.int32) & 1) << i
        return v
    chaves = {}
    for k in range(2, 8): chaves[f"cores{k}"] = seq_cor(k)
    s3 = seq_cor(3)
    for k in (2, 3, 4): chaves[f"cores{k}+corpo"] = seq_cor(k) * 4 + corpo_b
    for k in (2, 3): chaves[f"cores{k}+fecho"] = seq_cor(k) * 3 + pos_b
    for k in (2, 3): chaves[f"cores{k}+sombras"] = seq_cor(k) * 4 + sombra_b
    chaves["cores3+hora4h"] = s3 * 6 + bloco
    chaves["cores2+rsi"] = seq_cor(2) * 5 + rsi_b
    chaves["cores3+rsi"] = s3 * 5 + rsi_b
    chaves["cores2+dist_ema"] = seq_cor(2) * 5 + dist
    chaves["fecho3velas"] = pos_b * 9 + lag(pos_b, 1) * 3 + lag(pos_b, 2)
    chaves["corpo+fecho+sombra"] = (corpo_b * 3 + pos_b) * 4 + sombra_b
    chaves["rsi+dist_ema"] = rsi_b * 5 + dist
    validos = ok_hist & alvo_ok & (alvo >= 0) & ~np.isnan(atr) & (lag(cor, 7) >= 0)
    for i in range(1, 8): validos &= (lag(cor, i) >= 0)
    return chaves, alvo, validos

def wilson(w, n, z=1.96):
    if n == 0: return (0.0, 0.0)
    p = w / n; den = 1 + z * z / n; ce = (p + z * z / (2 * n)) / den; m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (ce - m, ce + m)

def z_acima(w, n, p0):
    return (w / n - p0) / math.sqrt(p0 * (1 - p0) / n) if n else 0.0

def minerar(chaves, alvo, validos, idx_tr, idx_va, idx_ho, payout=0.85, min_n=300, z_tr=None, z_va=1.64, log=print):
    p0 = 1 / (1 + payout)
    # numero de testes -> limiar do TREINO (Bonferroni fraco: pede z para p < 0.05 / testes, em um lado)
    testes = sum(len(np.unique(v[idx_tr[validos[idx_tr]]])) for v in chaves.values()) * 1
    z_bonf = 4.0 if testes < 1 else float(np.sqrt(2 * np.log(max(testes, 2) / 0.05)))        # aprox. da cauda normal
    z_tr = z_tr or min(z_bonf, 4.5)
    regras = []
    for nome, v in chaves.items():
        m = validos[idx_tr]; ch = v[idx_tr][m]; y = alvo[idx_tr][m]
        for cod in np.unique(ch):
            s = ch == cod; n = int(s.sum())
            if n < min_n: continue
            verde = int(y[s].sum()); ver = verde if verde >= n - verde else n - verde; dire = 1 if verde >= n - verde else -1
            z = z_acima(ver, n, p0)
            if z >= z_tr: regras.append(dict(chave=nome, cod=int(cod), dir=dire, n_tr=n, taxa_tr=ver / n, z_tr=z))
    log(f"  testes no treino: {testes} | limiar z={z_tr:.2f} | padroes que passaram no TREINO: {len(regras)}")
    def medir(regra, idx):
        m = validos[idx]; ch = chaves[regra["chave"]][idx][m]; y = alvo[idx][m]; s = ch == regra["cod"]; n = int(s.sum())
        if n == 0: return 0, 0
        w = int((y[s] == (1 if regra["dir"] == 1 else 0)).sum()); return n, w
    boas = []
    for r in regras:
        n, w = medir(r, idx_va); r["n_va"] = n; r["taxa_va"] = (w / n) if n else 0.0; r["z_va"] = z_acima(w, n, p0) if n >= 50 else -9
        if n >= 50 and r["z_va"] >= z_va: boas.append(r)
    log(f"  padroes que continuaram bons na VALIDACAO (z>={z_va}): {len(boas)} de {len(regras)}")
    return p0, regras, boas

def avaliar(chaves, alvo, validos, regras, idx, payout):
    """um sinal por vela: se varias regras disparam, vale a de maior z do treino"""
    n = len(alvo); sinal = np.zeros(n, np.int8); forca = np.full(n, -1e9)
    for r in regras:
        mk = (chaves[r["chave"]] == r["cod"]) & validos
        up = mk & (r["z_tr"] > forca)
        sinal[up] = r["dir"]; forca[up] = r["z_tr"]
    sel = np.zeros(n, bool); sel[idx] = True; sel &= sinal != 0
    y = alvo[sel]; s = sinal[sel]; acertou = ((s == 1) & (y == 1)) | ((s == -1) & (y == 0))
    nt = int(sel.sum()); w = int(acertou.sum())
    return sel, acertou, nt, w

def relatorio(d, chaves, alvo, validos, regras, idx_ho, payout, titulo, log=print):
    sel, acertou, nt, w = avaliar(chaves, alvo, validos, regras, idx_ho, payout)
    p0 = 1 / (1 + payout)
    if nt == 0: log(f"  {titulo}: nenhuma operacao no HOLDOUT"); return dict(n=0)
    lo, hi = wilson(w, nt); lucro = w * payout - (nt - w); roi = lucro / nt
    meses = d["datetime"].to_numpy()[sel].astype("datetime64[M]")
    dfm = pd.DataFrame({"m": meses, "r": np.where(acertou, payout, -1.0)}).groupby("m").r.sum()
    pos = float((dfm > 0).mean()) if len(dfm) else 0.0
    log(f"  {titulo}: {nt} operacoes | acertos {w/nt*100:.2f}% (IC95% {lo*100:.1f}-{hi*100:.1f}%) | ponto de equilibrio {p0*100:.2f}% | lucro {lucro:+.1f} entradas ({roi*100:+.2f}%/op) | meses positivos {pos*100:.0f}% de {len(dfm)}")
    return dict(n=nt, acertos=w, taxa=w / nt, ic_lo=lo, ic_hi=hi, equilibrio=p0, lucro=lucro, roi=roi, meses_pos=pos, meses=len(dfm), passou=bool(lo > p0))

def pipeline(d, payout=0.85, log=print, embaralhar=False, semente=0):
    chaves, alvo, validos = caracteristicas(d)
    if embaralhar:                                                                    # CONTROLE: quebra qualquer relacao entre passado e proxima cor
        rg = np.random.default_rng(semente); idx = np.where(alvo >= 0)[0]; alvo = alvo.copy(); alvo[idx] = rg.permutation(alvo[idx])
    n = len(d); a, b = int(n * 0.6), int(n * 0.8)
    idx_tr, idx_va, idx_ho = np.arange(0, a), np.arange(a, b), np.arange(b, n)
    base = float(alvo[validos & (alvo >= 0)].mean()) if validos.any() else 0.5
    log(f"  velas: {n} | de {d['datetime'].iloc[0]:%Y-%m-%d} a {d['datetime'].iloc[-1]:%Y-%m-%d} | % de velas verdes: {base*100:.2f}%")
    p0, regras, boas = minerar(chaves, alvo, validos, idx_tr, idx_va, idx_ho, payout, log=log)
    r_va = relatorio(d, chaves, alvo, validos, regras, idx_va, payout, "VALIDACAO (todos os que passaram no treino)", log) if regras else {}
    r_ho = relatorio(d, chaves, alvo, validos, boas, idx_ho, payout, "HOLDOUT (so os que passaram treino+validacao)", log) if boas else (log("  HOLDOUT: nenhum padrao sobreviveu ao treino+validacao") or {})
    return dict(regras_treino=len(regras), regras_boas=len(boas), validacao=r_va, holdout=r_ho, boas=boas, p0=p0)


def pad_str(cod, k):
    """codigo -> texto C/V do mais antigo ao mais novo (ALTA / BAIXA => COMPRA / VENDA)"""
    return ",".join("ALTA" if (cod >> i) & 1 else "BAIXA" for i in range(k - 1, -1, -1))

def tabela_cores(d, payout=0.85, log=print, kmax=6, top=15):
    """ranking simples no formato do usuario: C,V,C,V => C  (so sequencias de cores), com treino/validacao/holdout separados"""
    chaves, alvo, validos = caracteristicas(d)
    n = len(d); a, b = int(n * 0.6), int(n * 0.8); p0 = 1 / (1 + payout); lin = []
    for k in range(2, kmax + 1):
        v = chaves[f"cores{k}"]
        def st(lo, hi, cod, dire):
            m = validos[lo:hi] & (v[lo:hi] == cod); y = alvo[lo:hi][m]; nn = int(m.sum())
            return nn, (int((y == dire).sum()) / nn if nn else 0.0)
        for cod in range(2 ** k):
            n1, g = st(0, a, cod, 1); dire = 1 if g >= 0.5 else 0
            if n1 < 300: continue
            tr = max(g, 1 - g); n2, t2 = st(a, b, cod, dire); n3, t3 = st(b, n, cod, dire)
            lin.append(dict(k=k, cod=cod, seq=pad_str(cod, k), preve="COMPRA" if dire else "VENDA", n_tr=n1, tr=tr, n_va=n2, va=t2, n_ho=n3, ho=t3))
    lin.sort(key=lambda r: -r["tr"])
    log(f"\nMELHORES SEQUENCIAS (ordenadas pelo TREINO; equilibrio {p0*100:.2f}%)  formato: velas anteriores => proxima")
    for r in lin[:top]:
        log(f"  {r['seq']:<34} = {r['preve']} | treino {r['tr']*100:.1f}% ({r['n_tr']}) | validacao {r['va']*100:.1f}% ({r['n_va']}) | holdout {r['ho']*100:.1f}% ({r['n_ho']})")
    return lin

MODELO_ROBO = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "robo_iq_modelo.py")).read() if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "robo_iq_modelo.py")) else ""

def exportar_robo(lin, d, payout, saida, log=print, min_val=None, gale_cfg=None):
    """gera robo_iq_eurusd.py (Python para rodar no PC) com os padroes C/V que passaram em treino E validacao"""
    p0 = 1 / (1 + payout); min_val = min_val or p0
    regras = [r for r in lin if r["tr"] > p0 + 0.01 and r["va"] > p0 and r["n_va"] >= 100]
    regras = sorted(regras, key=lambda r: -(r["tr"] + r["va"]))[:30]
    ho = [r for r in regras]
    os.makedirs(saida, exist_ok=True)
    txt = MODELO_ROBO.replace("__REGRAS__", json.dumps([dict(seq=r["seq"], preve=r["preve"], tr=round(r["tr"], 4), va=round(r["va"], 4), ho=round(r["ho"], 4)) for r in regras], indent=1)).replace("__PAYOUT__", str(payout))
    import shutil, gale_plano; txt = gale_plano.aplicar_config(txt, gale_cfg); shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "gale_plano.py"), saida)
    caminho = os.path.join(saida, "robo_iq_eurusd.py"); open(caminho, "w", encoding="utf-8").write(txt)
    log(f"\nROBO PYTHON gerado com {len(regras)} padroes (treino e validacao acima de {p0*100:.1f}%): {caminho}")
    if not regras: log("  nenhum padrao passou nos dois periodos: o robo sai vazio (nao opera) - isso e o resultado honesto.")
    return caminho

def rodar(csv, payout=0.85, saida=None, log=print, gale_cfg=None):
    d = carregar(csv)
    log(f"=== PADROES DE VELAS (proxima vela de 1 min) | payout {payout*100:.0f}% | equilibrio {100/(1+payout):.2f}% ===")
    log("DADOS REAIS:"); real = pipeline(d, payout, log)
    log("CONTROLE (mesmos dados com a cor da proxima vela EMBARALHADA = sem padrao nenhum; mostra o que passa so por sorte):")
    ctl = [pipeline(d, payout, lambda *a, **k: None, True, s) for s in range(3)]
    log(f"  padroes que passam treino+validacao por SORTE: {[c['regras_boas'] for c in ctl]}  (vs {real['regras_boas']} nos dados reais)")
    for i, c in enumerate(ctl):
        if c["holdout"] and c["holdout"].get("n"): log(f"  controle {i+1} no HOLDOUT: {c['holdout']['taxa']*100:.2f}% em {c['holdout']['n']} operacoes")
    lin = tabela_cores(d, payout, log)
    robo = exportar_robo(lin, d, payout, saida, log, gale_cfg=gale_cfg) if saida else None
    ok = bool(real["holdout"] and real["holdout"].get("passou"))
    veredito = "ha sinal acima do equilibrio no HOLDOUT (confirme em outro periodo antes de acreditar)" if ok else "NAO ha vantagem comprovada"
    log(f"\nVEREDITO: {veredito}.")
    if saida:
        os.makedirs(saida, exist_ok=True)
        json.dump(dict(payout=payout, real={k: v for k, v in real.items() if k != "boas"}, padroes=real["boas"], controle_boas=[c["regras_boas"] for c in ctl]), open(os.path.join(saida, "padroes_velas.json"), "w"), indent=1, default=str)
    return dict(real={k: v for k, v in real.items() if k != "boas"}, controle=[c["regras_boas"] for c in ctl], tabela=lin[:20], veredito=veredito, robo=robo, velas=len(d),
                de=str(d["datetime"].iloc[0])[:10], ate=str(d["datetime"].iloc[-1])[:10], equilibrio=1 / (1 + payout))

def achar_csv(simbolo="EURUSD", anos=2, log=print):
    """procura o historico M1; se nao achar baixa (Dukascopy, ou HistData se a primeira nao responder)"""
    here = os.path.dirname(os.path.abspath(__file__)); raiz = os.path.dirname(here)
    for c in (f"/content/dados_pares/{simbolo}_M1.csv", os.path.join(raiz, f"{simbolo}_M1.csv"), os.path.join(here, f"{simbolo}_M1.csv")):
        if os.path.exists(c) and os.path.getsize(c) > 5_000_000: return c
    sys.path.insert(0, os.path.join(raiz, "ferramentas")); import baixar_dados as BD
    pasta = "/content/dados_pares" if os.path.isdir("/content") else os.path.join(raiz, "dados_pares"); os.makedirs(pasta, exist_ok=True)
    log(f"baixando {anos} ano(s) de {simbolo} M1 (pode levar alguns minutos)...")
    try: BD.baixar_forex_histdata(simbolo, anos, pasta, BD.TZ_BROKER, log=log)      # velas M1 prontas (rapido: 1 arquivo por mes)
    except Exception as e:
        log("HistData falhou (" + repr(e)[:80] + "); tentando Dukascopy (ticks, bem mais lento)")
        BD.baixar_forex(simbolo, anos, pasta, BD.TZ_BROKER, 0, 10, log=log)
    if not os.path.exists(os.path.join(pasta, f"{simbolo}_M1.csv")): raise RuntimeError("nao consegui baixar o historico do " + simbolo)
    return os.path.join(pasta, f"{simbolo}_M1.csv")

def rodar_colab(PAYOUT=0.85, ANOS=2, SIMBOLO="EURUSD"):
    """usado pela celula 8 do notebook: baixa o historico (se faltar) e roda"""
    root = globals().get("ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    csv = achar_csv(SIMBOLO, ANOS)
    saida = os.path.join(root, "factory", "aprovados", "velas_iq")
    r = rodar(csv, PAYOUT, saida)
    print("\n\n############ ANALISE MULTI-ANGULO (varios analistas votando) ############"); import velas_multi; velas_multi.rodar(csv, PAYOUT, saida)
    drv = "/content/drive/MyDrive/Fabrica_de_Robos/velas_iq"
    if os.path.isdir("/content/drive/MyDrive"):
        import shutil; os.makedirs(drv, exist_ok=True); [shutil.copy(os.path.join(saida, f), drv) for f in tuple(os.listdir(saida)) if os.path.exists(os.path.join(saida, f))]
    return r

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("csv"); ap.add_argument("--payout", type=float, default=0.85); ap.add_argument("--saida", default=None)
    a = ap.parse_args(); rodar(a.csv, a.payout, a.saida)
