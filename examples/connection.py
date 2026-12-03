import json
from contextlib import contextmanager
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from axial.httpd import AxialServer


@contextmanager
def endpoint(database):
    with AxialServer(("127.0.0.1", 0), database, quiet=True) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{server.server_port}"

        def call(path, data=None, *, expected=200):
            request = Request(origin + path, data=None if data is None else json.dumps(data).encode(),
                              headers={"Content-Type": "application/json"})
            try:
                response = urlopen(request, timeout=5)
            except HTTPError as exc:
                response = exc
            with response:
                raw = response.read()
                result = json.loads(raw) if response.headers.get_content_type() == "application/json" else raw.decode()
                if response.status != expected:
                    raise RuntimeError(f"{path}: HTTP {response.status}, 预期 {expected}，响应 {result}")
                return result

        call.origin = origin
        try:
            yield call
        finally:
            server.shutdown()
            thread.join()
