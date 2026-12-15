"""Genoma de estrategia: familia + parametros + saidas. Gera sinais SOMENTE com barras fechadas
(sinal da barra i vale a partir da barra i+1). Identidade por hash canonico (anti-duplicata)."""
import hashlib
import json
from dataclasses import dataclass, field, asdict
import numpy as np
import bootstrap  # noqa

SESSIONS = [(0, 24), (7, 16), (12, 21), (7, 21), (13, 20), (0, 8)]   # janelas UTC [h0,h1)
TFS = ["M5", "M15", "M30", "H1"]

# nome: (lo, hi, tipo, passo)
PARAM_SPACE = {
    "trend_pullback": {"ema_f": (10, 60, int, 5), "ema_s": (80, 300, int, 20), "rsi_n": (7, 21, int, 2),
                       "rsi_lvl": (30, 45, int, 3)},
    "breakout": {"n": (10, 100, int, 5), "ema_t": (0, 250, int, 25)},
    "mean_reversion": {"n": (10, 50, int, 5), "k": (1.5, 3.0, float, 0.25), "rsi_n": (2, 14, int, 2),
                       "rsi_x": (10, 30, int, 5)},
    "momentum": {"fast": (8, 20, int, 2), "slow": (21, 50, int, 5), "sig": (5, 12, int, 1),
                 "ema_t": (50, 200, int, 25)},
    "price_action": {"ema_t": (50, 200, int, 25), "body": (0.3, 1.0, float, 0.1)},
}
EXIT_SPACE = {"sl_atr": (1.0, 4.0, float, 0.25), "tp_rr": (0.8, 3.0, float, 0.2), "atr_n": (10, 20, int, 5)}
MAX_HOLD = [6, 12, 24, 48]

HYPOTHESES = {
    "trend_pullback": "Em tendencia (EMA rapida acima/abaixo da lenta), recuos medidos pelo RSI e retomada "
                      "oferecem entradas a favor da tendencia com risco curto.",
    "breakout": "Rompimento da maxima/minima das ultimas N barras indica expansao de volatilidade que tende "
                "a continuar por algumas barras.",
    "mean_reversion": "Fechamentos fora das Bandas de Bollinger com RSI extremo tendem a reverter a media "
                      "no curto prazo em regimes laterais.",
    "momentum": "Cruzamento MACD/sinal a favor da EMA longa captura aceleracao de preco.",
    "price_action": "Candle de engolfo a favor da tendencia sinaliza retomada com corpo relevante em ATR.",
}


@dataclass
class Genome:
    family: str
    tf: str
    p: dict
    sl_atr: float = 2.0
    tp_rr: float = 1.5
    atr_n: int = 14
    max_hold: int = 12
    session: int = 0
    meta: dict = field(default_factory=dict)  # linhagem; fora do hash

    def key(self):
        d = asdict(self)
        d.pop("meta")
        d["p"] = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in sorted(self.p.items())}
        return json.dumps(d, sort_keys=True)

    def hash(self):
        return hashlib.sha1(self.key().encode()).hexdigest()[:16]

    def to_dict(self):
        return asdict(self)

    @staticmethod
    def from_dict(d):
        return Genome(**d)

    def describe(self):
        return (f"[{self.family} {self.tf}] {HYPOTHESES[self.family]} Params={self.p}; "
                f"SL={self.sl_atr}xATR({self.atr_n}), TP={self.tp_rr}R, saida por tempo={self.max_hold} barras, "
                f"sessao UTC={SESSIONS[self.session]}.")


def repair(g):
    p = g.p
    if g.family == "trend_pullback" and p["ema_f"] >= p["ema_s"]:
        p["ema_s"] = p["ema_f"] + 40
    if g.family == "momentum" and p["fast"] >= p["slow"]:
        p["slow"] = p["fast"] + 5
    return g


def _signals_raw(g, cache):
    """sinal de decisao na barra i (usa fechamento de i). +1/-1/0."""
    b = cache.b
    c = b["close"]
    p = g.p
    n = len(c)
    sig = np.zeros(n, dtype=np.int8)
    if g.family == "trend_pullback":
        ef, es = cache.get("ema", p["ema_f"]), cache.get("ema", p["ema_s"])
        r = cache.get("rsi", p["rsi_n"])
        up, dn = ef > es, ef < es
        lvl = p["rsi_lvl"]
        r1 = np.roll(r, 1)
        sig[(up) & (r1 < lvl) & (r >= lvl)] = 1
        sig[(dn) & (r1 > 100 - lvl) & (r <= 100 - lvl)] = -1
    elif g.family == "breakout":
        hh, ll = cache.get("hh", p["n"]), cache.get("ll", p["n"])
        long_ok = c > hh
        short_ok = c < ll
        if p["ema_t"] > 0:
            e = cache.get("ema", p["ema_t"])
            long_ok &= c > e
            short_ok &= c < e
        sig[long_ok] = 1
        sig[short_ok] = -1
    elif g.family == "mean_reversion":
        m, s = cache.get("bb", p["n"])
        r = cache.get("rsi", p["rsi_n"])
        sig[(c < m - p["k"] * s) & (r < p["rsi_x"])] = 1
        sig[(c > m + p["k"] * s) & (r > 100 - p["rsi_x"])] = -1
    elif g.family == "momentum":
        m, s = cache.get("macd", p["fast"], p["slow"], p["sig"])
        e = cache.get("ema", p["ema_t"])
        m1, s1 = np.roll(m, 1), np.roll(s, 1)
        sig[(m1 <= s1) & (m > s) & (c > e)] = 1
        sig[(m1 >= s1) & (m < s) & (c < e)] = -1
    elif g.family == "price_action":
        o = b["open"]
        a = cache.get("atr", g.atr_n)
        e = cache.get("ema", p["ema_t"])
        o1, c1 = np.roll(o, 1), np.roll(c, 1)
        body = np.abs(c - o)
        big = body >= p["body"] * a
        sig[(c > o) & (c1 < o1) & (c > o1) & (o < c1) & big & (c > e)] = 1
        sig[(c < o) & (c1 > o1) & (c < o1) & (o > c1) & big & (c < e)] = -1
    sig[0] = 0
    return sig


def build_signals(g, cache):
    """Retorna (sig, sl_dist, tp_dist) alinhados por barra DE EXECUCAO (decisao em i -> execucao em i+1).
    Distancias em PONTOS. NaN em indicador => sem sinal."""
    b = cache.b
    n = len(b["close"])
    raw = _signals_raw(g, cache)
    a = cache.get("atr", g.atr_n)
    raw[np.isnan(a)] = 0
    # filtro de sessao pela hora UTC da barra de execucao
    hours = ((b["time"] // 3_600_000) % 24).astype(np.int64)
    h0, h1 = SESSIONS[g.session]
    sess_ok = (hours >= h0) & (hours < h1)
    sig = np.zeros(n, dtype=np.int8)
    sig[1:] = raw[:-1]
    sig[~sess_ok] = 0
    sl = np.zeros(n)
    sl[1:] = a[:-1] * g.sl_atr
    sl = np.nan_to_num(sl)
    tp = sl * g.tp_rr
    return sig, sl, tp
