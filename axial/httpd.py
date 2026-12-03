from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import api
from .faults import Rejected
from .queueing import QueueHub, QueueWorker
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
        body = {"error": str(exc), "details": exc.details}
        # 单样本排队的票据结果自带 outcome 判别字段，提升到响应顶层便于客户端分类。
        if isinstance(exc.details, dict) and "outcome" in exc.details:
            body["outcome"] = exc.details["outcome"]
        self.send_json(body, exc.status)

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
            path = urlsplit(self.path).path
            payload = self.request_data()
            if path == "/api/score":
                status, body = api.score_entry(self.server.storage, self.server.queue, payload)
                return self.send_json(body, status)
            self.send_json(api.act(self.server.storage, path, payload))
        except Rejected as exc:
            self.rejection(exc)

    def do_GET(self):
        try:
            path = urlsplit(self.path).path
            if path in ASSETS:
                name, mime = ASSETS[path]
                return self.send_bytes(200, (Path(__file__).parent / "web" / name).read_bytes(), mime)
            if path == "/api/queue":
                return self.send_json(api.queue_status(self.server.storage, self.server.queue))
            self.send_json(api.read(self.server.storage, path))
        except Rejected as exc:
            self.rejection(exc)

    def log_message(self, format, *args):
        if not self.server.quiet:
            super().log_message(format, *args)


class AxialServer(ThreadingHTTPServer):
    # 密集并发演示时同一时刻可能有数十个连接完成握手，放宽接受队列。
    request_queue_size = 128
    daemon_threads = True

    def __init__(self, address, database, *, quiet=False, queue_max_batch=64):
        self.storage = Storage(database)
        self.quiet = quiet
        self.queue = QueueHub(self.storage, max_batch=queue_max_batch)
        self.queue_worker = QueueWorker(self.queue).start()
        super().__init__(address, Handler)

    def server_close(self):
        self.queue_worker.stop()
        super().server_close()
