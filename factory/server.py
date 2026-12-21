"""Servidor local: painel web em tempo real. Uso: python server.py [porta]   ->  http://localhost:8765"""
import gzip, json, sys, os, threading, time
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"): os.environ.setdefault(_v, "1")      # 1 thread por processo: evita varios processos brigando pelos mesmos nucleos
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import engine, base64
import config as fabconfig      # fonte unica de constantes: factory/config.py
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
try:
    import fam_extra; F.inject(fam_extra.seeds(), origem="remodelado de robôs abertos")
except Exception as _e: print("seeds:", repr(_e))

WL = dict(min_daily=(0, 10000), min_save_daily=(0, 10000), max_save_dd=(1, 100), max_dd=(1, 100), q_pf=(0.5, 5), q_sharpe=(-1, 5), q_trades=(10, 5000), q_months=(0, 1), q_days=(0, 1), meta_final=(0, 10000), meta_auto=(0, 1), q_step=(0.01, 0.5), q_auto=(0, 1), q_folds=(0, 5),
          min_pf=(0.5, 5), min_oos_is=(0, 2), bank=(10, 1000000), risk_pct=(0.1, 50), haircut=(0.01, 1), tail_max_worst_pct=(1, 50), tail_max_float_pct=(1, 90))

IQ = {"rodando": False, "log": [], "res": None, "multi": None, "fab": None, "form": None, "prog": None, "err": ""}      # robo de velas IQ Option: um trabalho por vez

def iq_start(body):
    if IQ["rodando"]: return {"erro": "já está rodando"}
    pay = min(0.99, max(0.5, float(body.get("payout", 85)) / 100 if float(body.get("payout", 85)) > 1 else float(body.get("payout", 0.85)))); anos = int(min(5, max(1, float(body.get("anos", 2)))))
    import gale_plano as _GP; gcfg = _GP.limpa_cfg(dict(gales=body.get("gales", 2), modo=body.get("modo", "dobra"), base=body.get("base", 1), ciclos_sessao=body.get("ciclos_sessao", 0), stop_win=body.get("stop_win", 0), stop_loss=body.get("stop_loss", 0), pausa=body.get("pausa", 0), banca=body.get("banca", 0)))
    IQ.update(rodando=True, gale_cfg=gcfg, log=[], res=None, multi=None, fab=None, form=None, prog=None, err="")
    def lg(m): IQ["log"].append(str(m)); IQ["log"] = IQ["log"][-400:]
    def go():
        try:
            import velas_iq
            lg("procurando o histórico EURUSD M1…"); csv = velas_iq.achar_csv("EURUSD", anos, lg); lg("histórico: " + csv)
            saida = os.path.join(HERE, "aprovados", "velas_iq")
            lg("\n############ FORMACOES DE VELAS (doji, martelo, estrela cadente, engolfo, gap, tamanhos) e FAMILIAS POPULARES (MHI e parentes) ############"); import velas_formacoes; IQ["form"] = velas_formacoes.relatorio(csv, pay, lg)
            IQ["res"] = velas_iq.rodar(csv, pay, saida, lg, gale_cfg=gcfg)
            lg("\n\n############ ANALISE MULTI-ANGULO (varios analistas votando) ############"); import velas_multi; IQ["multi"] = velas_multi.rodar(csv, pay, saida, lg, gale_cfg=gcfg)
            minutos = min(240, max(1, float(body.get("minutos", 10)))); nuc = max(1, min(int(float(body.get("cores", NCPU - 1 if NCPU > 2 else NCPU))), NCPU))
            lg(f"\n\n############ FABRICA DE REGRAS: milhoes de testes por {minutos:.0f} min em {nuc} nucleo(s) ############"); import velas_fabrica
            IQ["fab"] = velas_fabrica.rodar(csv, pay, minutos, nuc, saida, lg, prog=lambda p: IQ.__setitem__("prog", p), gale_cfg=gcfg)
            try:
                drv = "/content/drive/MyDrive/Fabrica_de_Robos/velas_iq"
                if os.path.isdir("/content/drive/MyDrive"):
                    import shutil; os.makedirs(drv, exist_ok=True); [shutil.copy(os.path.join(saida, f), drv) for f in os.listdir(saida)]; lg("cópia salva no Drive: Fabrica_de_Robos/velas_iq")
            except Exception as e: lg("Drive: " + repr(e))
        except Exception as e: IQ["err"] = repr(e); lg("ERRO: " + repr(e))
        finally: IQ["rodando"] = False
    threading.Thread(target=go, daemon=True).start()
    return {"ok": True}

AG = {"f": None, "msg": "", "carregando": False}      # robos de posicoes agendadas (escada de pendentes): um por vez

def ag_start(body):
    if AG["carregando"] or (AG["f"] and AG["f"].rodando): return {"erro": "já está rodando (pare antes de trocar o símbolo)"}
    sim = body.get("sim", "XAUUSD"); sim = sim if sim in ("XAUUSD", "EURUSD") else "XAUUSD"; num = lambda k, d, lo, hi: min(hi, max(lo, float(body.get(k, d) or d)))
    cfg = dict(bank=num("bank", 1000, 50, 1e7), meta=num("meta", 30, 0.1, 1e5), dd_pct=num("dd_pct", 25, 5, 90), min_dia01=num("min01", 5, 0, 1e5)); thr = int(num("cores", max(1, NCPU - 1), 1, NCPU)); minutos = num("minutos", 0, 0, 100000)
    AG.update(carregando=True, msg="carregando o histórico…")
    def go():
        try:
            import agenda
            if sim == "XAUUSD": csv = os.path.join(os.path.dirname(HERE), "XAUUSD_M1.csv"); csv = csv if os.path.exists(csv) else engine.CSV
            else:
                import velas_iq; csv = velas_iq.achar_csv("EURUSD", 3, lambda m: AG.__setitem__("msg", str(m)[-160:]))
            AG["msg"] = "preparando indicadores…"; f = agenda.FabricaAgenda(sim, csv, cfg, threads=thr); S = agenda.SIMB[sim]
            u = agenda.modelo_usuario(sim, d1=num("d1", S["d1p"][0], 1, 10000), ds=num("ds", S["d1p"][0], 1, 10000), N=int(num("n", 6, 1, 10)), lot0=num("lot0", 0.01, 0.01, 5), tp=num("tp", 3, 0.1, 100000), mode=int(num("modo", 0, 0, 3)), sl=num("sl", 0, 0, 100000), mb=int(num("mb", 720, 10, 100000)))
            agenda.fixN(u["lad"]); u["lad"]["linc"] = num("linc", 1.0, 0, 5); AG["msg"] = "testando o SEU modelo…"; f.avaliar_usuario(u); AG["msg"] = "testando os presets do seu pacote…"; f.avaliar_pacote(); AG["f"] = f; AG["msg"] = ""; f.start(minutos)
        except Exception as e: AG["msg"] = "ERRO: " + repr(e)
        finally: AG["carregando"] = False
    threading.Thread(target=go, daemon=True).start(); return {"ok": True}

def _mt5_state():
    """estado do juiz final MT5 para o painel: le mt5_status.json (escrito por
    mt5_judge.py a cada etapa) + os ultimos vereditos de mt5_verdicts.jsonl,
    direto dos arquivos a cada consulta — sem cache, igual ao resto do painel"""
    ap = os.path.join(HERE, "aprovados")
    st = None
    try:
        with open(os.path.join(ap, "mt5_status.json"), encoding="utf-8") as f: st = json.load(f)
    except Exception: st = None
    ult = []
    try:
        with open(os.path.join(ap, "mt5_verdicts.jsonl"), encoding="utf-8") as f:
            recs = [json.loads(l) for l in f if l.strip()]
    except Exception: recs = []
    for r in recs[-5:][::-1]:
        m = r.get("metricas") or {}
        ult.append(dict(robo=r.get("robo"), veredito=r.get("veredito"), lucro=m.get("lucro"), pf=m.get("pf"), dd=m.get("dd_pct"), trades=m.get("trades"), quando=r.get("ts")))
    if st is None: return dict(existe=False, ultimos=ult)
    st = dict(st); st["existe"] = True; st["ultimos"] = ult
    return st

MR = {"job": None, "resume": False}      # aprimorar meu robo: um trabalho por vez

def mr_start(body):
    import meurobo, meurobo_core as mc
    j = MR["job"]
    if (j and not j.st["done"]) or MR.get("starting"): return {"erro": "já existe um aprimoramento rodando (ou iniciando)"}
    mq = mc.read_text(base64.b64decode(body.get("mq5", ""))); sx = mc.read_text(base64.b64decode(body["set"])) if body.get("set") else ""
    if "input" not in mq or "OnTick" not in mq: return {"erro": "o arquivo .mq5 não parece um Expert Advisor (faltam inputs/OnTick)"}
    num = lambda k, d, lo, hi: min(hi, max(lo, float(body.get(k, d) or d)))
    cfg = dict(goal=num("goal", 30, 0.1, 100000), bank=num("bank", 1000, 50, 1000000), minutes=num("minutes", 30, 1, 1440), cores=int(num("cores", 2, 1, NCPU)), chart_tf=int(num("chart_tf", 15, 5, 60)), max_dd=num("max_dd", 25, 5, 90),
               haircut=num("haircut", fabconfig.HAIRCUT, 0.05, 1), min_days=num("min_days", 0.30, 0, 1), min_months=num("min_months", 0.70, 0, 1))
    MR["starting"] = True; MR["err"] = ""
    def go():      # preparar o robô (compilar o emulador etc.) demora: roda em segundo plano para o clique responder na hora (o túnel grátis desiste de respostas lentas)
        try:
            job = meurobo.Job(mq, sx, body.get("name") or "MeuRobo", cfg, log=lambda m: print("[meurobo]", m, flush=True))
            MR["job"] = job; MR["resume"] = bool(body.get("pause_factory", True)) and not F.paused
            if MR["resume"]: F.paused = True
            job.start()
            def watch():
                while not job.st["done"]: time.sleep(2)
                if MR["resume"]: F.paused = False
            threading.Thread(target=watch, daemon=True).start()
        except Exception as e: MR["err"] = repr(e); print("[meurobo] falha ao iniciar:", repr(e), flush=True)
        finally: MR["starting"] = False
    threading.Thread(target=go, daemon=True).start()
    return {"ok": True, "cores": cfg["cores"], "params": 0}

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"      # conexao mantida aberta: cada consulta pelo tunel nao precisa reabrir a conexao
    timeout = 60
    def log_message(self, *a): pass
    def send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode("utf-8"); self.send_response(code); self.send_header("Content-Type", ctype + "; charset=utf-8")
        if len(b) > 600 and "gzip" in self.headers.get("Accept-Encoding", ""): b = gzip.compress(b, 5); self.send_header("Content-Encoding", "gzip")      # 5-10x menos dados pelo tunel lento
        self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if TOKEN:
            ck = dict(c.strip().split("=", 1) for c in self.headers.get("Cookie", "").split(";") if "=" in c)
            if q.get("k", [""])[0] == TOKEN and u.path in ("/", "/index.html"):
                b = open(os.path.join(HERE, "static", "index.html"), "rb").read(); self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                if "gzip" in self.headers.get("Accept-Encoding", ""): b = gzip.compress(b, 6); self.send_header("Content-Encoding", "gzip")
                self.send_header("Set-Cookie", "fab=" + TOKEN + "; Path=/; HttpOnly; SameSite=None; Secure"); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
            if ck.get("fab") != TOKEN and self.headers.get("X-Fab", "") != TOKEN and q.get("k", [""])[0] != TOKEN: return self.send(401, '{"erro":"acesso negado: use o link com ?k="}')
        if u.path == "/api/mr/state":
            j = MR["job"]; return self.send(200, json.dumps(j.view() if j else {"status": "iniciando" if MR.get("starting") else ("erro: " + MR["err"] if MR.get("err") else "nenhum")}, default=str))
        if u.path == "/api/ag/state":
            f = AG["f"]; return self.send(200, json.dumps(dict(f.snapshot() if f else {}, msg=AG["msg"], carregando=AG["carregando"]), default=lambda o: o.item() if hasattr(o, "item") else str(o)))
        if u.path == "/api/ag/ea":
            f = AG["f"]; r = f.achar(int(q.get("id", ["-1"])[0])) if f else None
            if not r: return self.send(404, '{"erro":"robô não encontrado"}')
            import agenda; nm, z = agenda.zip_ea(f.D, r, f.cfg); self.send_response(200); self.send_header("Content-Type", "application/zip"); self.send_header("Content-Disposition", f'attachment; filename="{nm}.zip"'); self.send_header("Content-Length", str(len(z))); self.end_headers(); self.wfile.write(z); return
        if u.path == "/api/ag/code":
            f = AG["f"]; r = f.achar(int(q.get("id", ["-1"])[0])) if f else None
            if not r: return self.send(404, '{"erro":"robô não encontrado"}')
            import agenda; return self.send(200, json.dumps([dict(titulo=a, nome=b, texto=c) for a, b, c in agenda.codigo_ea(f.D, r, f.cfg)]))
        if u.path == "/api/mt5/state": return self.send(200, json.dumps(_mt5_state(), default=str))
        if u.path == "/api/iq/state": return self.send(200, json.dumps(dict(rodando=IQ["rodando"], log=IQ["log"][-60:], res=IQ["res"], multi=IQ["multi"], fab=IQ["fab"], form=IQ["form"], prog=IQ["prog"], err=IQ["err"]), default=str))
        if u.path == "/api/iq/robo":
            import zipfile, io; pasta = os.path.join(HERE, "aprovados", "velas_iq")
            if not os.path.isdir(pasta) or not os.listdir(pasta): return self.send(404, '{"erro":"robô ainda não foi gerado"}')
            bio = io.BytesIO()
            with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
                for f in sorted(os.listdir(pasta)): z.write(os.path.join(pasta, f), f)
            b = bio.getvalue(); self.send_response(200); self.send_header("Content-Type", "application/zip"); self.send_header("Content-Disposition", 'attachment; filename="robos_iq_option_python.zip"'); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if u.path == "/api/mr/zip":
            j = MR["job"]; v = q.get("v", ["V1"])[0]; b = j.zips.get(v) if j else None
            if not b: return self.send(404, '{"erro":"arquivo ainda não existe"}')
            nm = (j.name + ("_APRIMORADOS" if v == "todos" else "_APRIMORADO_" + v)) + ".zip"
            self.send_response(200); self.send_header("Content-Type", "application/zip"); self.send_header("Content-Disposition", f'attachment; filename="{nm}"'); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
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

import socket
class _S6(ThreadingHTTPServer):
    address_family = socket.AF_INET6
    def server_bind(self):
        try: self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)      # aceita IPv4 e IPv6 (o proxy do Colab pode chamar por ::1)
        except Exception: pass
        super().server_bind()
def _mk(host, port):
    if ":" in host:
        try: return _S6((host, port), H)
        except Exception: host = "0.0.0.0"
    return ThreadingHTTPServer((host, port), H)

def _post(self):
    u = urlparse(self.path)
    if TOKEN:
        ck = dict(c.strip().split("=", 1) for c in self.headers.get("Cookie", "").split(";") if "=" in c)
        if ck.get("fab") != TOKEN and self.headers.get("X-Fab", "") != TOKEN and parse_qs(u.query).get("k", [""])[0] != TOKEN: return self.send(401, '{"erro":"acesso negado"}')
    try:
        n = int(self.headers.get("Content-Length", "0"))
        if n > 8_000_000: return self.send(413, '{"erro":"arquivo grande demais"}')
        body = json.loads(self.rfile.read(n) or b"{}")
    except Exception as e: return self.send(400, json.dumps({"erro": repr(e)}))
    try:
        if u.path == "/api/iq/start": return self.send(200, json.dumps(iq_start(body)))
        if u.path == "/api/ag/start": return self.send(200, json.dumps(ag_start(body)))
        if u.path == "/api/ag/stop":
            if AG["f"]: AG["f"].parar = True
            return self.send(200, "{}")
        if u.path == "/api/mr/start": return self.send(200, json.dumps(mr_start(body)))
        if u.path == "/api/mr/stop":
            if MR["job"]: MR["job"].stop = True
            return self.send(200, "{}")
    except Exception as e: return self.send(500, json.dumps({"erro": repr(e)}))
    self.send(404, "{}")
H.do_POST = _post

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
    print(f"Painel: http://localhost:{port} | nucleos: {CORES}"); _mk(HOST, port).serve_forever()
