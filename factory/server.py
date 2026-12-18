"""Servidor local: painel web em tempo real. Uso: python server.py [porta]   ->  http://localhost:8765"""
import json, sys, os, threading
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"): os.environ.setdefault(_v, "1")      # 1 thread por processo: evita varios processos brigando pelos mesmos nucleos
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import engine
HERE = os.path.dirname(os.path.abspath(__file__))
def _arg(name, default):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv): return sys.argv[i + 1]
        if a.startswith(name + "="): return a.split("=", 1)[1]
    return default
CORES = max(1, min(int(_arg("--cores", os.environ.get("FAB_CORES", "2"))), os.cpu_count() or 1))      # quantidade de nucleos que o sistema pode usar
HOST = _arg("--host", os.environ.get("FAB_HOST", "127.0.0.1"))
TOKEN = os.environ.get("FAB_TOKEN", "")      # se definido, o painel exige ?k=TOKEN (depois guarda em cookie): protege o painel quando exposto por tunel
try:
    if hasattr(os, "sched_setaffinity"): print("afinidade livre:", len(os.sched_getaffinity(0)), "nucleos (a quantidade em uso muda no painel)")      # Linux/Colab
    else:
        import ctypes; k32 = ctypes.windll.kernel32; k32.GetCurrentProcess.restype = ctypes.c_void_p; k32.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        print('afinidade', 'ok' if k32.SetProcessAffinityMask(k32.GetCurrentProcess(), (1 << (os.cpu_count() or 1)) - 1) else 'FALHOU', CORES, "nucleos")   # processos filhos herdam
except Exception as e: print("afinidade nao aplicada:", e)
NCPU = os.cpu_count() or 1
F = engine.Factory(max(10, NCPU), procs=CORES)

WL = dict(min_daily=(0, 10000), min_save_daily=(0, 10000), max_save_dd=(1, 100), max_dd=(1, 100), q_pf=(0.5, 5), q_sharpe=(-1, 5), q_trades=(10, 5000), q_months=(0, 1), q_days=(0, 1), meta_final=(0, 10000), meta_auto=(0, 1), q_step=(0.01, 0.5), q_auto=(0, 1), q_folds=(0, 5),
          min_pf=(0.5, 5), min_oos_is=(0, 2), bank=(10, 1000000), risk_pct=(0.1, 50), haircut=(0.01, 1))

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode("utf-8"); self.send_response(code); self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if TOKEN:
            ck = dict(c.strip().split("=", 1) for c in self.headers.get("Cookie", "").split(";") if "=" in c)
            if q.get("k", [""])[0] == TOKEN and u.path in ("/", "/index.html"):
                b = open(os.path.join(HERE, "static", "index.html"), "rb").read(); self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Set-Cookie", "fab=" + TOKEN + "; Path=/; HttpOnly; SameSite=Lax; Secure"); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
            if ck.get("fab") != TOKEN: return self.send(401, '{"erro":"acesso negado: use o link com ?k="}')
        if u.path in ("/", "/index.html"): return self.send(200, open(os.path.join(HERE, "static", "index.html"), "rb").read(), "text/html")
        if u.path == "/api/state": return self.send(200, json.dumps(F.snapshot(int(q.get("since", ["0"])[0])), default=lambda o: o.item() if hasattr(o, "item") else str(o)))
        if u.path == "/api/ea":
            try: nm, z = F.ea_zip(int(q.get("rid", ["0"])[0]))
            except Exception as e: return self.send(500, json.dumps({"erro": repr(e)}))
            if not z: return self.send(404, '{"erro":"robo nao encontrado (a lista guarda so os mais recentes)"}')
            self.send_response(200); self.send_header("Content-Type", "application/zip"); self.send_header("Content-Disposition", f'attachment; filename="{nm}.zip"'); self.send_header("Content-Length", str(len(z))); self.end_headers(); self.wfile.write(z); return
        if u.path == "/api/set":
            if "pace" in q: F.pace = max(0.0, float(q["pace"][0]))
            if "paused" in q: F.paused = q["paused"][0] == "1"
            if "start" in q: engine.CFG["start"] = float(q["start"][0])
            if "cores" in q: F.set_procs(int(float(q["cores"][0])))
            for k, (lo, hi) in WL.items():      # configuracoes editaveis no painel (so as listadas, com limites)
                if k in q:
                    try: engine.CFG[k] = min(hi, max(lo, float(q[k][0])))
                    except ValueError: pass
            if "bank" in q: engine.CFG["banks"] = [engine.CFG["bank"]]      # a banca do painel vale para o teste todo
            if "learn_p" in q: F.learn_p = min(1.0, max(0.0, float(q["learn_p"][0])))
            if "target" in q: F.target_meta = int(q["target"][0])
            if "evolve" in q: F.evolve = min(1.0, max(0.0, float(q["evolve"][0])))
            return self.send(200, "{}")
        self.send(404, "{}")

if __name__ == "__main__":
    port = int(next((a for a in sys.argv[1:] if a.isdigit()), 8765))
    F.load_memory(os.environ.get("FAB_STATE") or os.path.join(HERE, "estado"))      # memoria de sessoes anteriores (no Colab: pasta do branch dados do GitHub)
    F.start(); threading.Thread(target=F.mem_loop, daemon=True).start()
    try:
        import telegram_notify; telegram_notify.digest_loop(F.snapshot, log=lambda m: F.log(-1, 'veredito', m))
    except Exception as e: print('Telegram desligado:', e)
    try:
        import llm_ideas; llm_ideas.start(F)
    except Exception as e: print("LLM desligado:", e)
    print(f"Painel: http://localhost:{port} | nucleos: {CORES}"); ThreadingHTTPServer((HOST, port), H).serve_forever()
