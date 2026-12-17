"""Envia os melhores robos da fabrica para o grupo do Telegram do usuario.
Config em telegram.json (token do bot + chat_id). Nunca derruba a fabrica: qualquer erro so vai para o log."""
import os, json, time, threading, urllib.request, urllib.parse, uuid

HERE = os.path.dirname(os.path.abspath(__file__)); _lock = threading.Lock(); _last = [0.0]

def _cfg():
    try: return json.load(open(os.path.join(HERE, "telegram.json"), encoding="utf-8"))
    except Exception: return None

def _post(method, fields, files=None):
    c = _cfg()
    if not c or not c.get("token"): return False, "sem telegram.json"
    url = f"https://api.telegram.org/bot{c['token']}/{method}"; fields = dict(fields, chat_id=c["chat_id"])
    if files:
        b = uuid.uuid4().hex; body = b""
        for k, v in fields.items(): body += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8")
        for k, (fn, data) in files.items(): body += f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode("utf-8") + data + b"\r\n"
        body += f"--{b}--\r\n".encode(); req = urllib.request.Request(url, body, {"Content-Type": f"multipart/form-data; boundary={b}"})
    else: req = urllib.request.Request(url, urllib.parse.urlencode(fields).encode())
    try:
        with urllib.request.urlopen(req, timeout=30) as r: return True, r.read().decode()[:200]
    except Exception as e: return False, repr(e).replace(c["token"], "***")

def send(text, doc=None, zip_data=None):
    """texto (e opcionalmente um arquivo) com intervalo minimo de 3 s entre mensagens (limite do Telegram)"""
    with _lock:
        w = 3.0 - (time.time() - _last[0])
        if w > 0: time.sleep(w)
        ok, info = _post("sendMessage", {"text": text[:3900]})
        if ok and doc and os.path.exists(doc):
            time.sleep(1); ok2, info2 = _post("sendDocument", {"caption": os.path.basename(doc)}, {"document": (os.path.basename(doc), open(doc, "rb").read())}); ok = ok and ok2; info = info2 if not ok2 else info
        if ok and zip_data:      # (nome, bytes) do .zip pronto para instalar no MT5
            time.sleep(1); ok3, info3 = _post("sendDocument", {"caption": "Pacote para o MT5: copie Experts/ e Include/ para MQL5 (veja o LEIA-ME.txt)"}, {"document": (zip_data[0] + ".zip", zip_data[1])}); ok = ok and ok3; info = info3 if not ok3 else info
        _last[0] = time.time(); return ok, info

def robot(rec, ea_path=None, zip_data=None, log=print):
    """chamado quando um robo e aprovado/robusto: manda resumo + o arquivo .mq5"""
    def run():
        try:
            tab = rec.get("tabela") or {}; linhas = "\n".join(f"  banca US${b}: lote {v[0]} → US${v[1]}/dia (final US${v[2]}, DD {v[3]}%)" for b, v in tab.items())
            tipo = rec.get("tipo") or ("🏆 BATEU A META" if rec.get("meta") else "🟡 ROBUSTO (abaixo da meta)")
            txt = f"{tipo}\nRobô #{rec['rid']}\n{rec['name']}\n\nEstimativa CONSERVADORA (simulação em velas com lucro ×0,25 e queda ×2,5, pois no MT5 real a simulação superestimou ~5×), com lucro também nos ticks reais de 16/11 a 10/12/2026:\n{linhas}\n\nQualidade: {(rec.get("qual") or {}).get("txt", "n/d")}\n\n⚠️ Só 3,5 semanas de ticks confirmadas; nos testes do MT5 vários robôs aprovados em velas perderam. Use só em DEMO."
            if isinstance(rec.get("daily"), (int, float)): txt += f"\n\n📈 Ganho estimado (conservador): US${rec['daily']}/dia ≈ {rec['daily'] / float(rec.get('banca') or 1000) * 100:.2f}% ao dia numa banca de US${rec.get('banca') or 1000} | XAUUSD M5 | parâmetros no arquivo .set dentro do zip"
            if rec.get("passed"):
                txt += "\n\n✅ Etapas que passou: " + " → ".join(["TREINO", "VALIDAÇÃO"] + list(rec["passed"])) + f"\n⛔ Parou em: {rec.get('stopped', '?')}" + (f" ({rec.get('why', '')[:150]})" if rec.get("why") else "")
            ok, info = send(txt, None, zip_data) if zip_data else send(txt, ea_path); log(f"Telegram robô #{rec['rid']}: {'enviado' if ok else 'FALHOU ' + info}")
        except Exception as e: log(f"Telegram erro: {e!r}")
    threading.Thread(target=run, daemon=True).start()

def digest_loop(snapshot_fn, log=print):
    """a cada digest_minutes manda um resumo: contadores, melhor robo ate agora e melhores horas aprendidas"""
    def run():
        c = _cfg() or {}; every = float(c.get("digest_minutes", 60)) * 60
        if not c.get("token"): return
        ok, info = send("🏭 Fábrica de robôs XAUUSD conectada.\nPainel (abre no PC onde a fábrica roda): http://localhost:8765\nSó vou mandar aqui os melhores robôs aprovados (já confirmados em ticks reais) e um resumo a cada %d min." % (every / 60)); log(f"Telegram conexão: {'ok' if ok else 'FALHOU ' + info}")
        while True:
            time.sleep(every)
            try:
                s = snapshot_fn(); c_ = s["counts"]; hall = sorted(s.get("hall", []), key=lambda h: -h.get("daily", 0))[:3]
                top = "\n".join(f"  #{h['rid']} US${h['daily']}/dia · {h['name'][:90]}" for h in hall) or "  (nenhum robusto ainda)"
                L = s.get("learn") or {}; hrs = [(h, v) for h, v in enumerate(L.get("hours", [])) if v is not None]; hrs.sort(key=lambda x: -x[1]); mh = ", ".join(f"{h}h({v:+.2f}R)" for h, v in hrs[:4])
                txt = (f"📊 Resumo da fábrica\nGerados {c_['gerados']} · treino ✔ {c_['treino']} · validação ✔ {c_['valid']} · conta ✔ {c_['conta']} · dobraram {c_['dobrou']} · robustos {c_['robustos']} · na meta {c_['meta']}\n\nMelhores robôs:\n{top}\n\nMelhores horas aprendidas: {mh or 'ainda juntando dados'}")
                ok, info = send(txt); log(f"Telegram resumo: {'ok' if ok else 'FALHOU ' + info}")
            except Exception as e: log(f"Telegram resumo erro: {e!r}")
    threading.Thread(target=run, daemon=True).start()
