from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import api
from .faults import Rejected
from .storage import Storage
from .wire import decode, encode


ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript"), "/forms.js": ("forms.js", "text/javascript"),
          "/views.js": ("views.js", "text/javascript")}


class Handler(BaseHTTPRequestHandler):
    def send_bytes(self, status, data, mime):
        self.send_response(status)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data, status=200):
        self.send_bytes(status, encode(data).encode(), "application/json")

    def rejection(self, exc):
        self.send_json({"error": str(exc), "details": exc.details}, exc.status)

    def request_data(self):
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdecimal() or len(length) > 8:
            raise Rejected("需要有效的请求长度", status=400)
        if not 0 < int(length) <= 2_000_000:
            raise Rejected("请求内容超出服务上限", status=413)
        return decode(self.rfile.read(int(length)))

    def do_POST(self):
        try:
            if self.headers.get_content_type() != "application/json":
                raise Rejected("需要 JSON 请求", status=415)
            self.send_json(api.act(self.server.storage, urlsplit(self.path).path, self.request_data()))
        except Rejected as exc:
            self.rejection(exc)

    def do_GET(self):
        try:
            path = urlsplit(self.path).path
            if path in ASSETS:
                name, mime = ASSETS[path]
                return self.send_bytes(200, (Path(__file__).parent / "web" / name).read_bytes(), mime)
            self.send_json(api.read(self.server.storage, path))
        except Rejected as exc:
            self.rejection(exc)

    def log_message(self, format, *args):
        if not self.server.quiet:
            super().log_message(format, *args)


class AxialServer(ThreadingHTTPServer):
    def __init__(self, address, database, *, quiet=False):
        self.storage = Storage(database)
        self.quiet = quiet
        super().__init__(address, Handler)
