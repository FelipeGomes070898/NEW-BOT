"""Duas IAs trabalhando junto com a fabrica (opcional):
  * Claude Sonnet (Anthropic)  -> EXPLORA: propoe hipoteses novas, diferentes do que ja foi testado.
  * Gemini (Google, o melhor modelo disponivel na SUA chave) -> REFINA: variacoes dos melhores robos, corrigindo fraquezas.
As IAs so PROPOEM. Toda ideia entra na fila e passa pelo MESMO funil de filtros (treino, validacao, conta, robustez, ticks reais).
Nenhuma IA aprova robo: a aprovacao e por regras estatisticas independentes.
Chaves: variaveis de ambiente ANTHROPIC_API_KEY e GEMINI_API_KEY (no Colab: Secrets). NUNCA cole chaves em chats/arquivos; este modulo nao as imprime nem as registra."""
import os, re, json, threading, time, urllib.request, urllib.error
import engine

CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", os.environ.get("LLM_MODEL", "claude-sonnet-5-5"))   # so Sonnet
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta"
INTERVAL = int(os.environ.get("AI_INTERVAL", "90"))
_BAD = re.compile(r"image|tts|live|audio|embed|vision|robot|computer|customtools|learnlm|aqa|nano|banana|veo|imagen|exp", re.I)

def pick_gemini(models):
    """escolhe do ListModels os melhores modelos de texto Gemini, do melhor para o pior (versao mais nova; pro > flash > flash-lite; estavel > preview)"""
    out = []
    for m in models:
        name = m.get("name", "")
        if "generateContent" not in (m.get("supportedGenerationMethods") or []): continue
        r = re.match(r"^models/gemini-(\d+(?:\.\d+)*)-(pro|flash)(-lite)?(.*)$", name)
        if not r or _BAD.search(r.group(4) or "") : continue
        ver = tuple(int(x) for x in r.group(1).split(".")); tier = 1 if r.group(3) else (3 if r.group(2) == "pro" else 2)
        out.append(((ver, tier, 0 if "preview" in (r.group(4) or "") else 1), name[len("models/"):]))
    return [n for _, n in sorted(out, reverse=True)]

def _post(url, headers, body, timeout=120):
    req = urllib.request.Request(url, method="POST", headers=dict(headers, **{"content-type": "application/json"}), data=json.dumps(body).encode())
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())

def _json_list(txt):
    return json.loads(txt[txt.index("["):txt.rindex("]") + 1])

def _prompt(F, role, n=8):
    fams = {k: {p: [a, z] for p, (a, z, t) in engine.FAMS[k].items()} for k in engine.sel_fams()}
    filt = engine.sel_filters(); gm = {"only": " Use SEMPRE o campo grid.", "never": " NAO use o campo grid."}.get(engine.grid_mode(), "")
    with F.lock: elite = [dict(R=round(float(r), 3), spec=sp) for r, sp in F.elite[:6]]; hall = [h["name"] for h in F.hall[-5:]]; cnt = dict(F.counts)
    ctx = f"Situacao da fabrica: {json.dumps(cnt)}. Aprendizado: {json.dumps(F.learn_view())}. Melhores no treino: {json.dumps(elite, default=str)}. Ja aprovados: {hall}."
    task = ("EXPLORE: proponha hipoteses NOVAS e diversas, longe das ja testadas; combine familias e filtros de formas incomuns." if role == "claude"
            else "REFINE: proponha variacoes dos MELHORES robos acima, corrigindo fraquezas provaveis (overfitting, horarios ruins, stop/alvo desbalanceados).")
    return (f"Voce ajuda a gerar estrategias de trading para XAUUSD M5. Responda SOMENTE um JSON (lista de {n} objetos) com campos fam, p, filters, tp, sl (e opcional grid). "
            f"Familias e faixas de parametros: {json.dumps(fams)}. Filtros permitidos (0 a 2): {filt}. tp em {engine.sel_tps()}, sl em {engine.sel_sls()}.{gm} {task} {ctx} "
            "Voce apenas propoe: cada ideia sera testada em dados historicos reais e voce nao aprova nada.")

def ask_claude(F):
    r = _post("https://api.anthropic.com/v1/messages", {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
              {"model": CLAUDE_MODEL, "max_tokens": 3000, "messages": [{"role": "user", "content": _prompt(F, "claude")}]})
    return _json_list("".join(b.get("text", "") for b in r["content"])), CLAUDE_MODEL

_GEM = {"models": None}
def _gemini_models():
    if _GEM["models"]: return _GEM["models"]
    forced = os.environ.get("GEMINI_MODEL")
    if forced: _GEM["models"] = [forced]; return _GEM["models"]
    key = os.environ["GEMINI_API_KEY"]; models, tok = [], ""
    for _ in range(5):
        req = urllib.request.Request(f"{GEMINI_API}/models?pageSize=200" + (f"&pageToken={tok}" if tok else ""), headers={"x-goog-api-key": key})
        d = json.loads(urllib.request.urlopen(req, timeout=60).read()); models += d.get("models", []); tok = d.get("nextPageToken", "")
        if not tok: break
    _GEM["models"] = pick_gemini(models)[:4]
    if not _GEM["models"]: raise RuntimeError("nenhum modelo Gemini de texto disponivel nessa chave")
    return _GEM["models"]

def ask_gemini(F):
    last = None
    for m in list(_gemini_models()):
        try:
            r = _post(f"{GEMINI_API}/models/{m}:generateContent", {"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
                      {"contents": [{"parts": [{"text": _prompt(F, "gemini")}]}], "generationConfig": {"temperature": 0.9, "maxOutputTokens": 8000}}, timeout=180)
            txt = "".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"] if not p.get("thought"))
            return _json_list(txt), m
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 403, 404) and len(_GEM["models"]) > 1: _GEM["models"].remove(m); continue   # modelo indisponivel nessa chave: tenta o proximo melhor
            raise
    raise last

PROV = {"claude": dict(key="ANTHROPIC_API_KEY", label="Claude Sonnet", fn=ask_claude, origem="IA Claude"),
        "gemini": dict(key="GEMINI_API_KEY", label="Gemini", fn=ask_gemini, origem="IA Gemini")}

def toggle(F, who, on):
    if F.ai.get(who, {}).get("has_key"): F.ai[who]["on"] = bool(on)

def _loop(F, who, delay):
    P = PROV[who]; st = F.ai[who]; time.sleep(delay)
    while not F.stop:
        if st.get("on") and len(F.queue) < 40:
            try:
                ideas, model = P["fn"](F); n = F.inject(ideas, P["origem"])
                st.update(model=model, sent=st.get("sent", 0) + n, last=time.strftime("%H:%M:%S"), status="ok", erro="")
                F.log(-1, "llm", f"{P['label']} ({model}) enviou {n} ideia(s) nova(s) para a fila")
            except urllib.error.HTTPError as e: st.update(status="erro", erro=f"HTTP {e.code}"); F.log(-1, "erro", f"{P['label']}: HTTP {e.code}")
            except Exception as e: st.update(status="erro", erro=type(e).__name__); F.log(-1, "erro", f"{P['label']}: {type(e).__name__}")   # nunca registra detalhes (podem conter a chave)
        time.sleep(INTERVAL)

def start(F):
    for i, (who, P) in enumerate(PROV.items()):
        have = bool(os.environ.get(P["key"]))
        F.ai[who] = dict(label=P["label"], on=have, has_key=have, model=CLAUDE_MODEL if who == "claude" else (os.environ.get("GEMINI_MODEL") or "automatico"), sent=0, status="ligada" if have else "sem chave", erro="")
        if have: threading.Thread(target=_loop, args=(F, who, 5 + i * INTERVAL // 2), daemon=True).start()
        else: print(f"IA {P['label']}: desligada (defina {P['key']})")
