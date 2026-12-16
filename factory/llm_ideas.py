"""Ideias de estrategia por LLM (opcional). Ative definindo a variavel de ambiente ANTHROPIC_API_KEY (NAO cole a chave em chats/arquivos).
A cada 90 s pede ao modelo 8 estrategias novas no formato JSON da fabrica; elas entram na fila e passam pelo MESMO funil de filtros."""
import os, json, threading, time, urllib.request
import engine
def ask(n=8):
    key = os.environ["ANTHROPIC_API_KEY"]; fams = {k: {p: [a, z] for p, (a, z, t) in v.items()} for k, v in engine.FAMS.items()}
    filt = [k for k in engine.data().F if k != "sem filtro"]
    prompt = (f"Voce gera estrategias de trading para XAUUSD M5. Responda SOMENTE um JSON (lista de {n} objetos) com campos fam, p, filters, tp, sl. "
              f"Familias e faixas de parametros: {json.dumps(fams)}. Filtros permitidos (0 a 2): {filt}. tp em {engine.TPS}, sl em {engine.SLS}. Seja diverso e criativo, evite repetir.")
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", method="POST", headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        data=json.dumps({"model": os.environ.get("LLM_MODEL", "claude-haiku-5-5"), "max_tokens": 2000, "messages": [{"role": "user", "content": prompt}]}).encode())
    txt = json.loads(urllib.request.urlopen(req, timeout=60).read())["content"][0]["text"]; return json.loads(txt[txt.index("["):txt.rindex("]") + 1])
def start(F):
    if not os.environ.get("ANTHROPIC_API_KEY"): print("LLM: desligado (defina ANTHROPIC_API_KEY para ligar)"); return
    def loop():
        while True:
            try: F.inject(ask()); F.log(-1, "llm", "LLM enviou novas ideias para a fila")
            except Exception as e: F.log(-1, "erro", f"LLM: {e!r}")
            time.sleep(90)
    threading.Thread(target=loop, daemon=True).start()
