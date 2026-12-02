from argparse import ArgumentParser

from .httpd import AxialServer


def main():
    config = ArgumentParser(description="启动轴谱模型交付服务")
    config.add_argument("--port", type=int, default=8756)
    config.add_argument("--db", default="axial-state.sqlite3")
    args = config.parse_args()
    with AxialServer(("127.0.0.1", args.port), args.db) as server:
        print(f"轴谱正在运行 · http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
