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
    X = pd.DataFrame(X).astype(np.float32)
    return X, G, cor

def mascara_valida(d, X):
    """linha serve se: sem NaN, vela anterior colada (sem buracos de fim de semana nos últimos 100 min)"""
    tmin = d["datetime"].to_numpy("datetime64[m]").astype(np.int64); ok = ~np.isnan(X.to_numpy()).any(axis=1)
    gap = np.zeros(len(d), bool); gap[1:] = (tmin[1:] - tmin[:-1]) > 5
    recente = pd.Series(gap.astype(int)).rolling(100, min_periods=1).sum().to_numpy() == 0
    return ok & recente
