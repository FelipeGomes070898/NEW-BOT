"""Características de vários ÂNGULOS para prever a cor da PRÓXIMA vela de 1 min (usado pelo minerador e pelo robô do PC).
Cada vela fechada vira uma linha de números calculados só com o passado (sem olhar o futuro)."""
import numpy as np, pandas as pd

GRUPOS_NOMES = {
    "sequencia": "últimas velas (ALTA/BAIXA, repetição, alternância)",
    "estrutura": "formato da vela (corpo, pavios, fechamento, gap)",
    "momentum": "força do movimento (retornos, RSI, estocástico, MACD)",
    "reversao": "distância da média / Bollinger / topo e fundo recentes",
    "volatilidade": "volatilidade agora vs normal",
    "tempo": "horário, sessão, dia da semana, minuto",
    "contexto": "bloco de 5/15/60 min, números redondos, dia anterior",
    "formacoes": "formações de velas (doji, martelo, estrela cadente, engolfo, gap, tamanhos, rompimentos...)",
    "conhecidas": "famílias populares (maioria/minoria das últimas velas, vela gêmea do bloco anterior)",
}

def _rsi(c, n):
    dl = c.diff(); up = dl.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(); dn = (-dl.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.clip(lower=1e-12))

def carregar_csv(csv):
    d = pd.read_csv(csv); d.columns = [c.lower() for c in d.columns]
    d["datetime"] = pd.to_datetime(d["datetime"], format="%Y.%m.%d %H:%M", errors="coerce")
    return d.dropna(subset=["datetime"]).sort_values("datetime").drop_duplicates("datetime").reset_index(drop=True)

def features(d):
    """d: DataFrame datetime,open,high,low,close. Retorna (X DataFrame float32, grupos {nome: [colunas]}, cor Series 1=ALTA)"""
    o, h, l, c = (d[k].astype(float) for k in ("open", "high", "low", "close")); t = d["datetime"]
    rng = (h - l).clip(lower=1e-9); atr = rng.rolling(14, min_periods=14).mean().clip(lower=1e-9); atr100 = rng.rolling(100, min_periods=100).mean().clip(lower=1e-9)
    cor = (c > o).astype(np.int8); X = {}; G = {k: [] for k in GRUPOS_NOMES}
    def add(g, nome, v): X[nome] = v; G[g].append(nome)
    # 1) sequência
    for i in range(0, 8): add("sequencia", f"cor_{i}", cor.shift(i))
    chg = (cor != cor.shift(1)).astype(int); bloco = chg.cumsum(); add("sequencia", "repete", bloco.groupby(bloco).cumcount().clip(upper=10) + 1)
    add("sequencia", "alterna6", chg.rolling(6).sum()); add("sequencia", "altas10", cor.rolling(10).sum()); add("sequencia", "altas30", cor.rolling(30).sum())
    # 2) estrutura
    corpo = (c - o) / atr; add("estrutura", "corpo", corpo); add("estrutura", "corpo_abs", corpo.abs()); add("estrutura", "corpo_ant", corpo.shift(1))
    add("estrutura", "pavio_sup", (h - np.maximum(o, c)) / rng); add("estrutura", "pavio_inf", (np.minimum(o, c) - l) / rng); add("estrutura", "fecho_pos", (c - l) / rng)
    add("estrutura", "gap", (o - c.shift(1)) / atr); add("estrutura", "range_atr", rng / atr)
    # 3) momentum
    for k in (2, 3, 5, 10, 20, 60): add("momentum", f"ret{k}", (c - c.shift(k)) / atr)
    add("momentum", "rsi7", _rsi(c, 7)); add("momentum", "rsi14", _rsi(c, 14))
    mn, mx = l.rolling(14).min(), h.rolling(14).max(); add("momentum", "estoc14", (c - mn) / (mx - mn).clip(lower=1e-9))
    e12, e26 = c.ewm(span=12, adjust=False).mean(), c.ewm(span=26, adjust=False).mean(); add("momentum", "macd", (e12 - e26) / atr)
    # 4) reversão à média
    e20, e50 = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean(); add("reversao", "dist_e20", (c - e20) / atr); add("reversao", "dist_e50", (c - e50) / atr)
    sd = c.rolling(20).std().clip(lower=1e-9); add("reversao", "boll_z", (c - c.rolling(20).mean()) / sd)
    # regime e níveis (ideias de scalpers abertos: eficiência de tendência, autocorrelação, toque em máxima/mínima recente)
    passo = c.diff().abs()
    for k in (20, 60): er = (c - c.shift(k)).abs() / passo.rolling(k).sum().clip(lower=1e-9); add("momentum", f"er{k}", er); add("momentum", f"er{k}_dir", er * np.sign(c - c.shift(k)))
    ret1 = c.diff(); add("reversao", "ac1_60", ret1.rolling(60).corr(ret1.shift(1)))
    add("reversao", "dist_max30", (h.rolling(30).max().shift(1) - h) / atr); add("reversao", "dist_min30", (l - l.rolling(30).min().shift(1)) / atr)
    hh, ll = h.rolling(60).max(), l.rolling(60).min(); add("reversao", "pos60", (c - ll) / (hh - ll).clip(lower=1e-9)); add("reversao", "dist_topo60", (hh - c) / atr); add("reversao", "dist_fundo60", (c - ll) / atr)
    # 5) volatilidade
    add("volatilidade", "atr_rel", atr / atr100); add("volatilidade", "std5_60", c.diff().rolling(5).std() / c.diff().rolling(60).std().clip(lower=1e-12)); add("volatilidade", "atr_abs", atr / c * 1e4)
    # 6) tempo
    hora = t.dt.hour + t.dt.minute / 60; add("tempo", "hora_sin", np.sin(hora / 24 * 2 * np.pi)); add("tempo", "hora_cos", np.cos(hora / 24 * 2 * np.pi))
    add("tempo", "minuto", t.dt.minute); add("tempo", "min5", t.dt.minute % 5); add("tempo", "min15", t.dt.minute % 15); add("tempo", "dia_semana", t.dt.dayofweek)
    add("tempo", "sess_asia", ((t.dt.hour >= 2) & (t.dt.hour < 10)).astype(int)); add("tempo", "sess_londres", ((t.dt.hour >= 10) & (t.dt.hour < 17)).astype(int)); add("tempo", "sess_ny", ((t.dt.hour >= 15) & (t.dt.hour < 24)).astype(int))
    # 7) contexto: blocos de 5/15/60 min, número redondo, dia anterior
    for m in (5, 15, 60):
        key = t.dt.floor(f"{m}min"); abre = o.groupby(key).transform("first"); add("contexto", f"bloco{m}_ret", (c - abre) / atr)
        add("contexto", f"bloco{m}_pos", t.dt.minute % m if m < 60 else t.dt.minute)
    lvl = np.round(c / 0.0050) * 0.0050; add("contexto", "dist_redondo", (c - lvl) / atr)
    dia = t.dt.floor("D"); dh, dl = h.groupby(dia).transform("cummax"), l.groupby(dia).transform("cummin"); add("contexto", "pos_dia", (c - dl) / (dh - dl).clip(lower=1e-9))
    fech = c.groupby(dia).transform("last"); per = pd.DataFrame({"d": dia, "f": fech}).drop_duplicates("d").set_index("d")["f"]; ant = dia.map(per.shift(1))
    add("contexto", "vs_fech_ant", (c - ant) / atr); add("contexto", "vs_abre_dia", (c - o.groupby(dia).transform("first")) / atr)
    # 8) formações de velas (tamanho, pavios, gaps, engolfos, estrelas...)
    cabs = corpo.abs(); tam = pd.Series(np.digitize(cabs.fillna(0).to_numpy(), [0.25, 0.6, 1.2, 2.0]), index=d.index).astype(float)      # 0 muito pequena .. 4 muito grande
    add("formacoes", "tam_corpo", tam); add("formacoes", "tam_ant", tam.shift(1)); add("formacoes", "tam_ant2", tam.shift(2))
    rel = (rng / rng.rolling(20).mean().clip(lower=1e-9)); add("formacoes", "tam_range", pd.Series(np.digitize(rel.fillna(1).to_numpy(), [0.5, 0.9, 1.4, 2.2]), index=d.index).astype(float))
    cb = (c - o).abs(); pu = (h - np.maximum(o, c)); pl = (np.minimum(o, c) - l); cbm = cb.clip(lower=1e-9)
    verde, verm = (c > o), (c < o); verde1, verm1 = verde.shift(1, fill_value=False), verm.shift(1, fill_value=False)
    add("formacoes", "doji", (cb <= 0.1 * rng).astype(int)); add("formacoes", "doji_lapide", ((cb <= 0.1 * rng) & (pu >= 0.6 * rng)).astype(int)); add("formacoes", "doji_libelula", ((cb <= 0.1 * rng) & (pl >= 0.6 * rng)).astype(int))
    add("formacoes", "pin_baixa_pavio_sup", ((pu >= 2 * cbm) & (pl <= 0.5 * cbm)).astype(int)); add("formacoes", "pin_alta_pavio_inf", ((pl >= 2 * cbm) & (pu <= 0.5 * cbm)).astype(int))
    sobe3, desce3 = (c - c.shift(3)) > 0, (c - c.shift(3)) < 0
    add("formacoes", "estrela_cadente", (((pu >= 2 * cbm) & (pl <= 0.5 * cbm)) & sobe3).astype(int)); add("formacoes", "martelo", (((pl >= 2 * cbm) & (pu <= 0.5 * cbm)) & desce3).astype(int))
    add("formacoes", "marubozu", (cb >= 0.9 * rng).astype(int)); add("formacoes", "pião", ((cb <= 0.3 * rng) & (pu >= 0.3 * rng) & (pl >= 0.3 * rng)).astype(int))
    gp = (o - c.shift(1)) / atr; add("formacoes", "gap_cls", pd.Series(np.digitize(gp.fillna(0).to_numpy(), [-1.0, -0.3, 0.3, 1.0]), index=d.index).astype(float))     # 0 gap baixa grande .. 4 gap alta grande
    add("formacoes", "engolfo_alta", (verm1 & verde & (o <= c.shift(1)) & (c >= o.shift(1))).astype(int)); add("formacoes", "engolfo_baixa", (verde.shift(1, fill_value=False) & verm & (o >= c.shift(1)) & (c <= o.shift(1))).astype(int))
    mxc, mnc = np.maximum(o, c), np.minimum(o, c); add("formacoes", "engolfa_2_anteriores", ((mxc >= np.maximum(mxc.shift(1), mxc.shift(2))) & (mnc <= np.minimum(mnc.shift(1), mnc.shift(2))) & (cb > cb.shift(1))).astype(int))
    add("formacoes", "harami", ((mxc < mxc.shift(1)) & (mnc > mnc.shift(1))).astype(int)); add("formacoes", "inside_bar", ((h < h.shift(1)) & (l > l.shift(1))).astype(int)); add("formacoes", "outside_bar", ((h > h.shift(1)) & (l < l.shift(1))).astype(int))
    add("formacoes", "tres_soldados", (verde & verde.shift(1, fill_value=False) & verde.shift(2, fill_value=False) & (c > c.shift(1)) & (c.shift(1) > c.shift(2)) & (tam >= 2) & (tam.shift(1) >= 2)).astype(int))
    add("formacoes", "tres_corvos", (verm & verm1 & verm.shift(2, fill_value=False) & (c < c.shift(1)) & (c.shift(1) < c.shift(2)) & (tam >= 2) & (tam.shift(1) >= 2)).astype(int))
    add("formacoes", "estrela_manha", (verm.shift(2, fill_value=False) & (tam.shift(2) >= 2) & (tam.shift(1) <= 1) & verde & (c > (o.shift(2) + c.shift(2)) / 2)).astype(int)); add("formacoes", "estrela_noite", (verde.shift(2, fill_value=False) & (tam.shift(2) >= 2) & (tam.shift(1) <= 1) & verm & (c < (o.shift(2) + c.shift(2)) / 2)).astype(int))
    add("formacoes", "piercing", (verm1 & verde & (o < c.shift(1)) & (c > (o.shift(1) + c.shift(1)) / 2) & (c < o.shift(1))).astype(int)); add("formacoes", "nuvem_negra", (verde.shift(1, fill_value=False) & verm & (o > c.shift(1)) & (c < (o.shift(1) + c.shift(1)) / 2) & (c > o.shift(1))).astype(int))
    add("formacoes", "pinca_topo", ((h - h.shift(1)).abs() <= 0.05 * atr).astype(int) * (verde.shift(1, fill_value=False) & verm).astype(int)); add("formacoes", "pinca_fundo", ((l - l.shift(1)).abs() <= 0.05 * atr).astype(int) * (verm1 & verde).astype(int))
    add("formacoes", "escada_alta_crescente", (verde & verde1 & verde.shift(2, fill_value=False) & (tam > tam.shift(1)) & (tam.shift(1) > tam.shift(2))).astype(int)); add("formacoes", "escada_baixa_crescente", (verm & verm1 & verm.shift(2, fill_value=False) & (tam > tam.shift(1)) & (tam.shift(1) > tam.shift(2))).astype(int))
    add("formacoes", "alta_encolhendo", (verde & verde1 & verde.shift(2, fill_value=False) & (tam < tam.shift(1)) & (tam.shift(1) < tam.shift(2))).astype(int)); add("formacoes", "baixa_encolhendo", (verm & verm1 & verm.shift(2, fill_value=False) & (tam < tam.shift(1)) & (tam.shift(1) < tam.shift(2))).astype(int))
    add("formacoes", "pequena_media_engolfa_alta", (verde & verde1 & (tam.shift(1) <= 2) & (tam.shift(2) <= 1) & (c > h.shift(1)) & (c > h.shift(2))).astype(int)); add("formacoes", "pequena_media_engolfa_baixa", (verm & verm1 & (tam.shift(1) <= 2) & (tam.shift(2) <= 1) & (c < l.shift(1)) & (c < l.shift(2))).astype(int))
    add("formacoes", "rompe_max2", (c > np.maximum(h.shift(1), h.shift(2))).astype(int)); add("formacoes", "rompe_min2", (c < np.minimum(l.shift(1), l.shift(2))).astype(int)); add("formacoes", "rompe_max5", (c > h.shift(1).rolling(5).max()).astype(int)); add("formacoes", "rompe_min5", (c < l.shift(1).rolling(5).min()).astype(int))
    add("formacoes", "corpo_vs_media5", cb / cb.shift(1).rolling(5).mean().clip(lower=1e-9))
    # 9) famílias populares (MHI, milhão, torres gêmeas...: o sistema testa todas as combinações com a posição do minuto no bloco de 5)
    for nn in (3, 5, 7, 11): add("conhecidas", f"maioria_verde_{nn}", (cor.rolling(nn).sum() * 2 > nn).astype(float).where(cor.rolling(nn).sum().notna()))
    for lg in (5, 10, 15, 20, 30, 60): add("conhecidas", f"cor_gemea_{lg}", cor.shift(lg))
    X = pd.DataFrame(X).astype(np.float32)
    return X, G, cor

def mascara_valida(d, X):
    """linha serve se: sem NaN, vela anterior colada (sem buracos de fim de semana nos últimos 100 min)"""
    tmin = d["datetime"].to_numpy("datetime64[m]").astype(np.int64); ok = ~np.isnan(X.to_numpy()).any(axis=1)
    gap = np.zeros(len(d), bool); gap[1:] = (tmin[1:] - tmin[:-1]) > 5
    recente = pd.Series(gap.astype(int)).rolling(100, min_periods=1).sum().to_numpy() == 0
    return ok & recente
