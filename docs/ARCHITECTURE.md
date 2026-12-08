# Architecture Deep Dive

This document explains how **Home Assistant Antigravity Live** works under the hood.

---

## 1. Two-Tier AI Design (Fast Voice + Deep Engineer)

A pure coding/engineering CLI agent (`agy`) is powerful for reading logs, editing YAML, and running diagnostics, but it takes 5–30 seconds per turn and doesn't natively stream low-latency bidirectional audio. Conversely, a pure real-time voice model (**Gemini Multimodal Live**) has sub-second latency and native audio/vision, but has no shell access to your Home Assistant server.

Home Assistant Antigravity Live combines both:

1. **Real-Time Front-End (Gemini Multimodal Live):**
   - Streams raw 16 kHz PCM16 microphone audio from the browser directly to Gemini Live and streams 24 kHz PCM16 speech back with minimal latency.
   - Executes lightweight Home Assistant reads/writes (`get_ha_states`, `get_recent_activity`, `call_ha_service`) locally inside HA Core in milliseconds.
   - Delegates any technical, diagnostic, configuration, file-editing, or persistent-memory request to `ask_antigravity`.
2. **Deep Engineering Back-End (`bridge/server.py` + `agy` CLI):**
   - Runs inside Home Assistant's **Terminal & SSH** add-on container on port `8765` (internal Docker network only).
   - Exposes `POST /chat_stream` (NDJSON live thought/tool-step streaming wrapping `agy -p ... --output-format stream-json --dangerously-skip-permissions`) alongside `POST /chat` (single-response JSON fallback used by HA Assist) and `GET /health` (reporting both bridge readiness and `agy_exists`).
   - Serializes requests with a mutex lock, maintains rolling 30-minute conversation continuity (`--conversation <id>`), drains subprocess `stderr` safely to prevent pipe deadlocks, cleans markdown for TTS speech, and escalates effort (`low` → `high`) automatically on deep-dive requests.
3. **⚡ Direct Mode (`?direct=1`):**
   - Reconnects the WebSocket with only the `ask_antigravity` tool enabled and a strict silent-relay system instruction.
   - Suppresses spoken fillers so Gemini Live acts purely as a speech-to-text / text-to-speech voice interface for `agy`.

---

## 2. Browser Audio Pipeline & Echo Protection

Running live duplex voice in a mobile web browser on speakerphone is notoriously prone to feedback loops (the AI hears its own voice and interrupts itself). The PWA (`www/index.html`) prevents this at four layers:

1. **Hardware AEC Constraints:** Requests `echoCancellation`, `noiseSuppression`, `autoGainControl`, and Chromium `goog*` constraints via `getUserMedia`.
2. **Playback Headroom (`0.85` master gain):** Prevents mobile speaker clipping, which otherwise breaks hardware acoustic echo cancellation.
3. **AudioWorklet 16 kHz Downsampler:** Converts whatever native sample rate the device mic uses (typically 48 kHz) into clean 16 kHz signed 16-bit PCM chunks (100 ms / 1600 samples) off the main UI thread.
4. **Adaptive Echo Gate:**
   - **Speakerphone / Car mode (default):** Strict half-duplex gate suppresses outbound mic packets while AI audio is playing plus a **1,100 ms post-playback tail** (`PLAYBACK_TAIL_MS`). Tap the orb to interrupt immediately.
   - **Headphones / Earbuds mode:** Enables full-duplex voice barge-in once 2 consecutive frames exceed the RMS threshold (`HEADPHONE_BARGE_IN_RMS = 0.085`).

---

## 3. Vision & Upload Pipeline

- **Live Camera (`📷`):** Captures video frames on an offscreen `<canvas>` at 1 fps (scaled to max 768 px JPEG), streams them over WebSocket to Gemini Live via `realtimeInput.video`, and writes a snapshot every 3 seconds privately to `/config/agy_uploads/latest.jpg` (outside `/config/www/`, offloaded to HA's executor thread).
- **Uploads (`📎`):** Images are resized to max 1024 px JPEG, saved privately to `/config/agy_uploads/latest.jpg`, and sent to Gemini Live alongside any caption typed in the input bar. Text/YAML/log files (up to 32 KB) are sent as `clientContent` turns.
- Because `latest.jpg` lives on the shared `/config` (`/homeassistant`) filesystem outside `www/`, Antigravity can inspect the exact uploaded image or live camera frame without ever exposing it over unauthenticated HTTP (`/local/`).

---

## 4. Home Assistant Tools (`live.py`)

| Tool | Execution Path | Design Highlights |
| --- | --- | --- |
| `get_ha_states` | In-process `hass.states` | Supports keyword + domain filters; automatically surfaces `person.*` plus custom presence sensors (`device_class: presence`, `phone_home`, `people_home`) on presence/home queries. |
| `get_recent_activity` | Executor thread → SQLite `mode=ro` | Queries `home-assistant_v2.db` directly with `AND`-joined SQL token predicates (`entity_id` or `state`), then deduplicates consecutive identical states **chronologically (oldest → newest)** so repeated states after HA restarts keep the original transition timestamp. |
| `call_ha_service` | `hass.services.async_call` | Supports arbitrary HA domains, services, `entity_id`, and JSON `service_data_json`. |
| `ask_antigravity` | `aiohttp` POST to bridge `/chat_stream` (fallback `/chat`) | Calls local `bridge/server.py` with bearer auth, forwards live NDJSON `thought` events to the PWA reply bubble as `tool_thought` WebSocket messages, surfaces structured errors honestly without silent fallbacks, and returns speech-cleaned results. |

---

## 5. Logs & Persistence

Because Home Assistant's **Terminal & SSH** add-on wipes ephemeral `/root` on container restarts and updates, all Antigravity binaries, OAuth credentials, config, and bridge scripts are stored on persistent `/data` and auto-symlinked back into `/root` by `/data/agy_bridge/start.sh` and `/data/.bash_profile`:

| Path | Location | Purpose |
| --- | --- | --- |
| `/data/.local` (`← /root/.local`) | Terminal & SSH add-on | Persistent `agy` CLI binary (`/data/.local/bin/agy`) |
| `/data/.gemini` (`← /root/.gemini`) | Terminal & SSH add-on | Persistent `agy` OAuth credentials, sessions & CLI state |
| `/data/.config/antigravity` (`← /root/.config/antigravity`) | Terminal & SSH add-on | Persistent `agy` credential scope config |
| `/data/.bash_profile` | Terminal & SSH add-on | Sets `PATH` and invokes `/data/agy_bridge/start.sh` on login |
| `/data/agy_bridge/start.sh` | Terminal & SSH add-on | Auto-restores `/root` symlinks, validates bridge PID via `/proc`, and launches `server.py` |
| `/data/agy_bridge/server.py` | Terminal & SSH add-on | Persistent dual-stack bridge server (`/health`, `/chat_stream`, `/chat`) |
| `/data/agy_bridge/token` | Terminal & SSH add-on | `chmod 600` bearer token |
| `/data/agy_bridge/sessions.json` | Terminal & SSH add-on | Rolling 30-min `agy` conversation state |
| `/data/agy_bridge/bridge.log` | Terminal & SSH add-on | Bridge HTTP, stream, and `agy` execution/error logs |
| `/config/agy_live.log` | Home Assistant `/config` | Live session transcripts, tool calls, and `TOOL_ERROR` logs |
| `/config/AGENTS.md` (`← /root/AGENTS.md`) | Home Assistant `/config` | Shared persistent home memory for `agy` & AGY Live |
| `/config/agy_uploads/latest.jpg` | Home Assistant `/config` | Private latest uploaded image or live camera frame (not exposed on `/local/`) |
| `/config/.storage/agy_conversation.security` | Home Assistant `/config` | Persistent per-IP brute-force lockout store managed via sidebar panel |
