"""Ideias de estrategia por LLM (opcional). Ative definindo a variavel de ambiente ANTHROPIC_API_KEY (NAO cole a chave em chats/arquivos).
A cada 90 s pede ao modelo 8 estrategias novas no formato JSON da fabrica; elas entram na fila e passam pelo MESMO funil de filtros."""
import os, json, threading, time, urllib.request
import engine
def ask(n=8):
    fams = {k: {p: [a, z] for p, (a, z, t) in v.items()} for k, v in engine.FAMS.items()}
    filt = [k for k in engine.data().F if k != "sem filtro"]
    prompt = (f"Voce gera estrategias de trading para XAUUSD M5. Responda SOMENTE um JSON (lista de {n} objetos) com campos fam, p, filters, tp, sl. "
              f"Familias e faixas de parametros: {json.dumps(fams)}. Filtros permitidos (0 a 2): {filt}. tp em {engine.TPS}, sl em {engine.SLS}. Seja diverso e criativo, evite repetir.")
    import meurobo; provs = meurobo.ai_providers()
    if not provs: return []          # todos desligados (sem saldo/cota): espera e tenta de novo depois
    prov = provs[int(time.time() // 90) % len(provs)]
    txt = meurobo.ai_call(prov, prompt); return json.loads(txt[txt.index("["):txt.rindex("]") + 1])
def start(F):
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("GEMINI_API_KEY")): print("LLM: desligado (defina ANTHROPIC_API_KEY para ligar)"); return
    def loop():
        while True:
            try:
                ideas = ask()
                if ideas: F.inject(ideas); F.log(-1, "llm", "LLM enviou novas ideias para a fila")
            except Exception as e: F.log(-1, "erro", f"LLM: {e!r}")
            time.sleep(90)
    threading.Thread(target=loop, daemon=True).start()
