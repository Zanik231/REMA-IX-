"""Local HTML/CSS preview for the LandScope frontend."""

import io
import json
import re
import errno
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


FRONTEND = Path(r"C:\Users\tebe_\Desktop\landscope-full-for-dev\frontend")
PORT = 8765
ACCOUNT_SCRIPTS = re.compile(
    rb'<script\b[^>]*\bsrc="/js/(?:account|profile)\.js(?:\?[^"]*)?"[^>]*>\s*</script>',
    re.IGNORECASE,
)
DEMO_LISTINGS = [
    dict(id="demo-1", active=True, title="Демо · Офис с отдельным входом",
         objectType="Офис", operation="sale", area=84, price=8400000,
         settlement="Томск", district="Советский", source="Демо"),
    dict(id="demo-2", active=True, title="Демо · Торговое помещение",
         objectType="Торговое", operation="rent", area=120, price=96000,
         settlement="Томск", district="Кировский", source="Демо"),
]


class Preview(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def content(self, body, media_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        return io.BytesIO(body)

    def send_head(self):
        url = urlsplit(self.path)
        if url.path.startswith("/api/"):
            if url.path == "/api/catalog/commercial":
                section = parse_qs(url.query).get("section", ["commercial"])[0]
                payload = DEMO_LISTINGS if section == "commercial" else []
                status = 200
            else:
                payload = {"detail": "Для этой функции нужен API проекта."}
                status = 503
            return self.content(json.dumps(payload).encode(), "application/json", status)

        path = Path(self.translate_path(url.path))
        if path.is_dir() and url.path.endswith("/"):
            path = path / "index.html"
        if path.suffix.lower() == ".html" and path.is_file():
            # Omit account initialization only in the served preview.
            source = path.read_bytes()
            html = ACCOUNT_SCRIPTS.sub(b"", source)
            if b'/js/account.js' in source:
                html = html.replace(b"</head>", b'<link rel="stylesheet" href="/css/account-controls.css"></head>', 1)
            return self.content(html, "text/html; charset=utf-8")
        return super().send_head()

    def list_directory(self, path):
        self.send_error(404)
        return None


if __name__ == "__main__":
    if not (FRONTEND / "index.html").is_file():
        raise SystemExit(f"Frontend folder missing: {FRONTEND}")
    handler = partial(Preview, directory=str(FRONTEND))
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), handler)
    except OSError as error:
        if error.errno != errno.EADDRINUSE and getattr(error, "winerror", None) != 10048:
            raise
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    with server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Open {url}   |   Ctrl+C to stop", flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
