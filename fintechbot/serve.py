"""HTTP server for Railway/Render hosting: health checks plus Telegram webhook.

When WEBHOOK_URL, RAILWAY_PUBLIC_DOMAIN, or RENDER_EXTERNAL_URL is set,
Telegram updates arrive via POST /webhook and are processed on a single
worker thread (preserving SQLite thread affinity and fast 200 OK responses).
Otherwise, it falls back to long polling on the bot token.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
from collections import deque
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fintechbot.bot import api, handle_update, require_token, run_polling, start_agent

MAX_BODY_BYTES = 1_048_576


def resolve_webhook_url(environ: Mapping[str, str] | None = None) -> tuple[str, str] | None:
    """Return (full_webhook_url, path) from environment, or None if unset."""
    env = os.environ if environ is None else environ
    explicit = (env.get("WEBHOOK_URL") or "").strip()
    if explicit:
        if not explicit.startswith(("http://", "https://")):
            explicit = f"https://{explicit}"
        parsed = urllib.parse.urlparse(explicit)
        path = parsed.path if parsed.path not in ("", "/") else "/webhook"
        url = urllib.parse.urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))
        return url, path

    railway_domain = (env.get("RAILWAY_PUBLIC_DOMAIN") or "").strip()
    if railway_domain:
        domain = railway_domain.removeprefix("https://").removeprefix("http://").strip("/")
        return f"https://{domain}/webhook", "/webhook"

    render_url = (env.get("RENDER_EXTERNAL_URL") or "").strip()
    if render_url:
        base = render_url.rstrip("/")
        return f"{base}/webhook", "/webhook"

    return None


def resolve_secret(token: str, environ: Mapping[str, str] | None = None) -> str:
    """Return the Telegram webhook secret token."""
    env = os.environ if environ is None else environ
    explicit = (env.get("TELEGRAM_WEBHOOK_SECRET") or "").strip()
    if explicit:
        return explicit
    return hashlib.sha256(f"fintechbot:{token}".encode()).hexdigest()[:32]


class UpdateQueue:
    """Thread-safe queue with bounded update_id deduplication."""

    def __init__(self, max_seen: int = 256) -> None:
        self.queue: queue.Queue[dict] = queue.Queue()
        self._seen_ids: deque[int] = deque(maxlen=max_seen)
        self._seen_set: set[int] = set()
        self._lock = threading.Lock()

    def enqueue(self, update: dict) -> bool:
        update_id = update.get("update_id")
        if isinstance(update_id, int):
            with self._lock:
                if update_id in self._seen_set:
                    return False
                if self._seen_ids.maxlen and len(self._seen_ids) == self._seen_ids.maxlen:
                    oldest = self._seen_ids.popleft()
                    self._seen_set.discard(oldest)
                self._seen_ids.append(update_id)
                self._seen_set.add(update_id)
        self.queue.put(update)
        return True


def make_handler(
    webhook_path: str,
    secret_token: str,
    enqueue_fn: Callable[[dict], bool],
) -> type[BaseHTTPRequestHandler]:
    """Build an HTTP handler class for health checks and Telegram webhook POSTs."""

    class Handler(BaseHTTPRequestHandler):
        def _send_text(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            self._send_text(200, b"ok")

        def do_POST(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            if path != webhook_path:
                self._send_text(404, b"not found")
                return

            header_secret = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if not secret_token or not hmac.compare_digest(header_secret, secret_token):
                self._send_text(403, b"forbidden")
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_text(400, b"bad content-length")
                return
            if length <= 0 or length > MAX_BODY_BYTES:
                self._send_text(400, b"invalid payload size")
                return

            raw = self.rfile.read(length)
            try:
                update = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_text(400, b"invalid json")
                return
            if not isinstance(update, dict):
                self._send_text(400, b"invalid update")
                return

            enqueue_fn(update)
            self._send_text(200, b"ok")

        def log_message(self, format: str, *args) -> None:
            return

    return Handler


def _worker_loop(token: str, update_queue: queue.Queue[dict], ready: threading.Event) -> None:
    agent = start_agent()
    ready.set()
    histories: dict[int, list] = {}
    memories: dict[int, dict] = {}
    while True:
        update = update_queue.get()
        try:
            handle_update(token, agent, update, histories, memories)
        except Exception as exc:  # noqa: BLE001 — keep worker alive across updates
            print("Update handling error:", exc)
        finally:
            update_queue.task_done()


def _register_webhook(token: str, webhook_url: str, secret_token: str) -> None:
    me = api(token, "getMe")
    username = me["result"]["username"]
    for attempt in range(1, 4):
        try:
            api(
                token,
                "setWebhook",
                {
                    "url": webhook_url,
                    "secret_token": secret_token,
                    "allowed_updates": ["message"],
                },
            )
            print(f"Bot is live (webhook) at https://t.me/{username} -> {webhook_url}")
            return
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            print(f"setWebhook attempt {attempt} failed ({exc.code}): {detail}")
            if attempt == 3:
                raise
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"setWebhook attempt {attempt} failed: {exc}")
            if attempt == 3:
                raise
        time.sleep(2)


def serve() -> None:
    token = require_token()
    port = int(os.environ.get("PORT", "8080"))
    resolved = resolve_webhook_url()

    if resolved is None:
        server = ThreadingHTTPServer(("0.0.0.0", port), make_handler("/webhook", "", lambda _: False))
        threading.Thread(target=server.serve_forever, name="health", daemon=True).start()
        print(f"Health check on port {port}")
        print("No WEBHOOK_URL or RAILWAY_PUBLIC_DOMAIN set; falling back to long polling.")
        agent = start_agent()
        try:
            api(token, "deleteWebhook")
        except (urllib.error.URLError, TimeoutError) as exc:
            print("deleteWebhook skipped:", exc)
        run_polling(token, agent)
        return

    webhook_url, webhook_path = resolved
    secret_token = resolve_secret(token)
    updates = UpdateQueue()
    ready = threading.Event()
    threading.Thread(
        target=_worker_loop,
        args=(token, updates.queue, ready),
        name="bot-worker",
        daemon=True,
    ).start()
    ready.wait()

    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(webhook_path, secret_token, updates.enqueue))
    server_thread = threading.Thread(target=server.serve_forever, name="http")
    server_thread.start()
    print(f"Webhook & health server listening on port {port} ({webhook_path})")

    try:
        _register_webhook(token, webhook_url, secret_token)
    except Exception:
        server.shutdown()
        server.server_close()
        raise

    server_thread.join()


if __name__ == "__main__":
    serve()
