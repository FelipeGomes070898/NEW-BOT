"""Servidor HTTP minimo (thread) que serve o painel e o status.json do run. Sem dependencias."""
import functools
import http.server
import os
import socketserver
import threading
import bootstrap  # noqa

DASH_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard")


class _H(http.server.SimpleHTTPRequestHandler):
    live_dir = None

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    def translate_path(self, path):
        p = path.split("?")[0]
        if p in ("/status.json", "/events.jsonl"):
            return os.path.join(self.live_dir, p.lstrip("/"))
        if p in ("/", ""):
            p = "/index.html"
        return os.path.join(DASH_DIR, os.path.normpath(p.lstrip("/")).replace("..", ""))


def start(live_dir, port=8765):
    """Inicia em background. Retorna (server, porta). Aceita live_dir ainda sem status.json."""
    os.makedirs(live_dir, exist_ok=True)
    handler = type("H", (_H,), {"live_dir": live_dir})
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(("0.0.0.0", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port
