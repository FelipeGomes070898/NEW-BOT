"""Servidor HTTP (thread) do painel: arquivos estaticos, status.json do run atual e API de controle.
POST exige o cabecalho X-XQ (barra envios de formularios de outros sites)."""
import http.server
import json
import os
import socketserver
import threading
import urllib.parse
import bootstrap  # noqa

DASH_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard")


class _H(http.server.SimpleHTTPRequestHandler):
    ctl = None
    static_live = None

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _live(self):
        return self.ctl.live_dir if self.ctl else self.static_live

    def translate_path(self, path):
        p = urllib.parse.urlparse(path).path
        if p in ("/status.json", "/events.jsonl"):
            return os.path.join(self._live(), p.lstrip("/"))
        if p in ("/", ""):
            p = "/index.html"
        return os.path.join(DASH_DIR, os.path.normpath(p.lstrip("/")).replace("..", ""))

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/status.json" and not os.path.exists(os.path.join(self._live(), "status.json")):
            return self._json({"idle": True})
        if u.path.startswith("/api/"):
            if not self.ctl:
                return self._json({"error": "sem controlador"}, 404)
            try:
                if u.path == "/api/inventory":
                    return self._json(self.ctl.inventory())
                if u.path == "/api/ai":
                    return self._json(self.ctl.ai_info(refresh="refresh" in u.query))
                if u.path == "/api/job":
                    return self._json(self.ctl.job_status())
            except Exception as e:  # noqa
                return self._json({"error": repr(e)}, 500)
            return self._json({"error": "rota inexistente"}, 404)
        return super().do_GET()

    def do_POST(self):
        if not self.ctl or self.headers.get("X-XQ") != "1":
            return self._json({"error": "nao permitido"}, 403)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/preview":
                return self._json(self.ctl.preview(body))
            if path == "/api/download":
                return self._json(self.ctl.start_download(body["start"], body["end"]))
            if path == "/api/start":
                return self._json(self.ctl.start_test(body))
            if path == "/api/stop":
                return self._json(self.ctl.stop())
            return self._json({"error": "rota inexistente"}, 404)
        except Exception as e:  # noqa
            return self._json({"ok": False, "error": repr(e)}, 400)


def start(live_dir=None, port=8765, controller=None):
    """Sem controlador: serve so o status de live_dir (modo leitura). Com controlador: painel completo."""
    if live_dir:
        os.makedirs(live_dir, exist_ok=True)
    handler = type("H", (_H,), {"ctl": controller, "static_live": live_dir})
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(("0.0.0.0", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]
