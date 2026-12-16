"""Tests for webhook URL resolution, secret checking, deduplication, and HTTP routing."""

from __future__ import annotations

import io
import json
import unittest

from fintechbot.serve import UpdateQueue, make_handler, resolve_secret, resolve_webhook_url


class _FakeSocket:
    def __init__(self, request_bytes: bytes) -> None:
        self._rfile = io.BytesIO(request_bytes)
        self.wfile = io.BytesIO()

    def makefile(self, mode: str, *_args, **_kwargs):
        if "r" in mode:
            return self._rfile
        return self.wfile

    def sendall(self, data: bytes) -> None:
        self.wfile.write(data)


def _dispatch(handler_cls, method: str, path: str, headers: dict[str, str] | None = None, body: bytes = b"") -> tuple[int, bytes]:
    hdrs = dict(headers or {})
    if body:
        hdrs.setdefault("Content-Length", str(len(body)))
    lines = [f"{method} {path} HTTP/1.1", "Host: localhost"]
    lines.extend(f"{k}: {v}" for k, v in hdrs.items())
    raw_request = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + body
    sock = _FakeSocket(raw_request)
    handler_cls(sock, ("127.0.0.1", 12345), None)
    raw_response = sock.wfile.getvalue()
    head, _, resp_body = raw_response.partition(b"\r\n\r\n")
    status_line = head.split(b"\r\n", 1)[0]
    status_code = int(status_line.split()[1])
    return status_code, resp_body


class WebhookTests(unittest.TestCase):
    def test_resolve_webhook_url_priority_and_paths(self):
        self.assertIsNone(resolve_webhook_url({}))
        self.assertEqual(
            resolve_webhook_url({"RAILWAY_PUBLIC_DOMAIN": "fintechbot.up.railway.app"}),
            ("https://fintechbot.up.railway.app/webhook", "/webhook"),
        )
        self.assertEqual(
            resolve_webhook_url({"RENDER_EXTERNAL_URL": "https://fintechbot.onrender.com/"}),
            ("https://fintechbot.onrender.com/webhook", "/webhook"),
        )
        self.assertEqual(
            resolve_webhook_url(
                {
                    "WEBHOOK_URL": "https://bot.example.com/tg-hook",
                    "RAILWAY_PUBLIC_DOMAIN": "ignored.up.railway.app",
                }
            ),
            ("https://bot.example.com/tg-hook", "/tg-hook"),
        )
        self.assertEqual(
            resolve_webhook_url({"WEBHOOK_URL": "https://bot.example.com"}),
            ("https://bot.example.com/webhook", "/webhook"),
        )

    def test_resolve_secret_default_and_override(self):
        derived = resolve_secret("123:abc", {})
        self.assertEqual(len(derived), 32)
        self.assertEqual(derived, resolve_secret("123:abc", {}))
        self.assertNotEqual(derived, resolve_secret("123:xyz", {}))
        self.assertEqual(
            resolve_secret("123:abc", {"TELEGRAM_WEBHOOK_SECRET": "my-secret"}),
            "my-secret",
        )

    def test_update_queue_deduplicates_recent_ids(self):
        updates = UpdateQueue(max_seen=2)
        self.assertTrue(updates.enqueue({"update_id": 1, "message": {"text": "a"}}))
        self.assertFalse(updates.enqueue({"update_id": 1, "message": {"text": "a"}}))
        self.assertTrue(updates.enqueue({"update_id": 2}))
        self.assertTrue(updates.enqueue({"update_id": 3}))
        # update_id=1 was evicted when max_seen=2 was exceeded
        self.assertTrue(updates.enqueue({"update_id": 1}))

    def test_http_health_and_webhook_validation(self):
        updates = UpdateQueue()
        secret = "test-secret"
        handler_cls = make_handler("/webhook", secret, updates.enqueue)

        status, body = _dispatch(handler_cls, "GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"ok")

        status, body = _dispatch(
            handler_cls,
            "POST",
            "/webhook",
            headers={
                "Content-Type": "application/json",
                "X-Telegram-Bot-Api-Secret-Token": secret,
            },
            body=json.dumps({"update_id": 42, "message": {"text": "hi"}}).encode(),
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, b"ok")
        self.assertEqual(updates.queue.get(timeout=1)["update_id"], 42)

        status, _ = _dispatch(
            handler_cls,
            "POST",
            "/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            body=b'{"update_id": 43}',
        )
        self.assertEqual(status, 403)

        status, _ = _dispatch(
            handler_cls,
            "POST",
            "/other",
            headers={"X-Telegram-Bot-Api-Secret-Token": secret},
            body=b'{"update_id": 44}',
        )
        self.assertEqual(status, 404)

        status, _ = _dispatch(
            handler_cls,
            "POST",
            "/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": secret},
            body=b"not-json",
        )
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
