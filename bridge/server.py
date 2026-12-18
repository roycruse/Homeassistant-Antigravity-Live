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
SUBPROCESS_TIMEOUT = int(os.environ.get("AGY_TIMEOUT", "600"))
STREAM_STALL_TIMEOUT = int(os.environ.get("AGY_STALL_TIMEOUT", "180"))
DEFAULT_PRIMARY_MODEL = os.environ.get("AGY_PRIMARY_MODEL", "gemini-4-neon-high")
MODEL_PREF_FILE = BRIDGE_DIR / "model_pref.json"
QUOTA_FALLBACK_MODEL = os.environ.get("AGY_QUOTA_FALLBACK_MODEL", "claude-opus-5-5-medium")
QUOTA_FALLBACK_HOURS = float(os.environ.get("AGY_QUOTA_FALLBACK_HOURS", "3"))
QUOTA_STATE_FILE = BRIDGE_DIR / "quota_fallback.json"
QUOTA_NOTICE = "Heads up: the Gemini quota limit was hit, so I've switched to Claude in the background until it resets. "


def _is_quota_error(msg: str) -> bool:
    m = (msg or "").lower()
    return any(k in m for k in ("quota", "429", "resource_exhausted", "resource exhausted", "rate limit", "rate-limit", "usage limit", "exhausted your"))


def quota_fallback_active() -> bool:
    try:
        return time.time() < float(json.loads(QUOTA_STATE_FILE.read_text()).get("until", 0))
    except Exception:
        return False


def activate_quota_fallback(reason: str) -> None:
    try:
        import re as _re
        hold = QUOTA_FALLBACK_HOURS * 3600
        mm = _re.search(r"resets in (?:(\d+)h)?(?:(\d+)m)?", reason or "", _re.I)
        if mm and (mm.group(1) or mm.group(2)):
            hold = max(hold, int(mm.group(1) or 0) * 3600 + int(mm.group(2) or 0) * 60)
        QUOTA_STATE_FILE.write_text(json.dumps({"until": time.time() + hold, "model": QUOTA_FALLBACK_MODEL, "reason": reason[:300], "since": time.time()}))
    except Exception:
        pass


def get_model_pref() -> str:
    try:
        return str(json.loads(MODEL_PREF_FILE.read_text()).get("model") or "auto")
    except Exception:
        return "auto"


def set_model_pref(model: str) -> None:
    MODEL_PREF_FILE.write_text(json.dumps({"model": model, "updated": time.time()}))


def clear_quota_fallback() -> None:
    try:
        QUOTA_STATE_FILE.unlink()
    except Exception:
        pass


def primary_model() -> str:
    pref = get_model_pref()
    return DEFAULT_PRIMARY_MODEL if pref in ("", "auto") else pref


def fallback_allowed() -> bool:
    """Auto-fallback only when the primary isn't already the fallback model."""
    return primary_model() != QUOTA_FALLBACK_MODEL


_MODELS_CACHE: dict[str, Any] = {"t": 0.0, "data": []}
_USAGE_CACHE: dict[str, Any] = {"t": 0.0, "data": None}


def list_agy_models() -> list[dict[str, str]]:
    if _MODELS_CACHE["data"] and time.time() - _MODELS_CACHE["t"] < 3600:
        return _MODELS_CACHE["data"]
    try:
        out = subprocess.run([AGY_BIN, "models"], capture_output=True, text=True, timeout=30, env={**os.environ, "HOME": "/root"}).stdout
        models = []
        for line in out.splitlines():
            parts = line.strip().split("\t")
            if len(parts) >= 2 and parts[0] and " " not in parts[0]:
                models.append({"id": parts[0], "name": parts[1]})
        if models:
            _MODELS_CACHE.update(t=time.time(), data=models)
        return models
    except Exception as err:
        LOGGER.warning("agy models failed: %s", err)
        return _MODELS_CACHE["data"]


def get_agy_usage(force: bool = False) -> dict[str, Any] | None:
    if not force and _USAGE_CACHE["data"] and time.time() - _USAGE_CACHE["t"] < 60:
        return _USAGE_CACHE["data"]
    try:
        out = subprocess.run([AGY_BIN, "usage", "--json"], capture_output=True, text=True, timeout=30, env={**os.environ, "HOME": "/root"}).stdout
        for line in reversed(out.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                data = json.loads(line)
                groups = ((data.get("command") or {}).get("data") or {}).get("groups") or []
                res = {"groups": [
                    {"name": g.get("name"), "buckets": [
                        {"id": b.get("id"), "window": b.get("window"), "name": b.get("name"),
                         "remaining": b.get("remaining_fraction"), "reset_time": b.get("reset_time"),
                         "description": b.get("description")}
                        for b in (g.get("buckets") or [])]}
                    for g in groups], "fetched": time.time()}
                _USAGE_CACHE.update(t=time.time(), data=res)
                return res
    except Exception as err:
        LOGGER.warning("agy usage failed: %s", err)
    return _USAGE_CACHE["data"]


def model_status() -> dict[str, Any]:
    fb = quota_fallback_active()
    until = None
    if fb:
        try:
            until = json.loads(QUOTA_STATE_FILE.read_text()).get("until")
        except Exception:
            pass
    names = {m["id"]: m["name"] for m in (_MODELS_CACHE["data"] or [])}
    act = active_model()
    return {
        "pref": get_model_pref(),
        "primary": primary_model(),
        "active": act,
        "active_name": names.get(act, act),
        "fallback_model": QUOTA_FALLBACK_MODEL,
        "fallback_active": fb,
        "fallback_until": until,
    }


def model_args() -> list[str]:
    m = QUOTA_FALLBACK_MODEL if quota_fallback_active() else primary_model()
    return ["--model", m] if m else []


def active_model() -> str | None:
    return QUOTA_FALLBACK_MODEL if quota_fallback_active() else primary_model()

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

AGY_SETTINGS_PATHS = (
    Path("/root/.gemini/antigravity-cli/settings.json"),
    Path("/data/.gemini/antigravity-cli/settings.json"),
)
_EFFORT_UNSUPPORTED_MODELS: set[str] = set()


def get_configured_agy_model() -> str | None:
    """Return the configured model from agy settings.json if present."""
    return QUOTA_FALLBACK_MODEL if quota_fallback_active() else primary_model()
    for path in AGY_SETTINGS_PATHS:
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                model = str(data.get("model") or "").strip()
                return model or None
            except Exception:
                return None
    return None


def resolve_effort(user_norm: str, configured_model: str | None) -> str | None:
    """Return CLI --effort value, or None when the model manages effort itself."""
    base_effort = DEFAULT_EFFORT.strip()
    if base_effort.lower() in ("", "auto", "default"):
        return None
    if configured_model:
        model_lower = configured_model.lower()
        if "orchestrator" in model_lower or model_lower in _EFFORT_UNSUPPORTED_MODELS:
            return None
    if any(k in user_norm for k in ("deep dive", "think hard", "thoroughly", "full audit")):
        return "high"
    return base_effort


def _is_effort_unsupported_error(err_msg: str) -> bool:
    """Return True if agy rejected --effort for the active model."""
    lower = err_msg.lower()
    return ("--effort" in lower or "effort" in lower) and "not supported" in lower


def _format_timeout_speech(seconds: int, stalled: bool = False) -> str:
    """Format a user-friendly spoken timeout message."""
    mins = max(1, round(seconds / 60))
    unit = "minute" if mins == 1 else "minutes"
    if stalled:
        return f"Sorry, Antigravity stopped responding for {mins} {unit} and timed out."
    return f"Sorry, that took longer than {mins} {unit} and timed out."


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

        configured_model = get_configured_agy_model()
        effort = resolve_effort(norm, configured_model)

        if not (os.path.isfile(AGY_BIN) and os.access(AGY_BIN, os.X_OK)):
            LOGGER.error("agy binary not found or not executable at %s", AGY_BIN)
            return {
                "status": "error",
                "speech": f"Antigravity CLI is not installed at {AGY_BIN}. Reinstall or re-link agy in Terminal & SSH.",
                "raw": f"agy binary not found at {AGY_BIN}",
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": 0.0,
            }

        def _exec_turn(use_effort: str | None) -> tuple[dict[str, Any] | None, int, float, str, str]:
            cmd = [
                AGY_BIN,
                "-p",
                prompt,
                "--output-format",
                "json",
            ]
            cmd.extend(model_args())
            if use_effort and not model_args():
                cmd.extend(["--effort", use_effort])
            cmd.append("--dangerously-skip-permissions")
            if agy_conv_id:
                cmd.extend(["--conversation", agy_conv_id])

            LOGGER.info(
                "Running agy (conv=%s, model=%s, effort=%s): %s",
                agy_conv_id or "NEW",
                configured_model or "default",
                use_effort or "model-managed",
                user_text[:140],
            )
            t0 = time.monotonic()
            proc = subprocess.run(
                cmd,
                cwd="/root",
                capture_output=True,
                text=True,
                timeout=SUBPROCESS_TIMEOUT,
                env={**os.environ, "HOME": "/root"},
            )
            elapsed_s = round(time.monotonic() - t0, 2)
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            parsed_json: dict[str, Any] | None = None
            # agy may emit non-JSON diagnostic lines before the final JSON line
            for line in reversed(out.splitlines()):
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        parsed_json = json.loads(line)
                        break
                    except json.JSONDecodeError:
                        continue
            return parsed_json, proc.returncode, elapsed_s, out, err

        t_start = time.monotonic()
        try:
            parsed, rc, elapsed, stdout, stderr = _exec_turn(effort)
        except subprocess.TimeoutExpired:
            LOGGER.error("agy timed out after %ss", SUBPROCESS_TIMEOUT)
            return {
                "status": "error",
                "speech": f"{_format_timeout_speech(SUBPROCESS_TIMEOUT)} Ask me to check the result or try a shorter question.",
                "raw": "Timeout",
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": round(time.monotonic() - t_start, 2),
            }

        if effort:
            retry_err = ""
            if not parsed:
                retry_err = stderr or stdout
            elif parsed.get("status") != "SUCCESS":
                retry_err = str(parsed.get("error") or "")
            if retry_err and _is_effort_unsupported_error(retry_err):
                if configured_model:
                    _EFFORT_UNSUPPORTED_MODELS.add(configured_model.lower())
                LOGGER.warning(
                    "Model %s rejected --effort=%s; retrying without --effort",
                    configured_model or "default",
                    effort,
                )
                try:
                    parsed, rc, elapsed, stdout, stderr = _exec_turn(None)
                except subprocess.TimeoutExpired:
                    LOGGER.error("agy timed out after %ss on retry", SUBPROCESS_TIMEOUT)
                    return {
                        "status": "error",
                        "speech": f"{_format_timeout_speech(SUBPROCESS_TIMEOUT)} Ask me to check the result or try a shorter question.",
                        "raw": "Timeout",
                        "agy_conversation_id": agy_conv_id,
                        "duration_seconds": round(time.monotonic() - t_start, 2),
                    }

        quota_switched = False
        _qerr = (stderr or stdout) if not parsed else (str(parsed.get("error") or "") if parsed.get("status") != "SUCCESS" else "")
        if _qerr and _is_quota_error(_qerr) and not quota_fallback_active() and fallback_allowed():
            LOGGER.warning("Quota limit hit (%s); switching to %s", _qerr[:200], QUOTA_FALLBACK_MODEL)
            activate_quota_fallback(_qerr)
            quota_switched = True
            try:
                parsed, rc, elapsed, stdout, stderr = _exec_turn(None)
            except subprocess.TimeoutExpired:
                return {"status": "error", "speech": QUOTA_NOTICE + "But the retry timed out.", "raw": "Timeout", "agy_conversation_id": agy_conv_id, "duration_seconds": round(time.monotonic() - t_start, 2)}

        if not parsed:
            LOGGER.error(
                "Failed to parse agy JSON (rc=%s, elapsed=%ss): stdout=%r stderr=%r",
                rc,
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
        if quota_switched:
            speech_resp = QUOTA_NOTICE + speech_resp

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
    if tool_name == "exit_plan_mode":
        return "Executing plan..."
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

        configured_model = get_configured_agy_model()
        effort = resolve_effort(norm, configured_model)

        if not (os.path.isfile(AGY_BIN) and os.access(AGY_BIN, os.X_OK)):
            LOGGER.error("agy binary not found or not executable at %s", AGY_BIN)
            return {
                "status": "error",
                "speech": f"Antigravity CLI is not installed at {AGY_BIN}. Reinstall or re-link agy in Terminal & SSH.",
                "raw": f"agy binary not found at {AGY_BIN}",
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": 0.0,
            }

        last_emitted_text = ""
        last_steps_sig = ""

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

        def _exec_stream(use_effort: str | None) -> tuple[dict[str, Any] | None, int | None, float, str]:
            cmd = [
                AGY_BIN,
                "-p",
                prompt,
                "--output-format",
                "stream-json",
            ]
            cmd.extend(model_args())
            if use_effort and not model_args():
                cmd.extend(["--effort", use_effort])
            cmd.append("--dangerously-skip-permissions")
            if agy_conv_id:
                cmd.extend(["--conversation", agy_conv_id])

            LOGGER.info(
                "Streaming agy (conv=%s, model=%s, effort=%s): %s",
                agy_conv_id or "NEW",
                configured_model or "default",
                use_effort or "model-managed",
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
            last_activity = [time.monotonic()]
            timeout_reason: list[str | None] = [None]
            watchdog_done = threading.Event()

            def _drain_stderr() -> None:
                if proc.stderr is None:
                    return
                try:
                    while True:
                        chunk = proc.stderr.read(4096)
                        if not chunk:
                            break
                        last_activity[0] = time.monotonic()
                        stderr_chunks.append(chunk)
                        # Cap buffered stderr chunks to avoid unbounded growth
                        if len(stderr_chunks) > 8:
                            del stderr_chunks[:-4]
                except Exception:
                    pass

            stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
            stderr_thread.start()

            def _watchdog() -> None:
                while not watchdog_done.wait(1.0):
                    if proc.poll() is not None:
                        break
                    now_m = time.monotonic()
                    if (now_m - t0) > SUBPROCESS_TIMEOUT:
                        timeout_reason[0] = "total"
                        try:
                            proc.kill()
                        except Exception:
                            pass
                        break
                    if STREAM_STALL_TIMEOUT > 0 and (now_m - last_activity[0]) > STREAM_STALL_TIMEOUT:
                        timeout_reason[0] = "stall"
                        try:
                            proc.kill()
                        except Exception:
                            pass
                        break

            watchdog_thread = threading.Thread(target=_watchdog, daemon=True)
            watchdog_thread.start()

            parsed_res: dict[str, Any] | None = None
            has_explicit_steps = False
            auto_steps: list[dict[str, str]] = []
            auto_step_idx_map: dict[Any, int] = {}
            agent_text_buf: dict[Any, str] = {}
            last_delta_emit = 0.0

            try:
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    last_activity[0] = time.monotonic()
                    if timeout_reason[0] is not None:
                        break
                    if (time.monotonic() - t0) > SUBPROCESS_TIMEOUT:
                        timeout_reason[0] = "total"
                        proc.kill()
                        break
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
                        parsed_res = ev.get("result") or ev
                        if not has_explicit_steps and auto_steps:
                            changed = False
                            for item in auto_steps:
                                if item["status"] == "in_progress":
                                    item["status"] = "done"
                                    changed = True
                            if changed:
                                emit_steps(auto_steps)
                if timeout_reason[0] == "stall":
                    raise subprocess.TimeoutExpired(cmd, STREAM_STALL_TIMEOUT, output="stall")
                if timeout_reason[0] == "total":
                    raise subprocess.TimeoutExpired(cmd, SUBPROCESS_TIMEOUT, output="total")
                proc.wait(timeout=10)
                stderr_thread.join(timeout=2)
            except subprocess.TimeoutExpired:
                stderr_thread.join(timeout=1)
                raise
            finally:
                watchdog_done.set()
                watchdog_thread.join(timeout=2)

            elapsed_s = round(time.monotonic() - t0, 2)
            return parsed_res, proc.returncode, elapsed_s, "".join(stderr_chunks).strip()

        t_start = time.monotonic()
        try:
            parsed_result, proc_rc, elapsed, stderr_text = _exec_stream(effort)
        except subprocess.TimeoutExpired as exc:
            stalled = exc.output == "stall"
            limit_s = STREAM_STALL_TIMEOUT if stalled else SUBPROCESS_TIMEOUT
            if stalled:
                LOGGER.error("agy stream stalled after %ss without output", limit_s)
            else:
                LOGGER.error("agy stream timed out after %ss", limit_s)
            return {
                "status": "error",
                "speech": _format_timeout_speech(limit_s, stalled=stalled),
                "raw": "StallTimeout" if stalled else "Timeout",
                "agy_conversation_id": agy_conv_id,
                "duration_seconds": round(time.monotonic() - t_start, 2),
            }

        if effort and (not parsed_result or parsed_result.get("status") != "SUCCESS"):
            err_msg = (
                (parsed_result or {}).get("error")
                or stderr_text[-300:]
                or f"Unexpected stream response (exit code {proc_rc})"
            )
            if _is_effort_unsupported_error(str(err_msg)):
                if configured_model:
                    _EFFORT_UNSUPPORTED_MODELS.add(configured_model.lower())
                LOGGER.warning(
                    "Model %s rejected --effort=%s; retrying stream without --effort",
                    configured_model or "default",
                    effort,
                )
                try:
                    parsed_result, proc_rc, elapsed, stderr_text = _exec_stream(None)
                except subprocess.TimeoutExpired as exc:
                    stalled = exc.output == "stall"
                    limit_s = STREAM_STALL_TIMEOUT if stalled else SUBPROCESS_TIMEOUT
                    if stalled:
                        LOGGER.error("agy stream stalled after %ss without output on retry", limit_s)
                    else:
                        LOGGER.error("agy stream timed out after %ss on retry", limit_s)
                    return {
                        "status": "error",
                        "speech": _format_timeout_speech(limit_s, stalled=stalled),
                        "raw": "StallTimeout" if stalled else "Timeout",
                        "agy_conversation_id": agy_conv_id,
                        "duration_seconds": round(time.monotonic() - t_start, 2),
                    }

        quota_switched = False
        if not parsed_result or parsed_result.get("status") != "SUCCESS":
            _qerr = str((parsed_result or {}).get("error") or stderr_text[-300:] or "")
            if _is_quota_error(_qerr) and not quota_fallback_active() and fallback_allowed():
                LOGGER.warning("Quota limit hit in stream (%s); switching to %s", _qerr[:200], QUOTA_FALLBACK_MODEL)
                activate_quota_fallback(_qerr)
                quota_switched = True
                emit({"type": "thought", "text": "Quota limit hit - switching to Claude..."})
                try:
                    parsed_result, proc_rc, elapsed, stderr_text = _exec_stream(None)
                except subprocess.TimeoutExpired:
                    return {"status": "error", "speech": QUOTA_NOTICE + "But the retry timed out.", "raw": "Timeout", "agy_conversation_id": agy_conv_id, "duration_seconds": round(time.monotonic() - t_start, 2)}

        if not parsed_result or parsed_result.get("status") != "SUCCESS":
            err_msg = (
                (parsed_result or {}).get("error")
                or stderr_text[-300:]
                or f"Unexpected stream response (exit code {proc_rc})"
            )
            LOGGER.error(
                "agy stream error (rc=%s, elapsed=%ss): %s",
                proc_rc,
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
        if quota_switched:
            speech_resp = QUOTA_NOTICE + speech_resp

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
            model = get_configured_agy_model()
            eff = resolve_effort("", model)
            self._send_json(
                200,
                {
                    "status": "ok",
                    "agy_exists": os.path.isfile(AGY_BIN) and os.access(AGY_BIN, os.X_OK),
                    "model": model,
                    "effort": eff or "model-managed",
                    "quota_fallback": QUOTA_FALLBACK_MODEL if quota_fallback_active() else None,
                    "timeout_seconds": SUBPROCESS_TIMEOUT,
                    "stall_timeout_seconds": STREAM_STALL_TIMEOUT,
                },
            )
            return
        if self.path in ("/models", "/usage", "/model") or self.path.startswith("/usage?"):
            if not self._check_auth():
                return
            if self.path == "/models":
                self._send_json(200, {"status": "ok", "models": list_agy_models(), **model_status()})
            elif self.path == "/model":
                list_agy_models()
                self._send_json(200, {"status": "ok", **model_status()})
            else:
                usage = get_agy_usage(force="force=1" in self.path)
                self._send_json(200, {"status": "ok" if usage else "error", "usage": usage, **model_status()})
            return
        self._send_json(404, {"status": "error", "error": "not found"})

    def do_POST(self) -> None:
        if self.path == "/model":
            if not self._check_auth():
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads((self.rfile.read(length) if length > 0 else b"{}").decode("utf-8"))
            except Exception as err:
                self._send_json(400, {"status": "error", "error": f"bad json: {err}"})
                return
            model = str(data.get("model") or "auto").strip()
            valid = {m["id"] for m in list_agy_models()}
            if model != "auto" and valid and model not in valid:
                self._send_json(400, {"status": "error", "error": f"unknown model {model}"})
                return
            set_model_pref(model)
            if data.get("clear_fallback") or model != "auto":
                clear_quota_fallback()
            LOGGER.info("Model preference set to %s", model)
            self._send_json(200, {"status": "ok", **model_status()})
            return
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
            if str(result.get("speech") or "").startswith(QUOTA_NOTICE):
                emit({"type": "model_switch", **model_status()})
            result["model"] = model_status()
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
    model = get_configured_agy_model()
    eff = resolve_effort("", model)
    LOGGER.info(
        "AGY Bridge listening dual-stack on [%s]:%s (agy=%s, model=%s, effort=%s, timeout=%ss, stall=%ss)",
        LISTEN_HOST,
        LISTEN_PORT,
        AGY_BIN,
        model or "default",
        eff or "model-managed",
        SUBPROCESS_TIMEOUT,
        STREAM_STALL_TIMEOUT,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
