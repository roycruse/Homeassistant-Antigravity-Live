#!/usr/bin/env python3
"""Local HTTP bridge between Home Assistant Assist and Antigravity CLI (agy)."""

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

BRIDGE_DIR = Path("/data/agy_bridge")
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
    "[Voice session via Home Assistant Assist. "
    "Reply in natural, concise spoken English suitable for text-to-speech: "
    "usually 1 to 4 crisp sentences unless the user asks for deeper detail. "
    "Avoid markdown tables, raw URLs, code blocks, bullet symbols, or long file paths; "
    "use plain human-readable names instead. "
    "You have full read and write access to this Home Assistant system and can inspect logs, "
    "configs, and live devices directly, but always ask for brief verbal confirmation before "
    "destructive actions like deleting files, rebooting the host, or stopping critical add-ons. "
    "Note: inside core-ssh, terminal commands require BypassSandbox: true.]\n\n"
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
    # Remove fenced code blocks completely (keep a short spoken hint)
    text = re.sub(r"```[\s\S]*?```", " ", text)
    # Replace markdown links [label](url) with just label
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # Strip raw URLs
    text = re.sub(r"https?://\S+|file://\S+", "", text)
    # Remove markdown headings, bold/italic/code markers, list bullets
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^\s*[-*•]\s+", "", text)
    text = re.sub(r"[*_`~]+", "", text)
    # Remove markdown table borders/pipes
    text = re.sub(r"(?m)^\s*\|?[\s:-]+\|[\s|:-]*$", "", text)
    text = text.replace("|", ", ")
    # Collapse whitespace and blank lines into crisp pauses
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

        if not (os.path.isfile(AGY_BIN) and os.access(AGY_BIN, os.X_OK)):
            LOGGER.error("agy binary not found or not executable at %s", AGY_BIN)
            return {
                "status": "error",
                "speech": f"Antigravity CLI is not installed at {AGY_BIN}. Reinstall or re-link agy in Terminal & SSH.",
                "raw": f"agy binary not found at {AGY_BIN}",
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": 0.0,
            }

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
        # agy may emit non-JSON diagnostic lines before the final JSON line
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
                "speech": "Sorry, Antigravity returned an unexpected response. Check the bridge log in core SSH.",
                "raw": stderr or stdout,
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": elapsed,
            }

        if parsed.get("status") != "SUCCESS":
            err_msg = parsed.get("error") or "Unknown error"
            LOGGER.error("agy returned status=%s error=%s", parsed.get("status"), err_msg)
            # If resume failed (e.g. stale conversation), clear active_conversation_id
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
                # Bound map size to last 50 HA conversation IDs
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


def _extract_update_steps(su: dict[str, Any]) -> list[dict[str, str]] | None:
    """Extract normalized checklist steps from an agy update_steps tool call."""
    tool_info = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
    tool_name = str(su.get("tool_name") or tool_info.get("name") or "").strip()
    if tool_name != "update_steps":
        return None
    params = tool_info.get("parameters") if isinstance(tool_info.get("parameters"), dict) else {}
    raw_steps = params.get("steps")
    if not isinstance(raw_steps, list):
        return None
    out: list[dict[str, str]] = []
    valid_statuses = {"pending", "in_progress", "done", "skipped", "failed"}
    for item in raw_steps[:12]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        status = str(item.get("status") or "pending").strip().lower()
        if status not in valid_statuses:
            status = "pending"
        out.append({"title": title[:100], "status": status})
    return out or None


def _clean_live_line(text: str, max_len: int = 110) -> str:
    """Clean a single live progress line for the rapidly-updating header."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[*_`#]+", "", text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    latest = re.sub(r"\s{2,}", " ", lines[-1]).strip()
    if len(latest) > max_len:
        latest = latest[: max_len - 3].rstrip() + "..."
    return latest


def _describe_step_update(su: dict[str, Any]) -> str | None:
    """Turn an agy stream-json step_update into a concise, real human-readable status line."""
    step_type = str(su.get("step_type") or "").strip()
    state = str(su.get("state") or "").strip().upper()
    if step_type in ("", "user_input"):
        return None
    if step_type == "agent_response":
        if state == "ACTIVE":
            return "Drafting response..."
        return None
    # Check for real thought/thinking text
    for key in ("thinking", "thought", "thinking_delta", "thought_delta"):
        val = su.get(key)
        if isinstance(val, str) and val.strip():
            return _clean_live_line(val, max_len=110) or None
    # Check for tool metadata (nested in tool_info.parameters or top-level)
    tool_info = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
    params = tool_info.get("parameters") if isinstance(tool_info.get("parameters"), dict) else {}
    tool_name = str(su.get("tool_name") or tool_info.get("name") or step_type).strip()
    if tool_name == "update_steps":
        return None
    summary = str(
        params.get("toolSummary")
        or su.get("tool_summary")
        or su.get("summary")
        or ""
    ).strip()
    if summary:
        return summary[:96]
    path = str(
        params.get("Path")
        or params.get("AbsolutePath")
        or params.get("TargetFile")
        or params.get("DirectoryPath")
        or su.get("path")
        or su.get("file_path")
        or ""
    ).strip()
    if path:
        base = os.path.basename(path) or path
        if "read" in tool_name or "view" in tool_name:
            return f"Reading {base}"
        if "edit" in tool_name or "replace" in tool_name or "write" in tool_name:
            return f"Updating {base}"
        if "list" in tool_name:
            return f"Listing {base}"
        return f"{tool_name}: {base}"
    cmd = str(
        params.get("CommandLine")
        or su.get("command")
        or su.get("command_line")
        or ""
    ).strip()
    if cmd:
        short_cmd = cmd.splitlines()[0][:72]
        return f"Running: {short_cmd}"
    query = str(params.get("Query") or params.get("Pattern") or "").strip()
    if query:
        return f"Searching: {query[:72]}"
    pretty = tool_name.replace("_", " ").strip().capitalize()
    return f"{pretty}..." if pretty else None


def run_agy_turn_stream(
    user_text: str,
    ha_conversation_id: str | None,
    voice_mode: bool,
    force_reset: bool,
    emit: Any,
) -> dict[str, Any]:
    """Run agy with --output-format stream-json, emitting real thought/step updates."""
    with _LOCK:
        state = load_session_state()
        now = time.time()
        norm = re.sub(r"[^a-z0-9 ]+", "", user_text.lower()).strip()

        if force_reset or norm in RESET_PHRASES:
            state["active_conversation_id"] = None
            state["last_used"] = 0.0
            if ha_conversation_id:
                state.get("ha_map", {}).pop(ha_conversation_id, None)
            save_session_state(state)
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
            "stream-json",
            "--effort",
            effort,
            "--dangerously-skip-permissions",
        ]
        if agy_conv_id:
            cmd.extend(["--conversation", agy_conv_id])

        if not (os.path.isfile(AGY_BIN) and os.access(AGY_BIN, os.X_OK)):
            LOGGER.error("agy binary not found or not executable at %s", AGY_BIN)
            return {
                "status": "error",
                "speech": f"Antigravity CLI is not installed at {AGY_BIN}. Reinstall or re-link agy in Terminal & SSH.",
                "raw": f"agy binary not found at {AGY_BIN}",
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": 0.0,
            }

        LOGGER.info(
            "Streaming agy (conv=%s, effort=%s): %s",
            agy_conv_id or "NEW",
            effort,
            user_text[:140],
        )
        t0 = time.monotonic()
        proc = subprocess.Popen(
            cmd,
            cwd="/root",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env={**os.environ, "HOME": "/root"},
        )

        stderr_chunks: list[str] = []

        def _drain_stderr() -> None:
            if proc.stderr is None:
                return
            try:
                while True:
                    chunk = proc.stderr.read(4096)
                    if not chunk:
                        break
                    stderr_chunks.append(chunk)
                    # Cap buffered stderr chunks to avoid unbounded growth
                    if len(stderr_chunks) > 8:
                        del stderr_chunks[:-4]
            except Exception:
                pass

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        parsed_result: dict[str, Any] | None = None
        last_emitted_text = ""
        last_steps_sig = ""
        has_explicit_steps = False
        auto_steps: list[dict[str, str]] = []
        auto_step_idx_map: dict[Any, int] = {}
        agent_text_buf: dict[Any, str] = {}
        last_delta_emit = 0.0

        def emit_thought(text: str) -> None:
            nonlocal last_emitted_text
            clean = text.strip()
            if not clean or clean == last_emitted_text:
                return
            last_emitted_text = clean
            emit({"type": "thought", "text": clean})

        def emit_steps(steps_list: list[dict[str, str]]) -> None:
            nonlocal last_steps_sig
            if not steps_list:
                return
            sig = json.dumps(steps_list, sort_keys=True)
            if sig == last_steps_sig:
                return
            last_steps_sig = sig
            emit({"type": "steps", "steps": steps_list})

        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                if (time.monotonic() - t0) > SUBPROCESS_TIMEOUT:
                    proc.kill()
                    raise subprocess.TimeoutExpired(cmd, SUBPROCESS_TIMEOUT)
                line = raw_line.strip()
                if not (line.startswith("{") and line.endswith("}")):
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ev_type = ev.get("event")
                if ev_type == "init":
                    emit_thought("Antigravity session ready")
                elif ev_type == "step_update":
                    su = ev.get("step_update") or {}
                    step_type = str(su.get("step_type") or "").strip()
                    st_state = str(su.get("state") or "").strip().upper()
                    step_idx = su.get("step_index")

                    # 1. Explicit update_steps checklist from Antigravity
                    explicit = _extract_update_steps(su)
                    if explicit:
                        has_explicit_steps = True
                        emit_steps(explicit)
                        active_step = next(
                            (s["title"] for s in explicit if s["status"] == "in_progress"),
                            None,
                        )
                        if active_step:
                            emit_thought(active_step)
                        continue

                    # 2. Tool calls: flash live header + auto-tick checklist when update_steps isn't used
                    if step_type == "tool":
                        desc = _describe_step_update(su)
                        if st_state == "ACTIVE":
                            if desc:
                                emit_thought(desc)
                                if not has_explicit_steps and step_idx not in auto_step_idx_map:
                                    auto_step_idx_map[step_idx] = len(auto_steps)
                                    auto_steps.append(
                                        {"title": desc.rstrip("."), "status": "in_progress"}
                                    )
                                    emit_steps(auto_steps)
                        elif st_state in ("DONE", "COMPLETED", "ERROR", "FAILED"):
                            if not has_explicit_steps and step_idx in auto_step_idx_map:
                                idx = auto_step_idx_map[step_idx]
                                auto_steps[idx]["status"] = (
                                    "failed" if st_state in ("ERROR", "FAILED") else "done"
                                )
                                emit_steps(auto_steps)
                        continue

                    # 3. Streaming agent text_delta narration -> rapidly updating live header
                    if step_type == "agent_response":
                        delta = su.get("text_delta")
                        if isinstance(delta, str) and delta:
                            buf = agent_text_buf.get(step_idx, "") + delta
                            agent_text_buf[step_idx] = buf
                            now_m = time.monotonic()
                            if (
                                st_state == "DONE"
                                or "\n" in delta
                                or (now_m - last_delta_emit) >= 0.25
                            ):
                                live_line = _clean_live_line(buf, max_len=110)
                                if live_line:
                                    last_delta_emit = now_m
                                    emit_thought(live_line)
                        else:
                            desc = _describe_step_update(su)
                            if desc:
                                emit_thought(desc)
                        continue

                    # 4. Any other step_update (e.g. thinking)
                    desc = _describe_step_update(su)
                    if desc:
                        emit_thought(desc)
                elif ev_type == "result":
                    parsed_result = ev.get("result") or ev
                    if not has_explicit_steps and auto_steps:
                        changed = False
                        for item in auto_steps:
                            if item["status"] == "in_progress":
                                item["status"] = "done"
                                changed = True
                        if changed:
                            emit_steps(auto_steps)
            proc.wait(timeout=10)
            stderr_thread.join(timeout=2)
        except subprocess.TimeoutExpired:
            stderr_thread.join(timeout=1)
            LOGGER.error("agy stream timed out after %ss", SUBPROCESS_TIMEOUT)
            return {
                "status": "error",
                "speech": "Sorry, that took longer than three minutes and timed out.",
                "raw": "Timeout",
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": round(time.monotonic() - t0, 2),
            }

        elapsed = round(time.monotonic() - t0, 2)
        stderr_text = "".join(stderr_chunks).strip()
        if not parsed_result or parsed_result.get("status") != "SUCCESS":
            err_msg = (
                (parsed_result or {}).get("error")
                or stderr_text[-300:]
                or f"Unexpected stream response (exit code {proc.returncode})"
            )
            LOGGER.error(
                "agy stream error (rc=%s, elapsed=%ss): %s",
                proc.returncode,
                elapsed,
                err_msg,
            )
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

        new_conv_id = parsed_result.get("conversation_id") or agy_conv_id
        raw_resp = (parsed_result.get("response") or "").strip()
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

        LOGGER.info("agy stream OK in %ss (conv=%s): %s", elapsed, new_conv_id, speech_resp[:160])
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
                    "agy_exists": os.path.isfile(AGY_BIN) and os.access(AGY_BIN, os.X_OK),
                    "effort": DEFAULT_EFFORT,
                },
            )
            return
        self._send_json(404, {"status": "error", "error": "not found"})

    def do_POST(self) -> None:
        if self.path not in ("/chat", "/chat_stream"):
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

        if self.path == "/chat_stream":
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            def emit(obj: dict[str, Any]) -> None:
                try:
                    self.wfile.write((json.dumps(obj) + "\n").encode("utf-8"))
                    self.wfile.flush()
                except Exception:
                    pass

            try:
                result = run_agy_turn_stream(
                    user_text=text,
                    ha_conversation_id=data.get("ha_conversation_id"),
                    voice_mode=bool(data.get("voice_mode", True)),
                    force_reset=bool(data.get("reset", False)),
                    emit=emit,
                )
            except Exception as err:
                LOGGER.exception("Unhandled error in /chat_stream: %s", err)
                result = {
                    "status": "error",
                    "speech": f"Antigravity bridge hit an internal error: {str(err)[:160]}",
                    "raw": str(err),
                    "agy_conversation_id": None,
                    "duration_seconds": 0.0,
                }
            emit({"type": "result", **result})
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
