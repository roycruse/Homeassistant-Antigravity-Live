#!/usr/bin/env python3
"""Local dual-stack HTTP bridge between Home Assistant and Google Antigravity CLI (agy)."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(os.environ.get("AGY_BRIDGE_DIR", "/data/agy_bridge"))
TOKEN_FILE = BRIDGE_DIR / "token"
SESSION_FILE = BRIDGE_DIR / "sessions.json"
LOG_FILE = BRIDGE_DIR / "bridge.log"
AGY_BIN = os.environ.get("AGY_BIN", "/root/.local/bin/agy")
LISTEN_HOST = os.environ.get("AGY_BRIDGE_HOST", "::")
LISTEN_PORT = int(os.environ.get("AGY_BRIDGE_PORT", "8765"))
SESSION_IDLE_TTL_SECONDS = int(os.environ.get("AGY_SESSION_TTL", "1800"))
DEFAULT_EFFORT = os.environ.get("AGY_EFFORT", "low")
SUBPROCESS_TIMEOUT = int(os.environ.get("AGY_TIMEOUT", "180"))

VOICE_PREFIX = (
    "[Voice session via Home Assistant Antigravity Live. "
    "Reply in natural, concise spoken prose suitable for text-to-speech: "
    "usually 1 to 4 crisp sentences unless the user asks for deeper detail. "
    "Avoid markdown tables, raw URLs, code blocks, bullet symbols, or long file paths; "
    "use plain human-readable names instead. "
    "You have read/write access to this Home Assistant configuration and can inspect logs, "
    "configs, uploaded snapshots (/homeassistant/www/agy_uploads/latest.jpg), and entities directly. "
    "Always ask for brief verbal confirmation before destructive actions like deleting files, "
    "rebooting the host, or stopping critical add-ons. "
    "Note: inside Home Assistant's Terminal & SSH container, terminal commands may require BypassSandbox: true.]\n\n"
    "User says: "
)

RESET_PHRASES = {
    "new conversation",
    "start a new conversation",
    "start new conversation",
    "new chat",
    "start a new chat",
    "reset conversation",
    "start fresh",
    "clear conversation",
}

BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler(),
    ],
)
LOGGER = logging.getLogger("agy_bridge")

_LOCK = threading.Lock()


def load_or_create_token() -> str:
    if TOKEN_FILE.exists():
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    tok = secrets.token_hex(32)
    TOKEN_FILE.write_text(tok + "\n", encoding="utf-8")
    os.chmod(TOKEN_FILE, 0o600)
    return tok


AUTH_TOKEN = load_or_create_token()


def load_session_state() -> dict[str, Any]:
    if SESSION_FILE.exists():
        try:
            return json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"active_conversation_id": None, "last_used": 0.0, "ha_map": {}}


def save_session_state(state: dict[str, Any]) -> None:
    tmp = SESSION_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(SESSION_FILE)


def clean_for_speech(text: str) -> str:
    """Convert markdown-heavy agent text into clean, natural spoken prose."""
    if not text:
        return "I didn't get a response back."
    text = re.sub(r"```[\s\S]*?```", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+|file://\S+", "", text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^\s*[-*•]\s+", "", text)
    text = re.sub(r"[*_`~]+", "", text)
    text = re.sub(r"(?m)^\s*\|?[\s:-]+\|[\s|:-]*$", "", text)
    text = text.replace("|", ", ")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    cleaned = " ".join(lines)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned or "Done."


def run_agy_turn(
    user_text: str,
    ha_conversation_id: str | None = None,
    voice_mode: bool = True,
    force_reset: bool = False,
) -> dict[str, Any]:
    norm = re.sub(r"[.!?]+$", "", user_text.strip().lower())
    with _LOCK:
        state = load_session_state()
        now = time.time()

        if force_reset or norm in RESET_PHRASES:
            state["active_conversation_id"] = None
            state["last_used"] = 0.0
            state["ha_map"] = {}
            save_session_state(state)
            LOGGER.info("Reset voice conversation on request: %r", user_text)
            return {
                "status": "ok",
                "speech": "Started a fresh conversation. What would you like to look at?",
                "raw": "Started a fresh conversation. What would you like to look at?",
                "agy_conversation_id": None,
                "duration_seconds": 0.0,
            }

        agy_conv_id: str | None = None
        if ha_conversation_id and ha_conversation_id in state.get("ha_map", {}):
            agy_conv_id = state["ha_map"][ha_conversation_id]
        elif (
            state.get("active_conversation_id")
            and (now - float(state.get("last_used", 0.0))) <= SESSION_IDLE_TTL_SECONDS
        ):
            agy_conv_id = state["active_conversation_id"]

        if agy_conv_id:
            prompt = user_text
        else:
            prompt = (VOICE_PREFIX + user_text) if voice_mode else user_text

        effort = DEFAULT_EFFORT
        if any(k in norm for k in ("deep dive", "think hard", "thoroughly", "full audit")):
            effort = "high"

        cmd = [
            AGY_BIN,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--effort",
            effort,
            "--dangerously-skip-permissions",
        ]
        if agy_conv_id:
            cmd.extend(["--conversation", agy_conv_id])

        LOGGER.info(
            "Running agy (conv=%s, effort=%s): %s",
            agy_conv_id or "NEW",
            effort,
            user_text[:140],
        )
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd="/root",
                capture_output=True,
                text=True,
                timeout=SUBPROCESS_TIMEOUT,
                env={**os.environ, "HOME": "/root"},
            )
        except subprocess.TimeoutExpired:
            LOGGER.error("agy timed out after %ss", SUBPROCESS_TIMEOUT)
            return {
                "status": "error",
                "speech": "Sorry, that took longer than three minutes and timed out. Ask me to check the result or try a shorter question.",
                "raw": "Timeout",
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": round(time.monotonic() - t0, 2),
            }

        elapsed = round(time.monotonic() - t0, 2)
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()

        parsed: dict[str, Any] | None = None
        for line in reversed(stdout.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    parsed = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue

        if not parsed:
            LOGGER.error(
                "Failed to parse agy JSON (rc=%s, elapsed=%ss): stdout=%r stderr=%r",
                proc.returncode,
                elapsed,
                stdout[-400:],
                stderr[-400:],
            )
            return {
                "status": "error",
                "speech": "Sorry, Antigravity returned an unexpected response. Check the bridge log in Terminal & SSH.",
                "raw": stderr or stdout,
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": elapsed,
            }

        if parsed.get("status") != "SUCCESS":
            err_msg = parsed.get("error") or "Unknown error"
            LOGGER.error("agy returned status=%s error=%s", parsed.get("status"), err_msg)
            if agy_conv_id and "conversation" in str(err_msg).lower():
                state["active_conversation_id"] = None
                save_session_state(state)
            return {
                "status": "error",
                "speech": f"Sorry, Antigravity hit an error: {str(err_msg)[:160]}",
                "raw": str(err_msg),
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": elapsed,
            }

        new_conv_id = parsed.get("conversation_id") or agy_conv_id
        raw_resp = (parsed.get("response") or "").strip()
        speech_resp = clean_for_speech(raw_resp) if voice_mode else raw_resp

        if new_conv_id:
            state["active_conversation_id"] = new_conv_id
            state["last_used"] = time.time()
            if ha_conversation_id:
                ha_map = state.setdefault("ha_map", {})
                ha_map[ha_conversation_id] = new_conv_id
                if len(ha_map) > 50:
                    for old_k in list(ha_map.keys())[:-50]:
                        ha_map.pop(old_k, None)
            save_session_state(state)

        LOGGER.info(
            "agy OK in %ss (conv=%s): %s",
            elapsed,
            new_conv_id,
            speech_resp[:160],
        )
        return {
            "status": "ok",
            "speech": speech_resp,
            "raw": raw_resp,
            "agy_conversation_id": new_conv_id,
            "duration_seconds": elapsed,
        }


class AgyBridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        LOGGER.debug("HTTP %s - %s", self.address_string(), format % args)

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _check_auth(self) -> bool:
        auth = self.headers.get("Authorization", "")
        if auth == f"Bearer {AUTH_TOKEN}":
            return True
        self._send_json(401, {"status": "error", "error": "unauthorized"})
        return False

    def do_GET(self) -> None:
        if self.path == "/health":
            if not self._check_auth():
                return
            self._send_json(
                200,
                {
                    "status": "ok",
                    "agy_exists": os.path.isfile(AGY_BIN),
                    "effort": DEFAULT_EFFORT,
                },
            )
            return
        self._send_json(404, {"status": "error", "error": "not found"})

    def do_POST(self) -> None:
        if self.path != "/chat":
            self._send_json(404, {"status": "error", "error": "not found"})
            return
        if not self._check_auth():
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw_body.decode("utf-8"))
        except Exception as err:
            self._send_json(400, {"status": "error", "error": f"bad json: {err}"})
            return

        text = str(data.get("text") or "").strip()
        if not text:
            self._send_json(400, {"status": "error", "error": "missing text"})
            return

        result = run_agy_turn(
            user_text=text,
            ha_conversation_id=data.get("ha_conversation_id"),
            voice_mode=bool(data.get("voice_mode", True)),
            force_reset=bool(data.get("reset", False)),
        )
        self._send_json(200, result)


class DualStackHTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def main() -> None:
    server = DualStackHTTPServer((LISTEN_HOST, LISTEN_PORT), AgyBridgeHandler)
    LOGGER.info(
        "AGY Bridge listening dual-stack on [%s]:%s (agy=%s, effort=%s)",
        LISTEN_HOST,
        LISTEN_PORT,
        AGY_BIN,
        DEFAULT_EFFORT,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
