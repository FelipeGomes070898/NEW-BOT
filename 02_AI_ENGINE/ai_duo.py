"""Duas IAs trabalhando juntas: Claude (Sonnet) e Gemini (melhor modelo disponivel na sua chave).
Papeis: (1) PROPOR genomas e hipoteses a partir de resultados IN-SAMPLE; (2) REVISAR cruzado (cada IA critica
as propostas da outra e pode vetar); (3) PARECER pos-execucao sobre os finalistas (somente relatorio).
Regras: a IA nunca aprova robo; nunca recebe dados de validacao/cofre; nunca e chamada por backtest (so em lotes)."""
import json
import os
import re
import time
import bootstrap  # noqa
import strategy_spec as ss

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
SYSTEM = ("Voce e pesquisador quantitativo de XAUUSD (ouro) em conta pequena (US$ 1.000, risco 1% por operacao). "
          "Responda SOMENTE com JSON valido, sem texto fora do JSON. Hipoteses e razoes em portugues, curtas. "
          "Nao ha garantia de vantagem estatistica: priorize hipoteses economicamente plausiveis e evite "
          "ajuste excessivo (parametros ultra-especificos).")


class AIError(Exception):
    pass


def _post(url, headers, body, timeout):
    import requests
    r = requests.post(url, headers=headers, json=body, timeout=timeout)
    if r.status_code != 200:
        raise AIError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def _get(url, headers, timeout):
    import requests
    r = requests.get(url, headers=headers, timeout=timeout)
    if r.status_code != 200:
        raise AIError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


class Http:       # trocavel nos testes
    post = staticmethod(_post)
    get = staticmethod(_get)


# ------------------------------------------------------------------ clientes
class Claude:
    name = "claude"

    def __init__(self, key, model="claude-sonnet-5-5", timeout=120, http=Http):
        self.key, self.model, self.timeout, self.http = key, model, timeout, http
        self.usage = {"calls": 0, "in": 0, "out": 0, "errors": 0}

    def ask(self, system, user, max_tokens=4000):
        j = self.http.post(ANTHROPIC_URL, {"x-api-key": self.key, "anthropic-version": "2023-06-01",
                                           "content-type": "application/json"},
                           {"model": self.model, "max_tokens": max_tokens, "system": system,
                            "messages": [{"role": "user", "content": user}]}, self.timeout)
        self.usage["calls"] += 1
        u = j.get("usage", {})
        self.usage["in"] += u.get("input_tokens", 0)
        self.usage["out"] += u.get("output_tokens", 0)
        return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")


_EXCLUDE = re.compile(r"image|tts|audio|live|embed|robot|computer|omni|banana|veo|imagen|aqa|gemma|customtools|"
                      r"vision-only|learnlm|translate|native", re.I)


def rank_gemini(models):
    """models: itens do ListModels. Retorna nomes (sem 'models/') do melhor para o pior.
    Criterio: maior versao > nivel (ultra>pro>sem rotulo>flash>lite) > estavel antes de preview > maior limite de saida."""
    out = []
    for m in models:
        name = m.get("name", "").replace("models/", "")
        if not name.startswith("gemini") or _EXCLUDE.search(name):
            continue
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
        ver = float(v.group(1)) if v else 0.0
        tier = (4 if "ultra" in name else 3 if "pro" in name else 0.5 if "lite" in name else
                1 if "flash" in name else 2.5)
        pre = 0 if re.search(r"preview|exp|latest", name) else 1
        out.append(((ver, tier, pre, m.get("outputTokenLimit", 0)), name))
    return [n for _, n in sorted(out, reverse=True)]


class Gemini:
    name = "gemini"

    def __init__(self, key, model="auto", timeout=120, http=Http):
        self.key, self.model, self.timeout, self.http = key, model, timeout, http
        self.candidates = []
        self.usage = {"calls": 0, "in": 0, "out": 0, "errors": 0}

    def _h(self):
        return {"x-goog-api-key": self.key, "content-type": "application/json"}

    def discover(self):
        """Lista os modelos da SUA chave e escolhe o melhor que responde. Fonte da verdade = a API."""
        models, tok = [], None
        for _ in range(5):
            url = f"{GEMINI_BASE}/models?pageSize=200" + (f"&pageToken={tok}" if tok else "")
            j = self.http.get(url, self._h(), self.timeout)
            models += j.get("models", [])
            tok = j.get("nextPageToken")
            if not tok:
                break
        self.candidates = rank_gemini(models)
        if not self.candidates:
            raise AIError("nenhum modelo Gemini com generateContent nesta chave")
        if self.model != "auto":
            return self.model
        for cand in self.candidates[:4]:          # sonda os melhores ate um responder
            self.model = cand
            try:
                self.ask("Responda apenas {\"ok\":true}", "ping", 50)
                self.usage["calls"] -= 1
                return cand
            except AIError:
                continue
        raise AIError("nenhum dos melhores modelos respondeu (cota/permissao?)")

    def ask(self, system, user, max_tokens=4000):
        j = self.http.post(f"{GEMINI_BASE}/models/{self.model}:generateContent", self._h(),
                           {"systemInstruction": {"parts": [{"text": system}]},
                            "contents": [{"role": "user", "parts": [{"text": user}]}],
                            "generationConfig": {"responseMimeType": "application/json",
                                                 "maxOutputTokens": max(max_tokens, 4000) * 2}}, self.timeout)
        self.usage["calls"] += 1
        u = j.get("usageMetadata", {})
        self.usage["in"] += u.get("promptTokenCount", 0)
        self.usage["out"] += u.get("candidatesTokenCount", 0)
        parts = (j.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))


# ------------------------------------------------------------------ utilitarios
def extract_json(text):
    t = text.strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.M).strip()
    try:
        return json.loads(t)
    except Exception:
        for o, c in (("{", "}"), ("[", "]")):
            if o in t and c in t:
                try:
                    return json.loads(t[t.index(o): t.rindex(c) + 1])
                except Exception:
                    pass
    raise AIError("resposta nao e JSON valido")


def _snap(v, spec):
    lo, hi, kind, st = spec
    v = min(max(float(v), lo), hi)
    v = lo + round((v - lo) / st) * st
    v = min(max(v, lo), hi)
    return int(round(v)) if kind is int else round(v, 6)


def sanitize_genome(d, origin):
    """Valida e ajusta um genoma proposto por IA: familia conhecida, parametros dentro da faixa e do passo."""
    fam = d.get("family")
    if fam not in ss.PARAM_SPACE:
        raise ValueError("familia desconhecida")
    p = {}
    for k, spec in ss.PARAM_SPACE[fam].items():
        if k not in d.get("p", {}):
            raise ValueError(f"parametro ausente: {k}")
        p[k] = _snap(d["p"][k], spec)
    tf = d.get("tf")
    if tf not in ss.TFS:
        raise ValueError("tf invalido")
    ex = ss.EXIT_SPACE
    g = ss.Genome(family=fam, tf=tf, p=p, sl_atr=_snap(d["sl_atr"], ex["sl_atr"]), tp_rr=_snap(d["tp_rr"], ex["tp_rr"]),
                  atr_n=_snap(d["atr_n"], ex["atr_n"]), session=int(d["session"]) % len(ss.SESSIONS),
                  max_hold=min(ss.MAX_HOLD, key=lambda x: abs(x - int(d["max_hold"]))),
                  meta={"origin": origin, "hypothesis": str(d.get("hypothesis", ""))[:300]})
    return ss.repair(g)


def space_description():
    return {"familias": {f: {k: {"min": v[0], "max": v[1], "passo": v[3]} for k, v in sp.items()}
                         for f, sp in ss.PARAM_SPACE.items()},
            "saidas": {k: {"min": v[0], "max": v[1], "passo": v[3]} for k, v in ss.EXIT_SPACE.items()},
            "tf": ss.TFS, "session_idx_UTC": {i: s for i, s in enumerate(ss.SESSIONS)}, "max_hold": ss.MAX_HOLD,
            "formato_genoma": {"family": "str", "tf": "str", "p": "{parametros da familia}", "sl_atr": "float",
                               "tp_rr": "float", "atr_n": "int", "max_hold": "int", "session": "int",
                               "hypothesis": "str curta"}}


# ------------------------------------------------------------------ orquestracao
class AIDuo:
    def __init__(self, claude=None, gemini=None, run_dir=None, monitor=None, per_ai=15, max_tokens=4000):
        self.ais = [a for a in (claude, gemini) if a]
        self.run_dir, self.mon, self.per_ai, self.max_tokens = run_dir, monitor, per_ai, max_tokens
        self.fail_streak = {a.name: 0 for a in self.ais}
        self.stats = {a.name: {"proposed": 0, "accepted": 0, "vetoed": 0, "invalid": 0, "passed_screen": 0}
                      for a in self.ais}
        self.ideas = []
        self.origin_hashes = {a.name: set() for a in self.ais}
        if run_dir:
            os.makedirs(os.path.join(run_dir, "ai"), exist_ok=True)
        self._publish()

    @classmethod
    def from_env(cls, ai_cfg, run_dir=None, monitor=None, gemini_model=None, env=os.environ, http=Http):
        ck, gk = env.get("ANTHROPIC_API_KEY"), env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY")
        claude = Claude(ck, ai_cfg.get("claude_model", "claude-sonnet-5-5"), ai_cfg.get("timeout_s", 120), http) if ck else None
        gem = Gemini(gk, gemini_model or ai_cfg.get("gemini_model", "auto"), ai_cfg.get("timeout_s", 120), http) if gk else None
        duo = cls(claude, gem, run_dir, monitor, ai_cfg.get("proposals_per_ai", 15), ai_cfg.get("max_tokens", 4000))
        if gem:
            try:
                gem.discover()
            except Exception as e:
                duo._fail(gem, f"descoberta do modelo: {e}")
                duo.ais = [a for a in duo.ais if a is not gem]
        duo._publish()
        return duo

    def attach(self, monitor, run_dir):
        self.mon, self.run_dir = monitor, run_dir
        os.makedirs(os.path.join(run_dir, "ai"), exist_ok=True)
        self._publish()

    # ---- monitor
    def _publish(self):
        if not self.mon:
            return
        with self.mon.lock:
            self.mon.s["ai"] = {a.name: {"model": a.model, **a.usage, **self.stats[a.name],
                                         "active": self.fail_streak[a.name] < 3} for a in self._all()}
            self.mon.s["ai_ideas"] = self.ideas[-12:]
        self.mon.flush()

    def _all(self):
        return self.ais

    def _say(self, text):
        if self.mon:
            self.mon.event("ia", text)

    def _fail(self, ai, msg):
        ai.usage["errors"] += 1
        self.fail_streak[ai.name] = self.fail_streak.get(ai.name, 0) + 1
        self._say(f"{ai.name}: erro — {msg}"[:200])

    def _call(self, ai, user):
        if self.fail_streak.get(ai.name, 0) >= 3:
            return None
        for k in range(2):
            try:
                txt = ai.ask(SYSTEM, user, self.max_tokens)
                j = extract_json(txt)
                self.fail_streak[ai.name] = 0
                return j
            except Exception as e:  # noqa
                if k == 1:
                    self._fail(ai, repr(e))
                time.sleep(1.5)
        return None

    # ---- 1) propor
    def propose(self, gen, briefing, seen_hashes, cache_key=None):
        path = os.path.join(self.run_dir, "ai", f"gen{gen}.json") if self.run_dir else None
        if path and os.path.exists(path):                      # retomada: nao chama de novo
            with open(path) as f:
                saved = json.load(f)
            out = []
            for who, lst in saved["accepted"].items():
                for d in lst:
                    g = ss.Genome.from_dict(d)
                    self.origin_hashes.setdefault(who, set()).add(g.hash())
                    out.append(g)
            self._say(f"geracao {gen}: propostas das IAs recarregadas ({len(out)})")
            return out
        proposals = {}
        for ai in self.ais:
            user = json.dumps({"tarefa": f"Proponha {self.per_ai} genomas NOVOS e diversos (familias variadas), "
                               "coerentes com o espaco de busca, com uma hipotese curta cada. Tambem liste ate 3 "
                               "'ideias' de melhorias que exigiriam codigo novo (nao serao aplicadas automaticamente). "
                               'Formato: {"genomes":[...],"ideas":["..."]}',
                               "espaco": space_description(), "resultados_in_sample": briefing,
                               "regra": "Voce so ve resultados IN-SAMPLE. Nao ha dados de validacao/teste final."},
                              ensure_ascii=False)
            self._say(f"{ai.name} ({ai.model}) propondo robos para a geracao {gen + 1}…")
            j = self._call(ai, user)
            if not j:
                continue
            good, st = [], self.stats[ai.name]
            for d in (j.get("genomes") or [])[: self.per_ai * 2]:
                st["proposed"] += 1
                try:
                    g = sanitize_genome(d, ai.name)
                    h = g.hash()
                    if h in seen_hashes or any(h == x.hash() for x in good):
                        continue
                    good.append(g)
                except Exception:
                    st["invalid"] += 1
            proposals[ai.name] = good[: self.per_ai]
            for idea in (j.get("ideas") or [])[:3]:
                self.ideas.append({"by": ai.name, "gen": gen, "text": str(idea)[:300]})
        # ---- 2) revisao cruzada
        accepted = {a: list(gs) for a, gs in proposals.items()}
        for ai in self.ais:
            others = [(o, gs) for o, gs in proposals.items() if o != ai.name and gs]
            for oname, gs in others:
                items = [{"i": i, "genoma": {"family": g.family, "tf": g.tf, "p": g.p, "sl_atr": g.sl_atr,
                                              "tp_rr": g.tp_rr, "max_hold": g.max_hold, "session": g.session},
                          "hipotese": g.meta.get("hypothesis", "")} for i, g in enumerate(gs)]
                user = json.dumps({"tarefa": "Revise criticamente as propostas de outra IA. Para cada indice responda "
                                   "keep ou drop. Use drop apenas com razao forte: risco claro de overfitting, hipotese "
                                   "sem sentido para ouro, duplicata de ideia ja ruim nos resultados, custos que "
                                   'inviabilizam. Formato: {"reviews":[{"i":0,"verdict":"keep|drop","reason":"..."}]}',
                                   "propostas": items, "resultados_in_sample": briefing}, ensure_ascii=False)
                self._say(f"{ai.name} revisando as propostas de {oname}…")
                j = self._call(ai, user)
                if not j:
                    continue
                drops = {int(r["i"]): r.get("reason", "") for r in (j.get("reviews") or [])
                         if str(r.get("verdict", "")).lower() == "drop" and str(r.get("i", "")).isdigit()}
                keep = [g for i, g in enumerate(gs) if i not in drops]
                self.stats[oname]["vetoed"] += len(gs) - len(keep)
                accepted[oname] = keep
                for i, why in list(drops.items())[:3]:
                    self._say(f"{ai.name} vetou proposta de {oname}: {why}"[:200])
        flat = []
        for who, gs in accepted.items():
            self.stats[who]["accepted"] += len(gs)
            for g in gs:
                g.meta["origin"] = who
                self.origin_hashes[who].add(g.hash())
                flat.append(g)
        if path:
            with open(path, "w") as f:
                json.dump({"gen": gen, "accepted": {w: [g.to_dict() for g in gs] for w, gs in accepted.items()},
                           "ideas": self.ideas, "usage": {a.name: a.usage for a in self.ais}}, f, ensure_ascii=False, indent=1)
        self._say(f"geracao {gen + 1}: {len(flat)} robos propostos pelas IAs entram no teste in-sample")
        self._publish()
        return flat

    def note_screen_results(self, passed_hashes):
        for who, hs in self.origin_hashes.items():
            self.stats[who]["passed_screen"] = len(hs & set(passed_hashes))
        self._publish()

    # ---- 3) parecer (somente relatorio)
    def opinion(self, finalists, out_dir, run_id):
        """finalists: lista de dicts com resultados do COFRE. Resultado so vai para o relatorio:
        usar este parecer para gerar novas estrategias contaminaria o cofre."""
        if not finalists or not self.ais:
            return None
        parts = ["# Parecer das IAs — " + run_id, "",
                 "> Somente leitura. **Nao use este parecer para criar/ajustar robos no mesmo periodo**: o cofre ja foi "
                 "consumido; qualquer melhoria exige novo periodo de teste final.", ""]
        for ai in self.ais:
            j = self._call(ai, json.dumps({"tarefa": "Escreva um parecer tecnico por estrategia: pontos fortes, riscos "
                                           "(overfitting, custos, regime de mercado), o que verificar no Strategy Tester "
                                           "do MT5 e o que NAO concluir. Seja cetico. Formato: "
                                           '{"pareceres":[{"hash":"","faixa":"","analise":"","riscos":[""],"checar_no_mt5":[""]}],'
                                           '"geral":""}', "finalistas": finalists}, ensure_ascii=False))
            parts += [f"## {ai.name} ({ai.model})", ""]
            if not j:
                parts += ["_sem resposta_", ""]
                continue
            for p in j.get("pareceres", []):
                parts += [f"### {p.get('hash')} — faixa {p.get('faixa')}", str(p.get("analise", "")), "",
                          "Riscos: " + "; ".join(map(str, p.get("riscos", []))),
                          "Checar no MT5: " + "; ".join(map(str, p.get("checar_no_mt5", []))), ""]
            parts += ["**Geral:** " + str(j.get("geral", "")), ""]
        if self.ideas:
            parts += ["## Ideias que exigem codigo novo (nao aplicadas)", *[f"- ({i['by']}) {i['text']}" for i in self.ideas], ""]
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, f"parecer_ia_{run_id}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(parts))
        self._publish()
        return path


def build_briefing(is_rows, max_top=15):
    """Resumo SOMENTE in-sample: melhores, desempenho por familia e motivos de reprovacao."""
    import scoring
    ok = []
    fam, why = {}, {}
    for h, (gd, m) in is_rows.items():
        f = scoring.fitness(m, 20)
        s = fam.setdefault(gd["family"], {"testados": 0, "passaram": 0})
        s["testados"] += 1
        if f is None:
            r = ("erro" if m.get("error") else "sem operacoes" if m.get("n_trades", 0) < 1 else
                 "nao lucra apos custos" if m.get("net", 0) <= 0 or m.get("pf", 0) <= 1 else "poucas operacoes")
            why[r] = why.get(r, 0) + 1
        else:
            s["passaram"] += 1
            ok.append((f, gd, m))
    ok.sort(key=lambda x: -x[0])
    return {"n_testados": len(is_rows), "por_familia": fam, "motivos_reprovacao": why,
            "melhores": [{"genoma": {k: gd[k] for k in ("family", "tf", "p", "sl_atr", "tp_rr", "atr_n", "max_hold", "session")},
                          "nota": round(f, 2), "pf": round(m["pf"], 2), "ops": m["n_trades"],
                          "dd_pct": round(m["max_dd_pct"], 1), "liquido_usd": round(m["net"], 1)}
                         for f, gd, m in ok[:max_top]]}
