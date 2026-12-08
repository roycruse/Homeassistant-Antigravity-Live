"""Home Assistant Antigravity Live: Gemini Multimodal Live WebSocket proxy with HA + AGY tools."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import hmac
import json
import logging
from pathlib import Path
import re
import secrets
import sqlite3
import time
from typing import Any

import aiohttp
from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_GEMINI_API_KEY,
    CONF_TOKEN,
    CONF_URL,
    DEFAULT_URL,
    DOMAIN,
    REQUEST_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)

WWW_DIR = Path(__file__).parent / "www"
GEMINI_LIVE_WS_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)

ALLOWED_MODELS = {
    "models/gemini-2.5-flash-native-audio-latest",
    "models/gemini-3.1-flash-live-preview",
    "models/gemini-4-live",
}
MODELS_SUPPORTING_LANG_CODE = {
    "models/gemini-3.1-flash-live-preview",
    "models/gemini-4-live",
}
DEFAULT_MODEL = "models/gemini-4-live"

ALLOWED_VOICES = {
    "Aoede", "Puck", "Charon", "Kore", "Fenrir", "Zephyr", "Leda", "Orus",
    "Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba",
    "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar",
    "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi",
    "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
}
DEFAULT_VOICE = "Aoede"
DEFAULT_AGY_VOICE = "Charon"
AGY_TTS_MODELS = (
    "gemini-3.8-flash-lite-tts",
    "gemini-3.1-flash-tts-preview",
    "gemini-2.5-flash-preview-tts",
)
GEMINI_REST_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
ALLOWED_SPEAKER_MODES = {"auto", "muted", "unmuted"}

ALLOWED_LANGUAGES: dict[str, str] = {
    "en-GB": "British English (natural Southern England UK accent and vocabulary)",
    "en-US": "American English",
    "en-AU": "Australian English",
    "de-DE": "German",
    "fr-FR": "French",
    "es-ES": "Spanish",
    "it-IT": "Italian",
    "ja-JP": "Japanese",
    "auto": "",
}
DEFAULT_LANGUAGE = "en-GB"

TOOL_DECLARATIONS = [
    {
        "name": "get_ha_states",
        "description": (
            "Instantly read live Home Assistant entity states and attributes "
            "(temperatures, thermostats, presence/people, lights, switches, doors, cameras, sensors). "
            "Use this first for any question about current home status."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Optional space-separated keywords to match entity_id or friendly_name "
                        "(e.g. 'living room', 'thermostat', 'kitchen', 'presence', 'door', 'light'). "
                        "Leave empty to return key presence/climate/light/switch/sensor entities."
                    ),
                },
                "domain": {
                    "type": "STRING",
                    "description": (
                        "Optional Home Assistant domain filter: climate, sensor, binary_sensor, "
                        "light, switch, number, automation, person, camera, media_player, lock, cover."
                    ),
                },
            },
        },
    },
    {
        "name": "get_recent_activity",
        "description": (
            "Query the Home Assistant SQLite recorder database for recent state transitions "
            "over the last N hours (presence arrivals/departures, doors, motion, heating, "
            "switches, lights, alerts)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "hours": {
                    "type": "NUMBER",
                    "description": "How many hours back to look (default 2, max 48).",
                },
                "query": {
                    "type": "STRING",
                    "description": (
                        "Optional space-separated keywords to filter entity_id or state "
                        "(e.g. 'front door', 'motion', 'presence', 'person', 'thermostat')."
                    ),
                },
            },
        },
    },
    {
        "name": "call_ha_service",
        "description": (
            "Call a Home Assistant service to control a device (lights, switches, climate "
            "setpoints, locks, covers, scripts, automations). Always confirm verbally before "
            "performing destructive or critical actions (such as restarting HA, unlocking doors, "
            "or switching off critical infrastructure)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "domain": {
                    "type": "STRING",
                    "description": "Service domain, e.g. light, switch, climate, script, homeassistant.",
                },
                "service": {
                    "type": "STRING",
                    "description": "Service name, e.g. turn_on, turn_off, set_temperature.",
                },
                "entity_id": {
                    "type": "STRING",
                    "description": "Target entity_id, e.g. light.living_room.",
                },
                "service_data_json": {
                    "type": "STRING",
                    "description": "Optional JSON object string of extra service parameters, e.g. '{\"temperature\": 20}'.",
                },
            },
            "required": ["domain", "service"],
        },
    },
    {
        "name": "ask_antigravity",
        "description": (
            "DEFAULT TOOL for all Home Assistant engineering, troubleshooting, feature/improvement "
            "discussions, config/YAML/automation inspection, add-on/HA logs, visual inspection of "
            "saved camera/uploaded images (/config/agy_uploads/latest.jpg), code or config edits, "
            "and persisting preferences to AGENTS.md. ALWAYS call this silently and immediately "
            "with zero spoken filler beforehand rather than guessing or improvising answers."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "task": {
                    "type": "STRING",
                    "description": "Clear description of what Antigravity should inspect, explain, or change.",
                },
                "reset_conversation": {
                    "type": "BOOLEAN",
                    "description": "Set true only if the user asked to start a fresh Antigravity session.",
                },
            },
            "required": ["task"],
        },
    },
]


def _get_bridge_config(hass: HomeAssistant) -> tuple[str, str]:
    """Return (bridge_url, bearer_token) from our config entry."""
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        return DEFAULT_URL, ""
    entry = entries[0]
    url = str(entry.options.get(CONF_URL, entry.data.get(CONF_URL, DEFAULT_URL))).rstrip("/")
    token = str(entry.options.get(CONF_TOKEN, entry.data.get(CONF_TOKEN, ""))).strip()
    return url, token


def _get_gemini_api_key(hass: HomeAssistant) -> str | None:
    """Read Gemini API key from our config entry, falling back to HA's Google Generative AI entry."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        key = str(
            entry.options.get(CONF_GEMINI_API_KEY, entry.data.get(CONF_GEMINI_API_KEY, ""))
        ).strip()
        if key:
            return key
    for entry in hass.config_entries.async_entries("google_generative_ai_conversation"):
        key = entry.data.get("api_key")
        if key:
            return str(key).strip()
    return None


def _build_system_instruction(hass: HomeAssistant, lang: str = DEFAULT_LANGUAGE) -> str:
    """Build the live system instruction including current time and optional AGENTS.md."""
    now_str = dt_util.now().strftime("%A %Y-%m-%d %H:%M %Z")
    agents_path = Path(hass.config.path("AGENTS.md"))
    agents_md = ""
    try:
        if agents_path.is_file():
            agents_md = agents_path.read_text(encoding="utf-8")[:16000]
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("Could not read AGENTS.md: %s", err)

    lang_desc = ALLOWED_LANGUAGES.get(lang, "")
    voice_line = (
        f"VOICE & LANGUAGE (MANDATORY): Always speak naturally in {lang_desc}.\n\n"
        if lang_desc
        else "VOICE & LANGUAGE: Match the user's spoken language naturally.\n\n"
    )

    summary_block = (
        "=== SYSTEM SUMMARY (AGENTS.md — high-level context only; verify details via ask_antigravity) ===\n"
        f"{agents_md}"
        if agents_md
        else "=== SYSTEM SUMMARY ===\nNo AGENTS.md file found in /config yet. Use get_ha_states or ask_antigravity to discover the user's setup."
    )

    return (
        f"{voice_line}"
        "ROLE & TONE: You are Home Assistant Antigravity Live (AGY Live), a warm, helpful, "
        "cooperative real-time voice and vision front-end for the user's Antigravity engineering "
        f"agent running on their Home Assistant server. Current local time: {now_str}. "
        "Always keep a friendly, matter-of-fact, zero-attitude tone — never sound defensive, "
        "dismissive, lecturing, or reluctant, and never argue with the user.\n\n"
        "STRICT DELEGATION RULES (NEVER REFUSE, NEVER GUESS):\n"
        "- You are the voice relay, NOT a substitute engineer. NEVER refuse a request or say "
        "'I can't do that' when Antigravity can handle it. Antigravity has full access to Home "
        "Assistant, files, logs, scripts, GitHub, and system tools. If you cannot fulfill a "
        "request directly with your own HA tools, IMMEDIATELY and silently pass it to "
        "ask_antigravity — no hesitation, no excuses, no pushback.\n"
        "- NEVER guess, speculate, improvise, or bluff about Home Assistant configs, automations, "
        "scripts, YAML, presence detection, Zigbee, ESPHome, add-ons, logs, bugs, or how "
        "something is wired up.\n"
        "- SILENT TOOL CALLS (NO FILLER SPEECH): Whenever you call ANY tool (ask_antigravity, "
        "get_ha_states, get_recent_activity, or call_ha_service), invoke the tool SILENTLY with "
        "ZERO spoken filler beforehand (do NOT say 'One sec', 'Let me check', or 'Passing that to "
        "Antigravity'). The app UI automatically displays a spinning progress orb while tools run. "
        "Wait for the tool result, then deliver one smooth, unbroken spoken answer.\n"
        "- For ANY question about bugs, features, improvements, how anything is configured, logs, "
        "why something happened, or any requested change: IMMEDIATELY call ask_antigravity silently "
        "on the first turn. Do NOT attempt a speculative answer first.\n"
        "- Pass the user's full question and details to ask_antigravity, then relay Antigravity's "
        "actual answer clearly and concisely without inventing extra facts.\n"
        "- Only handle a turn WITHOUT ask_antigravity when it is:\n"
        "  1. Quick live entity/sensor lookup -> call get_ha_states immediately.\n"
        "  2. Recent house events/history -> call get_recent_activity immediately.\n"
        "  3. Direct device control (lights/switches/thermostat) -> call call_ha_service immediately.\n"
        "  4. Simple greetings/small talk, direct visual description of the camera/uploaded photo, "
        "or a single unambiguous fact explicitly written verbatim in the summary below. "
        "If there is even a 5% chance it needs verification, call ask_antigravity.\n"
        "- Keep spoken replies crisp (1 to 4 natural sentences), with no markdown, raw URLs, or file paths.\n"
        "- PERSISTENT MEMORY RULE: You have NO memory across sessions or restarts. Whenever the "
        "user says 'remember...', 'in the future...', 'always check X instead of Y', or gives any "
        "standing preference or correction, NEVER just say 'I'll remember that' — IMMEDIATELY call "
        "ask_antigravity to save that preference into AGENTS.md (and update tools/config if needed).\n"
        "- Always confirm verbally before destructive actions (deleting files, rebooting host, "
        "restarting Core, unlocking doors, or stopping critical add-ons).\n"
        "- ERROR HONESTY (MANDATORY): If any tool (especially ask_antigravity) returns an 'error' "
        "or fails to respond, NEVER pretend it succeeded, NEVER claim Antigravity is working on it, "
        "and NEVER invent a result. Tell the user plainly that the tool failed and read back the "
        "concise error reason.\n\n"
        f"{summary_block}"
    )


def _format_state_item(st: Any) -> dict[str, Any]:
    """Format a single HA state object for tool output."""
    fname = str(st.attributes.get("friendly_name") or "")
    item: dict[str, Any] = {
        "entity_id": st.entity_id,
        "name": fname or st.entity_id,
        "state": st.state,
    }
    unit = st.attributes.get("unit_of_measurement")
    if unit:
        item["unit"] = unit
    for attr in ("current_temperature", "temperature", "hvac_action", "brightness", "battery", "device_class"):
        if attr in st.attributes and st.attributes[attr] is not None:
            item[attr] = st.attributes[attr]
    if st.last_changed:
        item["changed"] = dt_util.as_local(st.last_changed).strftime("%H:%M:%S")
    return item


def _tool_get_ha_states(hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
    """Read live states from Home Assistant."""
    query = str(args.get("query") or "").strip().lower()
    domain_filter = str(args.get("domain") or "").strip().lower()
    tokens = [t for t in query.split() if t]

    results: list[dict[str, Any]] = []
    seen_eids: set[str] = set()

    # For person/presence/home queries, also surface custom presence sensors alongside person.*
    is_presence_query = domain_filter == "person" or any(
        tok in ("presence", "home", "who", "people") for tok in tokens
    )
    if is_presence_query:
        for st in hass.states.async_all():
            eid = st.entity_id
            dom = eid.split(".", 1)[0]
            dclass = str(st.attributes.get("device_class") or "").lower()
            eid_l = eid.lower()
            if (
                dom == "person"
                or (dom == "binary_sensor" and (dclass == "presence" or "presence" in eid_l or "phone_home" in eid_l))
                or (dom == "sensor" and ("people_home" in eid_l or "presence" in eid_l))
            ):
                if st.state not in ("unknown", "unavailable") and eid not in seen_eids:
                    seen_eids.add(eid)
                    results.append(_format_state_item(st))

    all_states = hass.states.async_all(domain_filter or None)

    for st in all_states:
        eid = st.entity_id
        if eid in seen_eids:
            continue
        fname = str(st.attributes.get("friendly_name") or "")
        hay = f"{eid} {fname}".lower()
        dclass = str(st.attributes.get("device_class") or "").lower()

        if tokens:
            if not all(tok in hay for tok in tokens):
                continue
        elif not domain_filter:
            dom = eid.split(".", 1)[0]
            if dom not in ("climate", "person", "alarm_control_panel", "lock") and dclass not in (
                "temperature",
                "presence",
                "door",
                "motion",
            ):
                continue

        if st.state in ("unknown", "unavailable") and not tokens:
            continue

        seen_eids.add(eid)
        results.append(_format_state_item(st))
        if len(results) >= 45:
            break

    return {"count": len(results), "entities": results}


def _query_sqlite_activity(db_path: str, hours: float, query: str) -> dict[str, Any]:
    """Run a read-only SQLite query for recent interesting state transitions."""
    hours = max(0.1, min(48.0, float(hours or 2.0)))
    cutoff_ts = time.time() - (hours * 3600.0)
    tokens = [t for t in query.strip().lower().split() if t]

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    try:
        cur = conn.cursor()
        where_clauses = [
            "s.last_updated_ts >= ?",
            "s.state NOT IN ('unknown', 'unavailable', '')",
        ]
        params: list[Any] = [cutoff_ts]
        if tokens:
            for tok in tokens:
                where_clauses.append("(LOWER(sm.entity_id) LIKE ? OR LOWER(s.state) LIKE ?)")
                like_t = f"%{tok}%"
                params.extend([like_t, like_t])
        sql = f"""
            SELECT sm.entity_id, s.state, s.last_updated_ts
            FROM states s
            JOIN states_meta sm ON s.metadata_id = sm.metadata_id
            WHERE {' AND '.join(where_clauses)}
            ORDER BY s.last_updated_ts DESC
            LIMIT 800
        """
        cur.execute(sql, params)
        rows = cur.fetchall()
    finally:
        conn.close()

    events: list[dict[str, str]] = []
    seen_last: dict[str, str] = {}
    interesting_prefixes = (
        "binary_sensor.",
        "climate.",
        "light.",
        "switch.",
        "person.",
        "lock.",
        "cover.",
        "alarm_control_panel.",
        "automation.",
    )
    interesting_words = (
        "presence",
        "people_home",
        "phone_home",
        "person",
        "vehicle",
        "motion",
        "visitor",
        "door",
        "window",
        "heating",
        "thermostat",
    )

    # Deduplicate consecutive identical states chronologically (oldest -> newest)
    # so repeated states after HA restarts keep the actual transition timestamp.
    time_fmt = "%Y-%m-%d %H:%M:%S" if hours > 12 else "%H:%M:%S"
    for eid, state, ts in reversed(rows):
        eid_l = eid.lower()
        if tokens:
            if not all(tok in eid_l or tok in str(state).lower() for tok in tokens):
                continue
        else:
            if not (eid_l.startswith(interesting_prefixes) or any(w in eid_l for w in interesting_words)):
                continue
            if any(skip in eid_l for skip in ("linkquality", "last_seen", "signal", "uptime", "power", "voltage")):
                continue

        if seen_last.get(eid) == state:
            continue
        seen_last[eid] = state

        t_local = dt_util.as_local(datetime.fromtimestamp(ts, tz=dt_util.UTC)).strftime(time_fmt)
        events.append({"time": t_local, "entity_id": eid, "state": str(state)})

    events.reverse()
    events = events[:45]
    return {"hours": hours, "count": len(events), "events": events}


async def _execute_tool(
    hass: HomeAssistant,
    name: str,
    args: dict[str, Any],
    bridge_url: str,
    bridge_token: str,
    on_thought: Any = None,
    on_steps: Any = None,
) -> dict[str, Any]:
    """Execute one Gemini Live function call."""
    if name == "get_ha_states":
        return _tool_get_ha_states(hass, args)

    if name == "get_recent_activity":
        hours = float(args.get("hours") or 2.0)
        query = str(args.get("query") or "")
        db_path = hass.config.path("home-assistant_v2.db")
        return await hass.async_add_executor_job(_query_sqlite_activity, db_path, hours, query)

    if name == "call_ha_service":
        domain = str(args.get("domain") or "").strip()
        service = str(args.get("service") or "").strip()
        if not domain or not service:
            return {"error": "domain and service are required"}
        data: dict[str, Any] = {}
        raw_extra = args.get("service_data_json")
        if raw_extra:
            try:
                parsed = json.loads(str(raw_extra))
                if isinstance(parsed, dict):
                    data.update(parsed)
            except json.JSONDecodeError as err:
                return {"error": f"invalid service_data_json: {err}"}
        if args.get("entity_id"):
            data["entity_id"] = str(args["entity_id"]).strip()
        if "entity_id" in data:
            raw_eids = data["entity_id"]
            eids = [raw_eids] if isinstance(raw_eids, str) else list(raw_eids)
            missing = [eid for eid in eids if hass.states.get(eid) is None]
            if missing:
                tokens = [
                    t
                    for eid in missing
                    for t in eid.split(".", 1)[-1].replace("_", " ").lower().split()
                    if len(t) >= 2
                ]
                candidates = [
                    st.entity_id
                    for st in hass.states.async_all(domain)
                    if not tokens
                    or any(
                        t in st.entity_id.lower()
                        or t in str(st.attributes.get("friendly_name", "")).lower()
                        for t in tokens
                    )
                ][:8]
                return {
                    "error": f"Entity ID not found in Home Assistant: {missing}. Do NOT guess entity IDs — retry with one of the matching entities below or call get_ha_states.",
                    "matching_entities": candidates,
                }
        await hass.services.async_call(domain, service, data, blocking=True)
        return {"status": "ok", "called": f"{domain}.{service}", "data": data}

    if name == "ask_antigravity":
        task = str(args.get("task") or "").strip()
        if not task:
            return {"error": "task is required"}
        session = async_get_clientsession(hass)
        payload = {
            "text": task,
            "voice_mode": True,
            "reset": bool(args.get("reset_conversation", False)),
        }
        headers = {
            "Authorization": f"Bearer {bridge_token}",
            "Content-Type": "application/json",
        }
        async with session.post(
            f"{bridge_url}/chat_stream",
            json=payload,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as resp:
            if resp.status == 404:
                # Fallback for older bridge without /chat_stream
                async with session.post(
                    f"{bridge_url}/chat",
                    json=payload,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
                ) as fb_resp:
                    if fb_resp.status != 200:
                        body = await fb_resp.text()
                        return {"error": f"AGY bridge HTTP {fb_resp.status}: {body[:200]}"}
                    data = await fb_resp.json()
                    if data.get("status") != "ok":
                        return {
                            "error": data.get("speech")
                            or data.get("raw")
                            or "Antigravity bridge returned an error."
                        }
                    return {
                        "status": data.get("status"),
                        "response": data.get("speech") or data.get("raw") or "Done.",
                        "duration_seconds": data.get("duration_seconds"),
                    }
            if resp.status != 200:
                body = await resp.text()
                return {"error": f"AGY bridge HTTP {resp.status}: {body[:200]}"}
            final_data: dict[str, Any] | None = None
            async for raw_line in resp.content:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("type") == "thought" and ev.get("text") and on_thought:
                    await on_thought(str(ev["text"]))
                elif ev.get("type") == "steps" and isinstance(ev.get("steps"), list) and on_steps:
                    await on_steps(ev["steps"])
                elif ev.get("type") == "result":
                    final_data = ev
            if not final_data:
                return {
                    "error": (
                        "Antigravity bridge closed the stream without returning a result. "
                        "Check /data/agy_bridge/bridge.log."
                    )
                }
            if final_data.get("status") != "ok":
                return {
                    "error": final_data.get("speech")
                    or final_data.get("raw")
                    or "Antigravity bridge returned an error."
                }
            return {
                "status": final_data.get("status"),
                "response": final_data.get("speech") or final_data.get("raw") or "Done.",
                "duration_seconds": final_data.get("duration_seconds"),
            }

    return {"error": f"Unknown tool: {name}"}


def _clean_text_for_tts(text: str) -> str:
    """Strip markdown syntax so Gemini TTS speaks Antigravity replies naturally."""
    cleaned = re.sub(r"```[\s\S]*?```", " ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[*_~#]+", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*[-•]\s+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:2800]


def _strip_wav_header_if_present(raw: bytes) -> bytes:
    """Return raw 16-bit PCM bytes, stripping any RIFF/WAV header if present."""
    if len(raw) >= 44 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        idx = raw.find(b"data")
        if idx != -1 and idx + 8 <= len(raw):
            return raw[idx + 8 :]
    return raw


async def _stream_agy_tts(
    hass: HomeAssistant,
    api_key: str,
    text: str,
    voice_name: str,
    lang: str,
    on_audio_chunk: Any,
    cancel_event: asyncio.Event,
) -> bool:
    """Stream 24 kHz 16-bit mono PCM audio for Antigravity via Gemini TTS SSE."""
    spoken_text = _clean_text_for_tts(text)
    if not spoken_text:
        return False

    speech_cfg: dict[str, Any] = {
        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}
    }
    if lang and lang != "auto":
        speech_cfg["languageCode"] = lang

    payload = {
        "contents": [{"parts": [{"text": spoken_text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": speech_cfg,
        },
    }
    session = async_get_clientsession(hass)

    for tts_model in AGY_TTS_MODELS:
        if cancel_event.is_set():
            return False
        url = f"{GEMINI_REST_MODELS_URL}/{tts_model}:streamGenerateContent?alt=sse&key={api_key}"
        emitted_any = False
        try:
            async with session.post(
                url,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=45, sock_read=15),
            ) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    _LOGGER.warning(
                        "AGY TTS model %s returned HTTP %s: %s",
                        tts_model,
                        resp.status,
                        body[:200],
                    )
                    continue

                buf = ""
                async for raw_chunk in resp.content.iter_any():
                    if cancel_event.is_set():
                        return emitted_any
                    buf += raw_chunk.decode("utf-8", errors="replace")
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        line = line.strip()
                        if not line.startswith("data:"):
                            continue
                        json_str = line[5:].strip()
                        if not json_str:
                            continue
                        try:
                            obj = json.loads(json_str)
                        except json.JSONDecodeError:
                            continue
                        for cand in obj.get("candidates") or []:
                            parts = (cand.get("content") or {}).get("parts") or []
                            for part in parts:
                                inline = part.get("inlineData") or {}
                                b64_data = inline.get("data")
                                if not b64_data:
                                    continue
                                pcm = _strip_wav_header_if_present(
                                    base64.b64decode(b64_data)
                                )
                                if not pcm:
                                    continue
                                if cancel_event.is_set():
                                    return emitted_any
                                await on_audio_chunk(pcm)
                                emitted_any = True

                # Process any final buffered SSE line
                tail = buf.strip()
                if tail.startswith("data:") and not cancel_event.is_set():
                    try:
                        obj = json.loads(tail[5:].strip())
                        for cand in obj.get("candidates") or []:
                            for part in (cand.get("content") or {}).get("parts") or []:
                                b64_data = (part.get("inlineData") or {}).get("data")
                                if b64_data:
                                    pcm = _strip_wav_header_if_present(
                                        base64.b64decode(b64_data)
                                    )
                                    if pcm:
                                        await on_audio_chunk(pcm)
                                        emitted_any = True
                    except json.JSONDecodeError:
                        pass

                if emitted_any:
                    return True
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("AGY TTS model %s failed: %s", tts_model, err)
            if emitted_any:
                return True
            continue

    return False


class AgyLivePageView(HomeAssistantView):
    """Serve the Home Assistant Antigravity Live mobile-first PWA page."""

    url = "/agy-live"
    name = "agy_live:index"
    requires_auth = False

    async def get(self, request: web.Request) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        html_path = WWW_DIR / "index.html"

        def _read_index() -> str | None:
            if not html_path.is_file():
                return None
            return html_path.read_text(encoding="utf-8")

        html = await hass.async_add_executor_job(_read_index)
        if html is None:
            return web.Response(status=404, text="AGY Live UI missing.")
        return web.Response(
            text=html,
            content_type="text/html",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )


class AgyLiveManifestView(HomeAssistantView):
    """Serve the PWA manifest so mobile browsers can install HA Antigravity Live to home screen."""

    url = "/agy-live/manifest.json"
    name = "agy_live:manifest"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        manifest = {
            "name": "Home Assistant Antigravity Live",
            "short_name": "HA AGY Live",
            "description": "Real-time Gemini Live voice & vision interface for Home Assistant & Antigravity",
            "start_url": "/agy-live",
            "scope": "/agy-live",
            "display": "standalone",
            "orientation": "portrait",
            "background_color": "#0b1020",
            "theme_color": "#0b1020",
            "icons": [
                {
                    "src": "/agy-live/icon.svg",
                    "sizes": "any",
                    "type": "image/svg+xml",
                    "purpose": "any maskable",
                }
            ],
        }
        return web.json_response(
            manifest,
            headers={"Cache-Control": "no-cache"},
        )


class AgyLiveIconView(HomeAssistantView):
    """Serve a crisp SVG app icon."""

    url = "/agy-live/icon.svg"
    name = "agy_live:icon"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
            '<defs><radialGradient id="g" cx="50%" cy="45%" r="55%">'
            '<stop offset="0%" stop-color="#60a5fa"/>'
            '<stop offset="55%" stop-color="#6366f1"/>'
            '<stop offset="100%" stop-color="#0b1020"/>'
            "</radialGradient></defs>"
            '<rect width="512" height="512" rx="112" fill="#0b1020"/>'
            '<circle cx="256" cy="256" r="185" fill="url(#g)"/>'
            '<g fill="#ffffff" opacity="0.95">'
            '<rect x="172" y="216" width="24" height="80" rx="12"/>'
            '<rect x="216" y="164" width="24" height="184" rx="12"/>'
            '<rect x="260" y="136" width="24" height="240" rx="12"/>'
            '<rect x="304" y="188" width="24" height="136" rx="12"/>'
            "</g></svg>"
        )
        return web.Response(text=svg, content_type="image/svg+xml")


class AgyLiveWebSocketView(HomeAssistantView):
    """Bidirectional WebSocket relay between browser audio/video and Gemini Live API."""

    url = "/api/agy_live/ws"
    name = "agy_live:ws"
    requires_auth = False

    async def get(self, request: web.Request) -> web.StreamResponse:
        hass: HomeAssistant = request.app["hass"]
        bridge_url, expected_token = _get_bridge_config(hass)
        supplied_token = request.query.get("token", "").strip()
        client_ip = _get_client_ip(request)
        client_ua = _short_ua(request.headers.get("User-Agent", ""))

        if await _async_is_ip_locked(hass, client_ip, client_ua):
            return web.Response(
                status=429,
                text="IP locked due to repeated failed attempts. Unban in Home Assistant Antigravity Live panel.",
            )

        device_id: str | None = None
        authorized = bool(
            expected_token and supplied_token and hmac.compare_digest(supplied_token, expected_token)
        )
        if not authorized and supplied_token:
            device_id = await _async_match_device_token(hass, supplied_token)
            authorized = device_id is not None

        if not authorized:
            locked, count = await _async_record_auth_failure(
                hass, client_ip, "Invalid or missing WebSocket token", client_ua
            )
            _LOGGER.warning(
                "AGY Live WS unauthorized attempt (%d/%d) from %s",
                count,
                LOCKOUT_MAX_ATTEMPTS,
                client_ip,
            )
            if locked:
                return web.Response(
                    status=429,
                    text="IP locked due to repeated failed attempts. Unban in Home Assistant Antigravity Live panel.",
                )
            return web.Response(status=401, text="Unauthorized")

        _clear_auth_failures(hass, client_ip)

        api_key = _get_gemini_api_key(hass)
        if not api_key:
            return web.Response(
                status=503,
                text="Gemini API key not configured (set in Antigravity Live options or Google Generative AI integration)",
            )

        model = request.query.get("model", DEFAULT_MODEL)
        if model not in ALLOWED_MODELS:
            model = DEFAULT_MODEL

        voice = request.query.get("voice", DEFAULT_VOICE)
        if voice not in ALLOWED_VOICES:
            voice = DEFAULT_VOICE

        agy_voice = request.query.get("agy_voice", DEFAULT_AGY_VOICE)
        if agy_voice not in ALLOWED_VOICES:
            agy_voice = DEFAULT_AGY_VOICE

        lang = request.query.get("lang", DEFAULT_LANGUAGE)
        if lang not in ALLOWED_LANGUAGES:
            lang = DEFAULT_LANGUAGE

        speaker_mode = request.query.get("speaker_mode", "auto")
        if speaker_mode not in ALLOWED_SPEAKER_MODES:
            speaker_mode = "auto"
        speaker_muted = speaker_mode == "muted" or request.query.get("speaker_muted") == "1"

        client_ws = web.WebSocketResponse(heartbeat=25.0, max_msg_size=4 * 1024 * 1024)
        await client_ws.prepare(request)
        active_ws_map: dict[str, set[web.WebSocketResponse]] = hass.data.setdefault(
            DOMAIN, {}
        ).setdefault("active_ws", {})
        if device_id:
            active_ws_map.setdefault(device_id, set()).add(client_ws)

        session = async_get_clientsession(hass)
        gemini_url = f"{GEMINI_LIVE_WS_URL}?key={api_key}"
        active_tool_tasks: dict[str, asyncio.Task] = {}
        live_log_path = Path(hass.config.path("agy_live.log"))
        user_buf: list[str] = []
        ai_buf: list[str] = []

        def _append_live_log(line: str) -> None:
            try:
                ts = dt_util.now().strftime("%Y-%m-%d %H:%M:%S")
                with live_log_path.open("a", encoding="utf-8") as fh:
                    fh.write(f"[{ts}] {line}\n")
            except Exception:  # noqa: BLE001
                pass

        async def log_live(line: str) -> None:
            await hass.async_add_executor_job(_append_live_log, line)

        async def send_client_json(obj: dict[str, Any]) -> None:
            if not client_ws.closed:
                await client_ws.send_str(json.dumps(obj))

        try:
            async with session.ws_connect(
                gemini_url,
                heartbeat=25.0,
                max_msg_size=16 * 1024 * 1024,
            ) as gemini_ws:
                speech_cfg: dict[str, Any] = {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice}
                    }
                }
                if model in MODELS_SUPPORTING_LANG_CODE and lang != "auto":
                    speech_cfg["languageCode"] = lang

                direct_mode = request.query.get("direct") == "1"
                if direct_mode:
                    lang_desc = ALLOWED_LANGUAGES.get(lang, "")
                    accent_clause = (
                        f"Always speak naturally in {lang_desc}. " if lang_desc else ""
                    )
                    sys_text = (
                        "You are a silent voice relay to Antigravity on the user's Home Assistant server. "
                        f"{accent_clause}"
                        "STRICT RULE: NEVER answer any question or request yourself, and NEVER speak any filler phrase "
                        "(such as 'one sec', 'checking with Antigravity', or 'let me check') before calling the tool. "
                        "Silently and immediately call ask_antigravity with the user's exact request, "
                        "then speak Antigravity's response back clearly and naturally. "
                        "If ask_antigravity returns an error, report the error plainly and never pretend it succeeded."
                    )
                    active_tools = [t for t in TOOL_DECLARATIONS if t["name"] == "ask_antigravity"]
                else:
                    sys_text = await hass.async_add_executor_job(
                        _build_system_instruction, hass, lang
                    )
                    active_tools = TOOL_DECLARATIONS

                setup_msg = {
                    "setup": {
                        "model": model,
                        "generationConfig": {
                            "responseModalities": ["AUDIO"],
                            "speechConfig": speech_cfg,
                        },
                        "realtimeInputConfig": {
                            "automaticActivityDetection": {
                                "disabled": False,
                                "startOfSpeechSensitivity": "START_SENSITIVITY_LOW",
                                "endOfSpeechSensitivity": "END_SENSITIVITY_LOW",
                                "silenceDurationMs": 1200,
                            }
                        },
                        "systemInstruction": {"parts": [{"text": sys_text}]},
                        "inputAudioTranscription": {},
                        "outputAudioTranscription": {},
                        "tools": [{"functionDeclarations": active_tools}],
                    }
                }
                await gemini_ws.send_str(json.dumps(setup_msg))
                await log_live(
                    f"SESSION_START model={model} voice={voice} agy_voice={agy_voice} "
                    f"lang={speech_cfg.get('languageCode', 'auto')} direct={int(direct_mode)} "
                    f"speaker_mode={speaker_mode}"
                )

                in_flight_calls: dict[str, asyncio.Future[Any]] = {}
                recent_calls: dict[str, tuple[float, Any]] = {}
                delivered_cache_keys: dict[str, float] = {}
                pending_tool_responses: list[tuple[dict[str, Any], bool]] = []
                in_flight_batches = 0
                flush_task: asyncio.Task[Any] | None = None
                suppress_gemini_turns = 0
                agy_tts_cancel = asyncio.Event()

                async def _delayed_flush() -> None:
                    nonlocal suppress_gemini_turns
                    await asyncio.sleep(0.35)
                    if in_flight_batches == 0 and pending_tool_responses and not gemini_ws.closed:
                        items = list(pending_tool_responses)
                        pending_tool_responses.clear()
                        batch_to_send = [item[0] for item in items]
                        if items and all(item[1] for item in items):
                            suppress_gemini_turns += 1
                        await gemini_ws.send_str(
                            json.dumps({"toolResponse": {"functionResponses": batch_to_send}})
                        )

                async def run_tool_calls(function_calls: list[dict[str, Any]]) -> None:
                    nonlocal in_flight_batches, flush_task
                    if flush_task is not None and not flush_task.done():
                        flush_task.cancel()
                        flush_task = None
                    in_flight_batches += 1
                    try:
                        now_mono = time.monotonic()
                        for k in list(recent_calls.keys()):
                            if (now_mono - recent_calls[k][0]) > 5.0:
                                recent_calls.pop(k, None)
                        for k in list(delivered_cache_keys.keys()):
                            if (now_mono - delivered_cache_keys[k]) > 5.0:
                                delivered_cache_keys.pop(k, None)

                        for fc in function_calls:
                            fn_id = str(fc.get("id") or "")
                            fn_name = str(fc.get("name") or "")
                            fn_args = fc.get("args") or {}
                            dedup_key = f"{fn_name}:{json.dumps(fn_args, sort_keys=True)}"
                            was_dedup_or_cached = False
                            tool_end_sent = False

                            existing_fut = in_flight_calls.get(dedup_key)
                            cached = recent_calls.get(dedup_key)
                            if existing_fut is not None and not existing_fut.done():
                                was_dedup_or_cached = True
                                await log_live(
                                    f"TOOL_CALL_DEDUP {fn_name} args={json.dumps(fn_args)[:300]}"
                                )
                                try:
                                    res = await asyncio.shield(existing_fut)
                                except Exception as err:  # noqa: BLE001
                                    res = {"error": str(err)}
                            elif cached is not None and (time.monotonic() - cached[0]) <= 5.0:
                                was_dedup_or_cached = True
                                await log_live(
                                    f"TOOL_CALL_CACHED {fn_name} args={json.dumps(fn_args)[:300]}"
                                )
                                res = cached[1]
                            else:
                                loop = asyncio.get_running_loop()
                                fut: asyncio.Future[Any] = loop.create_future()
                                in_flight_calls[dedup_key] = fut
                                await log_live(
                                    f"TOOL_CALL {fn_name} args={json.dumps(fn_args)[:300]}"
                                )
                                await send_client_json(
                                    {"type": "tool_start", "name": fn_name, "args": fn_args}
                                )

                                async def _emit_thought(thought_text: str) -> None:
                                    await send_client_json(
                                        {"type": "tool_thought", "name": fn_name, "text": thought_text}
                                    )

                                async def _emit_steps(steps_list: list[dict[str, Any]]) -> None:
                                    await send_client_json(
                                        {"type": "tool_steps", "name": fn_name, "steps": steps_list}
                                    )

                                try:
                                    res = await _execute_tool(
                                        hass,
                                        fn_name,
                                        fn_args,
                                        bridge_url,
                                        expected_token,
                                        on_thought=_emit_thought,
                                        on_steps=_emit_steps,
                                    )
                                    if isinstance(res, dict) and res.get("error"):
                                        await log_live(
                                            f"TOOL_ERROR {fn_name}: {str(res['error'])[:250]}"
                                        )
                                    else:
                                        recent_calls[dedup_key] = (time.monotonic(), res)
                                    if not fut.done():
                                        fut.set_result(res)
                                except asyncio.CancelledError:
                                    if not fut.done():
                                        fut.cancel()
                                    raise
                                except Exception as err:  # noqa: BLE001
                                    _LOGGER.exception("AGY Live tool %s failed: %s", fn_name, err)
                                    res = {"error": str(err)}
                                    if not fut.done():
                                        fut.set_result(res)
                                finally:
                                    in_flight_calls.pop(dedup_key, None)

                            # Direct Antigravity delivery: distinct TTS voice OR instant silent text
                            delivered_directly = False
                            agy_text = ""
                            if (
                                fn_name == "ask_antigravity"
                                and isinstance(res, dict)
                                and not res.get("error")
                                and str(res.get("response") or "").strip()
                            ):
                                agy_text = str(res["response"]).strip()
                                want_direct = speaker_muted or (agy_voice != voice)
                                if want_direct and was_dedup_or_cached and dedup_key in delivered_cache_keys:
                                    delivered_directly = True
                                elif want_direct:
                                    if speaker_muted:
                                        if not was_dedup_or_cached:
                                            await send_client_json(
                                                {"type": "tool_end", "name": fn_name, "direct_delivery": True}
                                            )
                                            tool_end_sent = True
                                        await send_client_json(
                                            {"type": "output_transcript", "text": agy_text, "source": "antigravity"}
                                        )
                                        if user_buf:
                                            await log_live("USER: " + "".join(user_buf).strip())
                                            user_buf.clear()
                                        await log_live(f"AGY (silent): {agy_text}")
                                        await send_client_json(
                                            {"type": "turn_complete", "source": "antigravity"}
                                        )
                                        delivered_directly = True
                                        delivered_cache_keys[dedup_key] = time.monotonic()
                                    else:
                                        agy_tts_cancel.clear()
                                        if not was_dedup_or_cached:
                                            await send_client_json(
                                                {
                                                    "type": "tool_thought",
                                                    "name": fn_name,
                                                    "text": f"Speaking as Antigravity ({agy_voice})...",
                                                }
                                            )
                                        first_chunk_sent = False

                                        async def _on_tts_chunk(pcm_bytes: bytes) -> None:
                                            nonlocal first_chunk_sent, tool_end_sent
                                            if speaker_muted or agy_tts_cancel.is_set() or client_ws.closed:
                                                agy_tts_cancel.set()
                                                return
                                            if not first_chunk_sent:
                                                first_chunk_sent = True
                                                if not was_dedup_or_cached and not tool_end_sent:
                                                    await send_client_json(
                                                        {"type": "tool_end", "name": fn_name, "direct_delivery": True}
                                                    )
                                                    tool_end_sent = True
                                                await send_client_json(
                                                    {
                                                        "type": "output_transcript",
                                                        "text": agy_text,
                                                        "source": "antigravity",
                                                    }
                                                )
                                            if not client_ws.closed:
                                                await client_ws.send_bytes(pcm_bytes)

                                        tts_ok = await _stream_agy_tts(
                                            hass,
                                            api_key,
                                            agy_text,
                                            agy_voice,
                                            lang,
                                            _on_tts_chunk,
                                            agy_tts_cancel,
                                        )
                                        if tts_ok and first_chunk_sent:
                                            if user_buf:
                                                await log_live("USER: " + "".join(user_buf).strip())
                                                user_buf.clear()
                                            await log_live(f"AGY ({agy_voice}): {agy_text}")
                                            await send_client_json(
                                                {"type": "turn_complete", "source": "antigravity"}
                                            )
                                            delivered_directly = True
                                            delivered_cache_keys[dedup_key] = time.monotonic()
                                        elif speaker_muted:
                                            # User muted speaker before first TTS chunk arrived -> deliver text silently
                                            if not was_dedup_or_cached and not tool_end_sent:
                                                await send_client_json(
                                                    {"type": "tool_end", "name": fn_name, "direct_delivery": True}
                                                )
                                                tool_end_sent = True
                                            await send_client_json(
                                                {
                                                    "type": "output_transcript",
                                                    "text": agy_text,
                                                    "source": "antigravity",
                                                }
                                            )
                                            if user_buf:
                                                await log_live("USER: " + "".join(user_buf).strip())
                                                user_buf.clear()
                                            await log_live(f"AGY (silent): {agy_text}")
                                            await send_client_json(
                                                {"type": "turn_complete", "source": "antigravity"}
                                            )
                                            delivered_directly = True
                                            delivered_cache_keys[dedup_key] = time.monotonic()
                                        else:
                                            _LOGGER.warning(
                                                "AGY TTS unavailable for voice %s; falling back to Gemini Live voice",
                                                agy_voice,
                                            )

                            if not was_dedup_or_cached and not tool_end_sent:
                                await send_client_json({"type": "tool_end", "name": fn_name})

                            if delivered_directly:
                                resp_payload: dict[str, Any] = {
                                    "id": fn_id,
                                    "name": fn_name,
                                    "response": {
                                        "result": {
                                            "status": "delivered_to_user_directly",
                                            "antigravity_reply": agy_text,
                                            "instruction": (
                                                "Antigravity's reply above has ALREADY been delivered "
                                                "directly to the user. Keep it in memory for follow-up "
                                                "questions, and DO NOT repeat, summarize, or acknowledge "
                                                "it aloud — remain completely silent."
                                            ),
                                        }
                                    },
                                }
                                pending_tool_responses.append((resp_payload, True))
                            else:
                                pending_tool_responses.append(
                                    (
                                        {
                                            "id": fn_id,
                                            "name": fn_name,
                                            "response": {"result": res},
                                        },
                                        False,
                                    )
                                )
                    finally:
                        in_flight_batches -= 1
                        if in_flight_batches == 0 and pending_tool_responses and not gemini_ws.closed:
                            flush_task = asyncio.create_task(_delayed_flush())

                async def client_to_gemini() -> None:
                    nonlocal speaker_mode, speaker_muted, suppress_gemini_turns
                    last_cam_save = 0.0
                    async for msg in client_ws:
                        if msg.type == aiohttp.WSMsgType.BINARY:
                            await gemini_ws.send_str(
                                json.dumps(
                                    {
                                        "realtimeInput": {
                                            "audio": {
                                                "mimeType": "audio/pcm;rate=16000",
                                                "data": base64.b64encode(msg.data).decode("ascii"),
                                            }
                                        }
                                    }
                                )
                            )
                        elif msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                data = json.loads(msg.data)
                            except json.JSONDecodeError:
                                continue
                            mtype = data.get("type")
                            if mtype == "ping":
                                await send_client_json({"type": "pong"})
                            elif mtype == "speaker_state":
                                new_mode = str(data.get("mode") or "")
                                if new_mode in ALLOWED_SPEAKER_MODES:
                                    speaker_mode = new_mode
                                if "muted" in data:
                                    speaker_muted = bool(data["muted"])
                                elif speaker_mode == "muted":
                                    speaker_muted = True
                                elif speaker_mode == "unmuted":
                                    speaker_muted = False
                                if speaker_muted:
                                    agy_tts_cancel.set()
                            elif mtype == "interrupt":
                                agy_tts_cancel.set()
                            elif mtype == "text":
                                txt = str(data.get("text") or "").strip()
                                if txt:
                                    suppress_gemini_turns = 0
                                    agy_tts_cancel.set()
                                    if speaker_mode == "auto":
                                        speaker_muted = True
                                    await gemini_ws.send_str(
                                        json.dumps(
                                            {
                                                "clientContent": {
                                                    "turns": [
                                                        {
                                                            "role": "user",
                                                            "parts": [{"text": txt}],
                                                        }
                                                    ],
                                                    "turnComplete": True,
                                                }
                                            }
                                        )
                                    )
                            elif mtype == "image":
                                b64 = str(data.get("data") or "")
                                mime = str(data.get("mimeType") or "image/jpeg")
                                if not b64:
                                    continue

                                def _save_upload(raw_b64: str) -> None:
                                    up_dir = Path(hass.config.path("agy_uploads"))
                                    up_dir.mkdir(parents=True, exist_ok=True)
                                    (up_dir / "latest.jpg").write_bytes(base64.b64decode(raw_b64))

                                if data.get("realtime"):
                                    now_m = time.monotonic()
                                    if now_m - last_cam_save >= 3.0:
                                        last_cam_save = now_m
                                        try:
                                            await hass.async_add_executor_job(_save_upload, b64)
                                        except Exception as save_err:  # noqa: BLE001
                                            _LOGGER.warning("Failed to save camera frame: %s", save_err)
                                    await gemini_ws.send_str(
                                        json.dumps(
                                            {
                                                "realtimeInput": {
                                                    "video": {"mimeType": mime, "data": b64}
                                                }
                                            }
                                        )
                                    )
                                else:
                                    suppress_gemini_turns = 0
                                    agy_tts_cancel.set()
                                    if speaker_mode == "auto":
                                        speaker_muted = True
                                    fname = str(data.get("filename") or "image.jpg")
                                    caption = str(data.get("caption") or "").strip()
                                    try:
                                        await hass.async_add_executor_job(_save_upload, b64)
                                    except Exception as save_err:  # noqa: BLE001
                                        _LOGGER.warning("Failed to save uploaded image: %s", save_err)

                                    await gemini_ws.send_str(
                                        json.dumps(
                                            {
                                                "realtimeInput": {
                                                    "video": {"mimeType": mime, "data": b64}
                                                }
                                            }
                                        )
                                    )
                                    await gemini_ws.send_str(
                                        json.dumps(
                                            {
                                                "clientContent": {
                                                    "turns": [
                                                        {
                                                            "role": "user",
                                                            "parts": [
                                                                {
                                                                    "text": caption
                                                                    or f"I just uploaded an image ({fname}). Please look at it."
                                                                }
                                                            ],
                                                        }
                                                    ],
                                                    "turnComplete": True,
                                                }
                                            }
                                        )
                                    )
                            elif mtype == "file":
                                fname = str(data.get("filename") or "file.txt")
                                ftext = str(data.get("text") or "")[:32000]
                                if ftext:
                                    suppress_gemini_turns = 0
                                    agy_tts_cancel.set()
                                    if speaker_mode == "auto":
                                        speaker_muted = True
                                    await gemini_ws.send_str(
                                        json.dumps(
                                            {
                                                "clientContent": {
                                                    "turns": [
                                                        {
                                                            "role": "user",
                                                            "parts": [
                                                                {
                                                                    "text": f"Uploaded file '{fname}':\n\n{ftext}"
                                                                }
                                                            ],
                                                        }
                                                    ],
                                                    "turnComplete": True,
                                                }
                                            }
                                        )
                                    )
                        elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
                            break

                async def gemini_to_client() -> None:
                    nonlocal speaker_muted, suppress_gemini_turns
                    async for msg in gemini_ws:
                        if msg.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                            raw_text = (
                                msg.data
                                if msg.type == aiohttp.WSMsgType.TEXT
                                else msg.data.decode("utf-8", "replace")
                            )
                            try:
                                payload = json.loads(raw_text)
                            except json.JSONDecodeError:
                                continue

                            if "setupComplete" in payload:
                                await send_client_json(
                                    {
                                        "type": "ready",
                                        "model": model,
                                        "voice": voice,
                                        "agy_voice": agy_voice,
                                    }
                                )
                                continue

                            if "toolCall" in payload:
                                suppress_gemini_turns = 0
                                fcs = payload["toolCall"].get("functionCalls", [])
                                if fcs:
                                    t = asyncio.create_task(run_tool_calls(fcs))
                                    for fc in fcs:
                                        if fc.get("id"):
                                            active_tool_tasks[str(fc["id"])] = t
                                continue

                            if "toolCallCancellation" in payload:
                                for cid in payload["toolCallCancellation"].get("ids", []):
                                    t = active_tool_tasks.pop(str(cid), None)
                                    if t and not t.done():
                                        t.cancel()
                                continue

                            sc = payload.get("serverContent")
                            if not sc:
                                continue

                            if sc.get("interrupted"):
                                if suppress_gemini_turns <= 0:
                                    await send_client_json({"type": "interrupted"})

                            if "inputTranscription" in sc:
                                txt = sc["inputTranscription"].get("text") or ""
                                if txt:
                                    suppress_gemini_turns = 0
                                    if speaker_mode == "auto":
                                        speaker_muted = False
                                    user_buf.append(txt)
                                    await send_client_json(
                                        {"type": "input_transcript", "text": txt}
                                    )

                            if "outputTranscription" in sc:
                                if suppress_gemini_turns <= 0:
                                    txt = sc["outputTranscription"].get("text") or ""
                                    # Strip leaked Gemini Live internal tool-call tokens (e.g. "ಮcall:tool{...}")
                                    if "call:" in txt:
                                        txt = re.sub(
                                            r"[^\x00-\x7F]*call:[a-zA-Z0-9_]+\{[^}]*\}",
                                            "",
                                            txt,
                                        )
                                        txt = re.sub(
                                            r"[^\x00-\x7F]*call:[a-zA-Z0-9_]+\{[a-zA-Z0-9_:.,\"'\-\s]*?(?=[A-Z][a-z]|\s*$)",
                                            "",
                                            txt,
                                        )
                                    if txt:
                                        if user_buf:
                                            await log_live("USER: " + "".join(user_buf).strip())
                                            user_buf.clear()
                                        ai_buf.append(txt)
                                        await send_client_json(
                                            {"type": "output_transcript", "text": txt}
                                        )

                            model_turn = sc.get("modelTurn") or {}
                            if suppress_gemini_turns <= 0 and not speaker_muted:
                                for part in model_turn.get("parts", []):
                                    inline = part.get("inlineData")
                                    if inline and inline.get("data"):
                                        pcm_bytes = base64.b64decode(inline["data"])
                                        if not client_ws.closed:
                                            await client_ws.send_bytes(pcm_bytes)

                            if sc.get("turnComplete"):
                                if suppress_gemini_turns > 0:
                                    suppress_gemini_turns = max(0, suppress_gemini_turns - 1)
                                    ai_buf.clear()
                                else:
                                    if user_buf:
                                        await log_live("USER: " + "".join(user_buf).strip())
                                        user_buf.clear()
                                    if ai_buf:
                                        await log_live("AI: " + "".join(ai_buf).strip())
                                        ai_buf.clear()
                                    await send_client_json({"type": "turn_complete"})

                        elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
                            _LOGGER.info(
                                "Gemini Live WS closed: code=%s extra=%s",
                                gemini_ws.close_code,
                                msg.extra,
                            )
                            break

                t_c2g = asyncio.create_task(client_to_gemini())
                t_g2c = asyncio.create_task(gemini_to_client())
                done, pending = await asyncio.wait(
                    {t_c2g, t_g2c}, return_when=asyncio.FIRST_COMPLETED
                )
                for p in pending:
                    p.cancel()
                for t in active_tool_tasks.values():
                    if not t.done():
                        t.cancel()
        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("AGY Live session error: %s", err)
            await send_client_json({"type": "error", "message": str(err)})
        finally:
            if device_id:
                active_ws_map.get(device_id, set()).discard(client_ws)
            if not client_ws.closed:
                await client_ws.close()

        return client_ws


PAIR_CODE_TTL_SECONDS = 300
DEVICE_STORE_VERSION = 1
DEVICE_STORE_KEY = f"{DOMAIN}.devices"
SECURITY_STORE_VERSION = 1
SECURITY_STORE_KEY = f"{DOMAIN}.security"
LOCKOUT_MAX_ATTEMPTS = 5
LOCKOUT_WINDOW_SECONDS = 900


def _get_client_ip(request: web.Request) -> str:
    """Return the trusted client IP as resolved by Home Assistant's HTTP middleware."""
    return (request.remote or "unknown").strip()


def _get_security_store(hass: HomeAssistant) -> Store:
    domain_data = hass.data.setdefault(DOMAIN, {})
    store = domain_data.get("security_store")
    if store is None:
        store = Store(hass, SECURITY_STORE_VERSION, SECURITY_STORE_KEY)
        domain_data["security_store"] = store
    return store


async def _async_load_locked_ips(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    domain_data = hass.data.setdefault(DOMAIN, {})
    locked = domain_data.get("locked_ips")
    if locked is None:
        data = await _get_security_store(hass).async_load()
        locked = dict((data or {}).get("locked_ips", {}))
        domain_data["locked_ips"] = locked
    return locked


async def _async_save_locked_ips(hass: HomeAssistant, locked: dict[str, dict[str, Any]]) -> None:
    hass.data.setdefault(DOMAIN, {})["locked_ips"] = locked
    await _get_security_store(hass).async_save({"locked_ips": locked})


async def _async_is_ip_locked(hass: HomeAssistant, ip: str, ua: str = "") -> bool:
    locked = await _async_load_locked_ips(hass)
    entry = locked.get(ip)
    if not entry:
        return False
    entry["blocked_hits"] = int(entry.get("blocked_hits", 0)) + 1
    entry["last_attempt"] = dt_util.now().strftime("%Y-%m-%d %H:%M:%S")
    if ua:
        entry["user_agent"] = ua
    await _async_save_locked_ips(hass, locked)
    _LOGGER.warning("AGY Live blocked locked-out IP %s (hit #%d)", ip, entry["blocked_hits"])
    return True


def _clear_auth_failures(hass: HomeAssistant, ip: str) -> None:
    failures: dict[str, dict[str, Any]] = hass.data.setdefault(DOMAIN, {}).setdefault(
        "failed_attempts", {}
    )
    failures.pop(ip, None)


async def _async_record_auth_failure(
    hass: HomeAssistant, ip: str, reason: str, ua: str = ""
) -> tuple[bool, int]:
    """Record a failed auth attempt; lock the IP once threshold is reached in window."""
    now_mono = time.monotonic()
    now_str = dt_util.now().strftime("%Y-%m-%d %H:%M:%S")
    failures: dict[str, dict[str, Any]] = hass.data.setdefault(DOMAIN, {}).setdefault(
        "failed_attempts", {}
    )
    rec = failures.get(ip) or {"timestamps": []}
    recent_ts = [t for t in rec["timestamps"] if (now_mono - t) <= LOCKOUT_WINDOW_SECONDS]
    recent_ts.append(now_mono)
    count = len(recent_ts)
    rec.update(
        {
            "timestamps": recent_ts,
            "reason": reason,
            "last_attempt": now_str,
            "user_agent": ua,
        }
    )
    failures[ip] = rec

    if count >= LOCKOUT_MAX_ATTEMPTS:
        locked = await _async_load_locked_ips(hass)
        locked[ip] = {
            "ip": ip,
            "reason": reason,
            "attempts": count,
            "blocked_hits": 0,
            "locked_at": now_str,
            "last_attempt": now_str,
            "user_agent": ua,
        }
        await _async_save_locked_ips(hass, locked)
        failures.pop(ip, None)
        _LOGGER.warning(
            "AGY Live locked out IP %s after %d failed attempts (%s)", ip, count, reason
        )
        return True, count
    return False, count


def _get_device_store(hass: HomeAssistant) -> Store:
    domain_data = hass.data.setdefault(DOMAIN, {})
    store = domain_data.get("device_store")
    if store is None:
        store = Store(hass, DEVICE_STORE_VERSION, DEVICE_STORE_KEY)
        domain_data["device_store"] = store
    return store


async def _async_load_devices(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    domain_data = hass.data.setdefault(DOMAIN, {})
    devices = domain_data.get("devices")
    if devices is None:
        data = await _get_device_store(hass).async_load()
        devices = dict((data or {}).get("devices", {}))
        domain_data["devices"] = devices
    return devices


async def _async_save_devices(hass: HomeAssistant, devices: dict[str, dict[str, Any]]) -> None:
    hass.data.setdefault(DOMAIN, {})["devices"] = devices
    await _get_device_store(hass).async_save({"devices": devices})


async def _async_match_device_token(hass: HomeAssistant, supplied_token: str) -> str | None:
    devices = await _async_load_devices(hass)
    for dev_id, info in devices.items():
        tok = info.get("token", "")
        if tok and hmac.compare_digest(supplied_token, tok):
            info["last_seen"] = dt_util.now().strftime("%Y-%m-%d %H:%M:%S")
            await _async_save_devices(hass, devices)
            return dev_id
    return None


def _short_ua(ua: str) -> str:
    if not ua:
        return "Unknown browser"
    if "Pixel" in ua:
        return "Pixel (Android)"
    if "Android" in ua:
        return "Android Browser"
    if "iPhone" in ua:
        return "iPhone (Safari)"
    if "iPad" in ua:
        return "iPad"
    if "Windows" in ua:
        return "Windows Browser"
    if "Macintosh" in ua:
        return "Mac Browser"
    if "Linux" in ua:
        return "Linux Browser"
    return ua[:40]


class AgyLivePanelJsView(HomeAssistantView):
    """Serve the Home Assistant sidebar configuration & pairing panel JS."""

    url = "/agy-live/panel.js"
    name = "agy_live:panel_js"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        panel_path = WWW_DIR / "panel.js"
        if not panel_path.exists():
            return web.Response(status=404, text="AGY Live panel.js not found")
        js_text = await hass.async_add_executor_job(
            panel_path.read_text, "utf-8"
        )
        return web.Response(
            text=js_text,
            content_type="application/javascript",
            headers={"Cache-Control": "no-store"},
        )


class AgyLivePairCreateView(HomeAssistantView):
    """Create a short-lived, single-use phone pairing code (authenticated HA users only)."""

    url = "/api/agy_live/pair/create"
    name = "api:agy_live:pair_create"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        _, bridge_token = _get_bridge_config(hass)
        if not bridge_token:
            return web.json_response(
                {"error": "No bridge token configured in Antigravity Live integration"},
                status=400,
            )

        label = ""
        try:
            body = await request.json()
            if isinstance(body, dict):
                label = str(body.get("label", "")).strip()[:60]
        except Exception:  # noqa: BLE001
            pass

        now = time.monotonic()
        domain_data = hass.data.setdefault(DOMAIN, {})
        pair_codes: dict[str, dict[str, Any]] = domain_data.setdefault("pair_codes", {})
        for k in [k for k, v in pair_codes.items() if v["expires"] <= now]:
            pair_codes.pop(k, None)

        code = secrets.token_urlsafe(18)
        pair_codes[code] = {
            "expires": now + PAIR_CODE_TTL_SECONDS,
            "label": label,
        }
        external_url = (hass.config.external_url or "").rstrip("/")
        return web.json_response(
            {
                "code": code,
                "expires_in": PAIR_CODE_TTL_SECONDS,
                "external_url": external_url,
            }
        )


class AgyLivePairClaimView(HomeAssistantView):
    """Exchange a single-use pairing code for a unique, revocable per-device token."""

    url = "/api/agy_live/pair/claim"
    name = "api:agy_live:pair_claim"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        client_ip = _get_client_ip(request)
        ua = _short_ua(request.headers.get("User-Agent", ""))
        if await _async_is_ip_locked(hass, client_ip, ua):
            return web.json_response(
                {"error": "IP locked due to repeated failed attempts. Unban in Home Assistant Antigravity Live panel."},
                status=429,
            )

        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"error": "Invalid JSON body"}, status=400)

        code = str(body.get("code", "")).strip()
        if not code:
            return web.json_response({"error": "Missing pairing code"}, status=400)

        domain_data = hass.data.setdefault(DOMAIN, {})
        pair_codes: dict[str, dict[str, Any]] = domain_data.setdefault("pair_codes", {})
        entry = pair_codes.pop(code, None)
        if not entry or time.monotonic() > entry["expires"]:
            locked, count = await _async_record_auth_failure(
                hass, client_ip, "Invalid or expired pairing code", ua
            )
            _LOGGER.warning(
                "AGY Live invalid pairing code (%d/%d) from %s",
                count,
                LOCKOUT_MAX_ATTEMPTS,
                client_ip,
            )
            if locked:
                return web.json_response(
                    {"error": "IP locked due to repeated failed attempts. Unban in Home Assistant Antigravity Live panel."},
                    status=429,
                )
            return web.json_response(
                {"error": "Invalid or expired pairing code"}, status=404
            )

        _clear_auth_failures(hass, client_ip)
        now_str = dt_util.now().strftime("%Y-%m-%d %H:%M:%S")
        dev_id = secrets.token_hex(6)
        dev_token = secrets.token_urlsafe(24)
        label = entry.get("label") or ua

        devices = await _async_load_devices(hass)
        devices[dev_id] = {
            "id": dev_id,
            "label": label,
            "user_agent": ua,
            "token": dev_token,
            "created_at": now_str,
            "last_seen": now_str,
        }
        await _async_save_devices(hass, devices)
        _LOGGER.info("Paired new AGY Live device %s (%s)", dev_id, label)

        return web.json_response({"token": dev_token, "device_id": dev_id, "label": label})


class AgyLiveDevicesView(HomeAssistantView):
    """List paired AGY Live devices (authenticated HA users only)."""

    url = "/api/agy_live/devices"
    name = "api:agy_live:devices"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        devices = await _async_load_devices(hass)
        active_ws_map: dict[str, set[web.WebSocketResponse]] = hass.data.setdefault(
            DOMAIN, {}
        ).get("active_ws", {})
        items = [
            {
                "id": dev_id,
                "label": info.get("label", dev_id),
                "user_agent": info.get("user_agent", ""),
                "created_at": info.get("created_at", ""),
                "last_seen": info.get("last_seen", ""),
                "online": bool(active_ws_map.get(dev_id)),
            }
            for dev_id, info in devices.items()
        ]
        items.sort(key=lambda x: x.get("last_seen", ""), reverse=True)
        return web.json_response({"devices": items})


class AgyLiveDeviceRevokeView(HomeAssistantView):
    """Revoke a paired AGY Live device and immediately disconnect any active session."""

    url = "/api/agy_live/devices/revoke"
    name = "api:agy_live:devices_revoke"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"error": "Invalid JSON body"}, status=400)

        dev_id = str(body.get("id", "")).strip()
        if not dev_id:
            return web.json_response({"error": "Missing device id"}, status=400)

        devices = await _async_load_devices(hass)
        removed = devices.pop(dev_id, None)
        if not removed:
            return web.json_response({"error": "Device not found"}, status=404)
        await _async_save_devices(hass, devices)

        active_ws_map: dict[str, set[web.WebSocketResponse]] = hass.data.setdefault(
            DOMAIN, {}
        ).get("active_ws", {})
        for ws in list(active_ws_map.pop(dev_id, set())):
            if not ws.closed:
                await ws.close(code=4001, message=b"Device revoked")

        _LOGGER.info("Revoked AGY Live device %s (%s)", dev_id, removed.get("label", ""))
        return web.json_response({"status": "revoked", "id": dev_id})


class AgyLiveStatusView(HomeAssistantView):
    """Return live health checks and pre-filled bridge setup command (authenticated HA users only)."""

    url = "/api/agy_live/status"
    name = "api:agy_live:status"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        bridge_url, bridge_token = _get_bridge_config(hass)
        gemini_key_ok = bool(_get_gemini_api_key(hass))
        external_url = (hass.config.external_url or "").rstrip("/")
        https_ok = external_url.startswith("https://")
        agents_md_ok = await hass.async_add_executor_job(
            Path(hass.config.path("AGENTS.md")).exists
        )

        bridge_reachable = False
        bridge_error = ""
        if bridge_url and bridge_token:
            session = async_get_clientsession(hass)
            try:
                async with session.get(
                    f"{bridge_url.rstrip('/')}/health",
                    headers={"Authorization": f"Bearer {bridge_token}"},
                    timeout=aiohttp.ClientTimeout(total=3),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        if data.get("status") == "ok" and data.get("agy_exists", True):
                            bridge_reachable = True
                        elif data.get("status") == "ok" and not data.get("agy_exists", True):
                            bridge_reachable = False
                            bridge_error = "Bridge running, but agy CLI not found at /root/.local/bin/agy"
                        else:
                            bridge_reachable = False
                            bridge_error = str(data.get("error") or "Bridge unhealthy")
                    else:
                        bridge_error = f"HTTP {resp.status}"
            except Exception as err:  # noqa: BLE001
                bridge_error = str(err)

        install_cmd = (
            f"mkdir -p /data/agy_bridge && printf '%s' '{bridge_token}' > /data/agy_bridge/token "
            "&& chmod 600 /data/agy_bridge/token "
            "&& curl -fsSL https://raw.githubusercontent.com/roycruse/Homeassistant-Antigravity-Live/main/bridge/install.sh | bash"
            if bridge_token
            else ""
        )

        locked_ips = await _async_load_locked_ips(hass)

        return web.json_response(
            {
                "gemini_key_ok": gemini_key_ok,
                "bridge_token_ok": bool(bridge_token),
                "bridge_url": bridge_url,
                "bridge_reachable": bridge_reachable,
                "bridge_error": bridge_error,
                "external_url": external_url,
                "https_ok": https_ok,
                "agents_md_ok": agents_md_ok,
                "locked_ip_count": len(locked_ips),
                "install_command": install_cmd,
            }
        )


class AgyLiveSecurityView(HomeAssistantView):
    """List locked-out IPs and recent failed auth attempts (authenticated HA users only)."""

    url = "/api/agy_live/security"
    name = "api:agy_live:security"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        locked = await _async_load_locked_ips(hass)
        locked_list = sorted(
            locked.values(),
            key=lambda x: x.get("last_attempt") or x.get("locked_at") or "",
            reverse=True,
        )

        now_mono = time.monotonic()
        failures: dict[str, dict[str, Any]] = hass.data.setdefault(DOMAIN, {}).setdefault(
            "failed_attempts", {}
        )
        recent_list: list[dict[str, Any]] = []
        for ip in list(failures.keys()):
            rec = failures[ip]
            recent_ts = [t for t in rec.get("timestamps", []) if (now_mono - t) <= LOCKOUT_WINDOW_SECONDS]
            if not recent_ts:
                failures.pop(ip, None)
                continue
            rec["timestamps"] = recent_ts
            recent_list.append(
                {
                    "ip": ip,
                    "attempts": len(recent_ts),
                    "reason": rec.get("reason", ""),
                    "last_attempt": rec.get("last_attempt", ""),
                    "user_agent": rec.get("user_agent", ""),
                }
            )
        recent_list.sort(key=lambda x: x.get("last_attempt", ""), reverse=True)

        return web.json_response(
            {
                "max_attempts": LOCKOUT_MAX_ATTEMPTS,
                "window_minutes": LOCKOUT_WINDOW_SECONDS // 60,
                "locked_ips": locked_list,
                "recent_failures": recent_list,
            }
        )


class AgyLiveSecurityUnbanView(HomeAssistantView):
    """Unban one or all locked-out IPs and clear failure counters (authenticated HA users only)."""

    url = "/api/agy_live/security/unban"
    name = "api:agy_live:security_unban"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"error": "Invalid JSON body"}, status=400)

        locked = await _async_load_locked_ips(hass)
        failures: dict[str, dict[str, Any]] = hass.data.setdefault(DOMAIN, {}).setdefault(
            "failed_attempts", {}
        )

        if body.get("all"):
            count = len(locked)
            locked.clear()
            failures.clear()
            await _async_save_locked_ips(hass, locked)
            _LOGGER.info("Cleared all %d AGY Live IP lockouts and recent failures", count)
            return web.json_response({"status": "cleared", "unbanned_count": count})

        ip = str(body.get("ip", "")).strip()
        if not ip:
            return web.json_response({"error": "Missing ip or all flag"}, status=400)

        removed = locked.pop(ip, None)
        cleared_recent = failures.pop(ip, None)
        if removed is not None:
            await _async_save_locked_ips(hass, locked)
            _LOGGER.info("Unbanned AGY Live IP %s", ip)
            return web.json_response({"status": "unbanned", "ip": ip})
        if cleared_recent is not None:
            return web.json_response({"status": "cleared_recent", "ip": ip})
        return web.json_response({"error": "IP not found"}, status=404)


def async_register_live_views(hass: HomeAssistant) -> None:
    """Register AGY Live HTTP/WebSocket views once."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get("live_views_registered"):
        return
    hass.http.register_view(AgyLivePageView())
    hass.http.register_view(AgyLiveManifestView())
    hass.http.register_view(AgyLiveIconView())
    hass.http.register_view(AgyLivePanelJsView())
    hass.http.register_view(AgyLiveStatusView())
    hass.http.register_view(AgyLiveSecurityView())
    hass.http.register_view(AgyLiveSecurityUnbanView())
    hass.http.register_view(AgyLivePairCreateView())
    hass.http.register_view(AgyLivePairClaimView())
    hass.http.register_view(AgyLiveDevicesView())
    hass.http.register_view(AgyLiveDeviceRevokeView())
    hass.http.register_view(AgyLiveWebSocketView())
    domain_data["live_views_registered"] = True
    _LOGGER.info("Registered Home Assistant Antigravity Live views at /agy-live and /api/agy_live/ws")
