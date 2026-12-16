"""Telegram long-polling bot. The live link is t.me/<bot username>."""

from __future__ import annotations

import html
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from fintechbot.agent import Agent
from fintechbot.chart import chart_images
from fintechbot.db import load

ROOT = Path(__file__).resolve().parents[1]


def load_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def api(token: str, method: str, payload: dict | None = None) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode())


_api = api


def _download(token: str, file_id: str) -> tuple[bytes, str]:
    info = _api(token, "getFile", {"file_id": file_id})
    file_path = info["result"]["file_path"]
    url = f"https://api.telegram.org/file/bot{token}/{file_path}"
    with urllib.request.urlopen(url, timeout=60) as response:
        audio = response.read()
    mime = "audio/ogg"
    if file_path.endswith(".mp3"):
        mime = "audio/mpeg"
    elif file_path.endswith(".m4a") or file_path.endswith(".mp4"):
        mime = "audio/mp4"
    elif file_path.endswith(".wav"):
        mime = "audio/wav"
    return audio, mime


def _send_photo(token: str, chat_id: int, png: bytes, caption: str) -> None:
    boundary = "fintechbotchart"
    body = b"".join(
        [
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'.encode(),
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="caption"\r\n\r\n{caption[:1000]}\r\n'.encode(),
            f"--{boundary}\r\n".encode(),
            b'Content-Disposition: form-data; name="photo"; filename="chart.png"\r\n',
            b"Content-Type: image/png\r\n\r\n",
            png,
            b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
    )
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        json.loads(response.read().decode())


def split_message(text: str, limit: int = 4000) -> list[str]:
    """Split long replies on line boundaries so words and HTML tags stay intact."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines():
        added = len(line) + (1 if current else 0)
        if current and current_len + added > limit:
            chunks.append("\n".join(current))
            current = []
            current_len = 0
        while len(line) > limit:
            cut = line.rfind(" ", 0, limit + 1)
            if cut <= 0:
                cut = limit
            chunks.append(line[:cut].rstrip())
            line = line[cut:].lstrip()
        if line or current:
            current.append(line)
            current_len += len(line) + (1 if len(current) > 1 else 0)
    if current:
        chunks.append("\n".join(current))
    return chunks or [text]


def _send(token: str, chat_id: int, text: str, parse_mode: str | None = "HTML") -> None:
    # Telegram messages cap at 4096 characters.
    for chunk in split_message(text, 4000):
        payload: dict = {"chat_id": chat_id, "text": chunk}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        try:
            _api(token, "sendMessage", payload)
        except urllib.error.HTTPError as exc:
            if parse_mode and exc.code == 400:
                _api(token, "sendMessage", {"chat_id": chat_id, "text": chunk})
            else:
                raise


def require_token() -> str:
    """Load .env if present and return the configured Telegram bot token."""
    load_env()
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing. Put it in .env.")
    return token


def start_agent() -> Agent:
    """Load the workbook into SQLite and construct the Gemini tool agent."""
    print("Loading workbook into SQLite...")
    conn = load()
    return Agent(conn)


def handle_update(
    token: str,
    agent: Agent,
    update: dict,
    histories: dict[int, list],
    memories: dict[int, dict],
) -> None:
    """Process one Telegram update dictionary and send the reply/charts."""
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return
    text = message.get("text")
    voice = message.get("voice") or message.get("audio")
    if voice and not text:
        try:
            audio, mime = _download(token, voice["file_id"])
            if voice.get("mime_type"):
                mime = voice["mime_type"]
            text = agent.transcribe(audio, mime)
        except Exception as exc:  # noqa: BLE001
            print("Voice error:", exc)
            _send(token, chat_id, "I got the voice note, but I could not transcribe it. Type the question instead.")
            return
        if not text:
            _send(token, chat_id, "I could not hear any words in that voice note. Try again or type the question.")
            return
        print(f"Heard: {text}")
        _send(token, chat_id, f"<i>Heard:</i> {html.escape(text, quote=False)}")
    if not text:
        return
    if text.startswith("/start"):
        _send(
            token,
            chat_id,
            (
                "<b>Namma Oota Finance Bot</b>\n"
                "Ask about Sep–Nov 2026 by text or voice note.\n\n"
                "<i>Try asking:</i>\n"
                "• How much did Zomato pay us in October, and does it match our sales?\n"
                "• Which vendors haven't we paid, and how much do we owe them?\n"
                "• Which outlet did best last month?"
            ),
        )
        return
    print(f"Q: {text}")
    results: list[dict] = []
    try:
        reply, history, results, memory = agent.ask(text, histories.get(chat_id), memories.get(chat_id))
        histories[chat_id] = history[-24:]
        memories[chat_id] = memory
    except Exception as exc:  # noqa: BLE001 — show a safe failure on the chat
        print("Agent error:", exc)
        reply = "The books are up, but the model call failed. Try that question again in a minute."
    _send(token, chat_id, reply)
    for caption, png in chart_images(results):
        try:
            _send_photo(token, chat_id, png, caption)
        except Exception as exc:  # noqa: BLE001
            print("Chart send failed:", exc)
    print("A sent.")


def run_polling(token: str, agent: Agent) -> None:
    """Run the Telegram long-polling loop."""
    me = api(token, "getMe")
    username = me["result"]["username"]
    print(f"Bot is live (polling) at https://t.me/{username}")
    offset = 0
    histories: dict[int, list] = {}
    memories: dict[int, dict] = {}
    while True:
        try:
            updates = api(token, "getUpdates", {"timeout": 50, "offset": offset})
        except (urllib.error.URLError, TimeoutError) as exc:
            print("Telegram poll failed:", exc)
            time.sleep(3)
            continue
        for update in updates.get("result", []):
            offset = update["update_id"] + 1
            handle_update(token, agent, update, histories, memories)


def main() -> None:
    token = require_token()
    agent = start_agent()
    run_polling(token, agent)


if __name__ == "__main__":
    main()
