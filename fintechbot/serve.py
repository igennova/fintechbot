"""Keep a health check open so Railway or Render can run the bot as a web service.

The Telegram bot itself uses long polling. The HTTP server only answers
"ok" so the host knows the process is alive. Reviewers still use the
t.me link, not this URL.
"""

from __future__ import annotations

import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fintechbot.bot import main


class Health(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        return


def serve() -> None:
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Health)
    threading.Thread(target=server.serve_forever, name="health", daemon=True).start()
    print(f"Health check on port {port}")
    main()


if __name__ == "__main__":
    serve()
