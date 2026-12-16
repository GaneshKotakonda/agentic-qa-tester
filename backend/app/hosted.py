"""Container entry point. The target demo is never exposed through the public port."""
import functools
import os
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from backend.app.hosted_access import configure_hosted_access
from backend.app.main import app

ROOT = Path(__file__).resolve().parents[2]


class DemoHandler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if urlsplit(self.path).path in {"/", "/login", "/dashboard", "/settings"}:
            self.path = "/index.html"
        super().do_GET()


def main():
    configure_hosted_access(
        app, ROOT / "web" / "dist",
        username=os.getenv("QA_DASHBOARD_USER", "qa"),
        password=os.getenv("QA_DASHBOARD_PASSWORD", ""),
    )
    demo = ThreadingHTTPServer(
        ("127.0.0.1", 5173),
        functools.partial(DemoHandler, directory=str(ROOT / "demo-app" / "dist")),
    )
    worker = threading.Thread(target=demo.serve_forever, daemon=True)
    worker.start()
    try:
        uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")),
                    workers=1, proxy_headers=True)
    finally:
        demo.shutdown()
        demo.server_close()
        worker.join(timeout=2)


if __name__ == "__main__":
    main()
