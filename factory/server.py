"""Servidor local: painel web em tempo real. Uso: python server.py [porta]   ->  http://localhost:8765"""
import json, sys, os, threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import engine
HERE = os.path.dirname(os.path.abspath(__file__))
def _arg(name, default):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv): return sys.argv[i + 1]
        if a.startswith(name + "="): return a.split("=", 1)[1]
    return default
TOTAL = os.cpu_count() or 1
_c = str(_arg("--cores", os.environ.get("FAB_CORES", "auto"))).lower()
CORES = max(1, min(TOTAL - 1 if (_c == "auto" or not _c.isdigit()) and TOTAL > 1 else (int(_c) if _c.isdigit() else 1), TOTAL))   # padrao "auto": total - 1 (8 -> 7); muda depois pelo painel
HOST = _arg("--host", os.environ.get("FAB_HOST", "127.0.0.1"))
F = engine.Factory(max(10, TOTAL), procs=CORES)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode("utf-8"); self.send_response(code); self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path in ("/", "/index.html"): return self.send(200, open(os.path.join(HERE, "static", "index.html"), "rb").read(), "text/html")
        if u.path == "/api/state": return self.send(200, json.dumps(F.snapshot(int(q.get("since", ["0"])[0])), default=lambda o: o.item() if hasattr(o, "item") else str(o)))
        if u.path == "/api/data":
            import dataupdate; return self.send(200, json.dumps(dict(dataupdate.STATUS, bars=engine.data().n), default=str))
        if u.path == "/api/data_set":
            import dataupdate
            for k, key in (("auto", "auto"), ("duka", "duka"), ("folder", "folder")):
                if k in q: dataupdate.STATUS[key] = q[k][0] == "1"
            if "now" in q: dataupdate.STATUS["agora"] = True; dataupdate.STATUS["aplicar"] = q.get("apply", ["0"])[0] == "1"
            return self.send(200, "{}")
        if u.path == "/api/options":
            groups = {"Indicadores e gatilhos": [k for k in engine.FAMS if k not in engine.CAT_FAM], "Candles / Price Action (engolfo, martelo, estrela, harami, doji...)": [k for k, c in engine.CAT_FAM.items() if c.startswith("Candles")], "Suporte, resistência, Fibonacci, canais, rompimentos": [k for k, c in engine.CAT_FAM.items() if c.startswith("Suporte")], "Horário, sessão e notícias": [k for k, c in engine.CAT_FAM.items() if c.startswith("Horario")], "Filtros (horário, sessão, tendência, volatilidade)": [k for k in engine.data().F if k != "sem filtro"]}
            return self.send(200, json.dumps(dict(groups=groups, tps=engine.TPS, sls=engine.SLS, sel=engine.SEL), ensure_ascii=False))
        if u.path == "/api/sel":
            try: engine.set_selection(json.loads(q.get("json", ["{}"])[0])); F.log(-1, "veredito", "seleção da pesquisa: " + ("AUTOMÁTICA (tudo + aprendizado)" if engine.SEL["auto"] else f"manual: {len(engine.sel_fams())} gatilhos, {len(engine.sel_filters())} filtros, TP {engine.sel_tps()}, SL {engine.sel_sls()}, grid {engine.grid_mode()}"))
            except Exception as e: return self.send(400, json.dumps({"erro": type(e).__name__}))
            return self.send(200, "{}")
        if u.path == "/api/set":
            if "pace" in q: F.pace = max(0.0, float(q["pace"][0]))
            if "paused" in q: F.paused = q["paused"][0] == "1"
            if "min_daily" in q: engine.CFG["min_daily"] = float(q["min_daily"][0])
            if "start" in q: engine.CFG["start"] = float(q["start"][0])
            if "target" in q: F.target_meta = int(q["target"][0])
            if "cores" in q: F.set_cores(int(float(q["cores"][0])))
            if "ai_claude" in q or "ai_gemini" in q:
                import llm_ideas; llm_ideas.toggle(F, "claude" if "ai_claude" in q else "gemini", (q.get("ai_claude") or q.get("ai_gemini"))[0] == "1")
            if "evolve" in q: F.evolve = float(q["evolve"][0])
            return self.send(200, "{}")
        self.send(404, "{}")

if __name__ == "__main__":
    port = int(next((a for a in sys.argv[1:] if a.isdigit()), 8765))
    F.start()
    try:
        import telegram_notify; telegram_notify.digest_loop(F.snapshot, log=lambda m: F.log(-1, 'veredito', m))
    except Exception as e: print('Telegram desligado:', e)
    try:
        import dataupdate; dataupdate.start(F)
    except Exception as e: print("Atualizador de dados desligado:", e)
    try:
        import llm_ideas; llm_ideas.start(F)
    except Exception as e: print("LLM desligado:", e)
    print(f"Painel: http://localhost:{port} | nucleos: {CORES}"); ThreadingHTTPServer((HOST, port), H).serve_forever()
