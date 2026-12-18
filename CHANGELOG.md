# Changelog

All notable changes to **Home Assistant Antigravity Live** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0/).

## [1.7.0] - 2026-12-18

### Added
- **In-App Antigravity Model Selector & Live Quota Readout (`bridge/server.py`, `live.py`, `www/index.html`, `www/panel.js`):**
  - Added `GET /models`, `GET /usage` (wrapping `agy usage --json` with a 60-second cache), and `GET`/`POST /model` endpoints on the local AGY bridge, persisting model preference in `model_pref.json` (default `auto`: Gemini 4 Neon High with automatic Claude Opus 5.5 Medium quota fallback).
  - Added authenticated Home Assistant relay endpoints `/api/agy_live/model_info` and `/api/agy_live/model` (supporting HA auth, bridge token, or paired device token).
  - Added a live top-bar model & quota status chip (amber/red warning states, flashes with a chat notice on model switch) and an **Antigravity Model** section with live quota bars in Settings (renaming the existing voice selector to **Live Voice Model**).
  - Added an **Antigravity Model & Quota** management card to the Home Assistant sidebar panel.
- **Automatic Quota Fallback to Claude (`bridge/server.py`):**
  - Automatically detects Gemini quota / `HTTP 429` / `RESOURCE_EXHAUSTED` errors, pins fallback state in `quota_fallback.json` (configurable via `AGY_PRIMARY_MODEL`, `AGY_QUOTA_FALLBACK_MODEL`, and `AGY_QUOTA_FALLBACK_HOURS`), retries the active turn immediately on Claude Opus 5.5 Medium, holds fallback for 3 hours or until the parsed reset window (whichever is longer), prefixes the spoken reply with a clear heads-up notice, and exposes `quota_fallback` status in `/health`.

### Fixed & Improved
- **Orchestrator Model `--effort` Compatibility (`bridge/server.py`):** Automatically inspects the active model, omits `--effort` for Orchestrator models (with automatic retry/cache fallback if any model rejects `--effort`), surfaces `exit_plan_mode` progress as `"Executing plan..."`, and reports active `model` and `effort` in `/health`.
- **Extended Long-Task Timeouts (`bridge/server.py`, `const.py`):** Raised `SUBPROCESS_TIMEOUT` from 180 s to 600 s (10 minutes) with a 180 s stream-stall watchdog (`AGY_TIMEOUT` / `AGY_STALL_TIMEOUT`) and bumped `REQUEST_TIMEOUT` to 610 s so complex Orchestrator and multi-step tasks complete reliably.

## [1.6.1] - 2026-12-08

### Changed
- **Reverted to Single Unified Gemini Live Voice (`live.py`, `www/index.html`):** Removed the separate Gemini TTS REST API path introduced in `v1.6.0` (which hit strict `HTTP 429` rate/quota limits, intermittent UK→US accent drift, and audio overlap). All spoken replies now stay natively inside the single low-latency Gemini Live WebSocket session with zero extra API calls, while silent typed/muted Antigravity replies continue to bypass audio cleanly.

### Added
- **Graceful No-Microphone & No-Speaker Fallback (`www/index.html`):**
  - On desktop PCs or devices without a microphone (or with mic access blocked), AGY Live now connects cleanly into text-chat mode instead of failing with a mic error, starting automatically in mic-muted (`No Mic`) mode. Clicking **No Mic** re-probes once in case a headset was plugged in and shows a dark-glass warning popup if still unavailable.
  - Detects missing audio playback hardware (on Chromium/Edge or if `AudioContext` init fails), starts automatically in playback-muted mode without overwriting saved speaker preferences, re-probes if unmuted, and shows a warning popup if no audio output device is found.
- **Voice Gender Labels (`www/index.html`):** Added `(F)` / `(M)` gender tags next to all 30 Gemini voices in Settings.
- **Automatic Bluetooth / Audio Route Switching (`www/index.html`):** Added a `devicechange` listener (`rebindAudioRoute`) so connecting or disconnecting car Bluetooth / external headsets mid-call automatically re-acquires both microphone input and playback output without dropping the live session.

## [1.6.0] - 2026-12-08

### Added
- **Dual Distinct Voices for Gemini Live & Antigravity (`live.py`, `www/index.html`):**
  - Added a second voice selector in Settings (**Gemini Live Voice**, default `Aoede`, and **Antigravity Voice**, default `Charon`, both offering all 30 Gemini voices).
  - When Antigravity answers via `ask_antigravity` with a distinct voice selected, `live.py` streams 24 kHz 16-bit PCM audio directly from Gemini TTS SSE (`gemini-3.8-flash-lite-tts` with automatic fallback to `gemini-3.1-flash-tts-preview` and `gemini-2.5-flash-preview-tts`, respecting your chosen language/accent) in ~0.5 s time-to-first-audio, while silently syncing the reply into Gemini Live's conversation context without double-speaking.
  - Raised the browser PCM ring buffer capacity to 120 seconds so long Antigravity explanations never wrap around during fast streaming.
- **Top-Right Smart Speaker Mute Button with Auto Mode (`live.py`, `www/index.html`):**
  - Added a speaker mute toggle button in the top-right header next to Settings (also configurable under **Speaker Output** in Settings) supporting three modes:
    - **Auto Mode (default):** Automatically mutes voice playback and chimes whenever you type a text message or upload a file/image (instant silent text-only reply), and automatically re-enables speaker audio whenever you speak a question — mirrored server-side to eliminate round-trip race conditions.
    - **Locked Muted:** Stays silent even when you speak, immediately stopping any active playback and skipping TTS generation.
    - **Locked Unmuted:** Always reads replies aloud, even when you type.

### Improved
- **Clear Microphone Mute Button (`www/index.html`):** Replaced the ambiguous speaker emoji (`🔇 Mute`) on the bottom call bar with crisp inline SVG microphone / slashed-microphone icons and explicit **`Mute Mic`** / **`Mic Off`** labels so microphone mute is immediately distinct from speaker playback mute.

## [1.5.0] - 2026-12-08

### Added
- **Per-IP Brute-Force Lockout & Sidebar Management Panel (`live.py`, `www/panel.js`):**
  - Automatically tracks failed authentication attempts on `/api/agy_live/ws` and `/api/agy_live/pair/claim` per client IP (resolved via Home Assistant's trusted-proxy `request.remote`). After **5 failed attempts within 15 minutes**, locks out the offending IP with `HTTP 429` and persists lockouts in `.storage/agy_conversation.security`.
  - Added authenticated `GET /api/agy_live/security` and `POST /api/agy_live/security/unban` endpoints (never blocked by AGY Live lockouts, so authenticated Home Assistant admins can always recover).
  - Added a **Security & IP Lockouts** card to the **Antigravity Live** Home Assistant sidebar panel displaying locked-out IPs, blocked hit counts, recent non-locked failed attempts, one-click **Unban** / **Clear** buttons, a **Clear All** action, and a top health-card alert badge whenever lockouts are active.

### Security
- **Private Camera & Screenshot Uploads (`live.py`):** Moved uploaded images and live camera snapshots out of `/config/www/agy_uploads/latest.jpg` (which Home Assistant served unauthenticated at `/local/agy_uploads/latest.jpg`) into private `/config/agy_uploads/latest.jpg`, keeping them 100% readable by Antigravity on disk while completely blocking unauthenticated HTTP access.

## [1.4.8] - 2026-12-08

### Improved
- **Borderless Seamless Waveform & Unified 3-Way Color Coding (`www/index.html`):**
  - Removed the box border/card around the waveform ribbon and feathered its left/right edges smoothly into the page background.
  - Unified the waveform, nebula glow, status badge, and chat bubbles into three distinct, high-contrast color themes: **Sky Blue / Cyan** for you (listening & user bubbles), **Violet / Fuchsia** for **Gemini Live** (speaking & Gemini bubbles), and **Emerald / Mint** for **Antigravity** (working, speaking & Antigravity bubbles), with `speakingSource` locked through the end of audio playback.

## [1.4.7] - 2026-12-08

### Changed
- **Clean Two-Responder Chat Bubbles (`www/index.html`):** Simplified AI speech bubbles to **Gemini Live** (violet-indigo bubble + Gemini sparkle avatar, including turns where Gemini calls HA tools directly) vs **Antigravity** (emerald-teal bubble + Antigravity avatar for `ask_antigravity` turns).

## [1.4.6] - 2026-12-08

### Added
- **Messenger-Style Sender Icons & Color-Coded Speech Bubbles (`www/index.html`):** Distinguished every response source visually in the chat transcript with its own circular SVG avatar badge, sender label, and speech bubble color:
  - **Gemini Live:** 4-point Gemini sparkle icon + violet-indigo speech bubble.
  - **Antigravity:** stylized Antigravity delta-orbit icon + emerald-teal speech bubble (also displayed alongside the live task thinking bubble).
  - **Home Assistant:** Home Assistant house icon + sky-cyan speech bubble for turns answered via HA tools (`get_ha_states`, `get_recent_activity`, `call_ha_service`).

## [1.4.5] - 2026-12-08

### Improved
- **Compact Horizontal Living Waveform / ECG Ribbon (`www/index.html`):** Replaced the tall circular orb stage (~290 px) with a sleek, full-width ~84 px living waveform / ECG neon ribbon with soft drifting nebula clouds behind it, freeing ~175 px of vertical screen space for the chat transcript and live task checklist. Reacts in real time to live microphone (`micAnalyser`) and AI speech (`playAnalyser`) waveforms, sweeps an amber ECG pulse while tools run, breathes calmly as an idle heartbeat logo when disconnected, and retains full tap-to-call / tap-to-interrupt / tap-to-mute interaction.

## [1.4.4] - 2026-12-08

### Fixed
- **Thinking Bubble Polish (`www/index.html`):**
  - Removed the redundant `"⚙️ Asking Antigravity..."` pill from the transcript when `ask_antigravity` runs (the live thinking bubble already shows Antigravity's status), while keeping tool pills for all other HA tools (`get_ha_states`, `get_recent_activity`, `call_ha_service`).
  - Added high-water-mark height locking (`lockTypingHeights`) on the thinking bubble and live activity header so the bubble smoothly expands when multi-line updates arrive and never shrinks or bounces back down until the final reply replaces it.
- **Narrow-Screen Sidebar Menu Button (`www/panel.js`):** Added a native Home Assistant top toolbar with `<ha-menu-button>` (wired to `hass` and `narrow`, plus a `hass-toggle-menu` fallback button) so the sidebar can be expanded cleanly on phones and narrow viewports.

## [1.4.3] - 2026-12-08

### Added
- **Terminal-Style Live Progress Checklist & Activity Feed in Thinking Bubble:**
  - Updated `bridge/server.py` (`/chat_stream`) to emit structured `{"type": "steps", "steps": [...]}` events from Antigravity's `update_steps` checklist (or automatically build and tick off a live tool-step checklist on shorter tasks) alongside rapidly-updating live `thought` status lines from active tool calls and streaming `text_delta` narration.
  - Updated `live.py` to relay `tool_steps` events over the WebSocket alongside `tool_thought`.
  - Redesigned the pending thinking bubble in `www/index.html` to match Antigravity CLI's live task display: an animated braille spinner + `X/Y steps ·` counter + rapidly-updating 1–2 line live status header at the top, with a live checklist underneath (`✓` green completed, `●` pulsing amber active, `○` pending, `✕` failed).

## [1.4.2] - 2026-12-08

### Fixed
- **Survive `core-ssh` Restarts Without Losing `agy` or OAuth Login:** Updated `bridge/install.sh` and `bridge/start.sh` to persist `/root/.local -> /data/.local`, `/root/.gemini -> /data/.gemini`, and `/root/.config/antigravity -> /data/.config/antigravity` onto `/data`, and to verify `/proc/<pid>/cmdline` before skipping bridge startup on a stale `bridge.pid`.
- **Reliable `/chat_stream` Error Handling & Live Thought Parsing (`bridge/server.py`):** Added executable binary checks before spawning `agy`, wrapped `/chat_stream` in `try/except` so errors always emit a structured NDJSON `result` instead of an empty 200 body, drained subprocess `stderr` in a background thread to prevent pipe deadlocks and include `stderr` in error diagnostics, and parsed `agy`'s nested `tool_info.parameters` (`toolSummary`, `Path`, `CommandLine`, `Query`) in `_describe_step_update`.
- **Eliminate Silent `"Done."` Fallback & Error Hallucinations (`live.py`):** Added missing `import re`, returned explicit error payloads when `/chat_stream` closes empty or reports `status != "ok"`, added a mandatory Error Honesty rule to both standard and Direct Mode prompts, removed the contradictory filler-speech instruction from `ask_antigravity`'s tool declaration, stopped caching failed tool calls in the 5-second dedup cache, logged `TOOL_ERROR` entries to `agy_live.log`, and updated `/api/agy_live/status` to flag `"agy_exists": false` as unhealthy.
- **Sanitized Public Bridge Prompt:** Removed a personal device model reference from `VOICE_PREFIX` in `bridge/server.py`.

### Documentation
- Reordered and updated `README.md` (Steps 2 & 3), `docs/TROUBLESHOOTING.md`, and `docs/ARCHITECTURE.md` so fresh installations run `bridge/install.sh` before signing in to `agy`, accurately documenting `/data` persistence, `/chat_stream` live thought streaming, QR-code device pairing, and `agy_exists` health checks.

## [1.4.1] - 2026-12-07

### Fixed
- **5-Second Tool Dedup Cache & 350 ms `toolResponse` Debounce:** Fast sequential HA tool calls (finishing in ~40 ms) were previously flushing separate `toolResponse` payloads before the next call arrived, causing Gemini Live to speak duplicate replies. Added a 5-second recent-call cache and a 350 ms debounce window before flushing `toolResponse` so sequential tool bursts coalesce into one single reply.

## [1.4.0] - 2026-12-07

### Added
- **Real-Time Live Thought & Execution Streaming:** Added `POST /chat_stream` to the AGY bridge (`bridge/server.py`) using `agy --output-format stream-json` NDJSON streaming, wired `live.py` to forward live `tool_thought` events over the WebSocket as Antigravity runs commands, reads/edits files, and thinks, and removed the static rotating placeholder phrases from `index.html`.

## [1.3.7] - 2026-12-07

### Fixed
- **Deduplicate Concurrent Tool Calls & Coalesce `toolResponse` Payloads:** Added in-flight tool-call deduplication and response batching in `live.py` so back-to-back Gemini Live `toolCall` messages never execute duplicate work or trigger twin spoken replies.

## [1.3.6] - 2026-12-07

### Fixed
- **Prevent Thought Bubble Clipping & Off-Screen Overflow:** Set `flex: 0 0 auto` and a fixed 3-line height (`58px`) on `.msg.typing` / `.typing-thought-wrap` and deferred `scrollTop` to `requestAnimationFrame` so the 3-line scrolling thought stack never gets compressed to 1 line or clipped off the bottom of the screen.

## [1.3.5] - 2026-12-07

### Improved
- **Multi-Line Scrolling Thought-Process Display:** Expanded the pending reply bubble's thought-process feed from a single line to a 3-line scrolling stack with progressive opacity fade so recent processing steps remain visible together before being replaced by the final spoken reply.

## [1.3.4] - 2026-12-07

### Fixed
- **Strip Leaked Internal Tool-Call Tokens:** Filtered out leaked Gemini Live `call:tool_name{...}` internal tokens from `outputTranscription` in `live.py` so raw tool syntax never appears in the chat transcript.
- **Persistent Thought-Process Bubble During Tool Calls:** Tracked `activeToolsCount` in `index.html` so early filler transcripts from Gemini Live no longer dismiss the scrolling thought-process typing bubble while Antigravity or HA tools are still running.

## [1.3.3] - 2026-12-07

### Improved
- **Cooperative Persona & Zero-Refusal Delegation:** Strengthened the AGY Live system prompt in `live.py` to enforce a warm, zero-attitude tone and immediate, unhesitating delegation to `ask_antigravity` for any request Gemini Live cannot fulfill directly.

## [1.3.2] - 2026-12-07

### Improved
- **Scrolling Thought-Process Indicator in Reply Bubble:** Added smooth scrolling status/thought-process messages alongside the three bouncing typing dots inside the pending AI reply bubble while Antigravity or Home Assistant tools are processing, transitioning to `"Composing spoken reply..."` when the tool completes and replacing cleanly with the final spoken reply once ready.

## [1.3.1] - 2026-12-07

### Improved
- **Soft Nebula / Cloud Audio Aura:** Replaced the pointy radial bars around the orb with 3 softly blurred, orbiting radial-gradient nebula clouds that swell and drift organically with live bass, mid, and treble voice energy.

## [1.3.0] - 2026-12-07

### Added
- **Gemini Live-Style Audio Waveform Visualizer:** Added a high-DPI radial Canvas audio waveform around the orb driven by live WebAudio `AnalyserNode` frequency data for both 24 kHz AI speech (cyan-to-violet) and microphone input (emerald-to-cyan), plus a warm amber pulse while tools run.

## [1.2.6] - 2026-12-07

### Improved
- **Chat Typing Bubble Indicator:** Moved the animated three-dots indicator out of the orb label and into a pending AI typing bubble (`• • •`) inside the chat window while tools execute, disappearing smoothly as soon as the response begins.

## [1.2.5] - 2026-12-07

### Added
- **Tool-Start Chime & Animated Scrolling Dots:** Plays a gentle ascending two-tone WebAudio chime (zero external files, zero stutter) and animates scrolling dots (`Working.` → `Working..` → `Working...`) on the orb whenever a tool starts running in the background.

## [1.2.4] - 2026-12-07

### Improved
- **Silent Tool Calling (No Filler Stutter):** Updated the Gemini Live system instruction to invoke all tools silently without spoken filler (relying on the UI's spinning progress orb), eliminating mid-sentence pauses during tool-call generation and delivering smooth, unbroken spoken responses once results return.

## [1.2.3] - 2026-12-07

### Added
- **Mid-Stream Audio Buffering Indicator:** When the AudioWorklet ring buffer drains mid-turn for more than 500 ms (e.g., during an upstream Gemini Live cloud pause), the orb now displays the spinning loader with a **"Buffering..."** label instead of prematurely reverting to "Listening".

## [1.2.2] - 2026-12-07

### Improved
- **Continuous AudioWorklet Ring Buffer Playback:** Replaced per-chunk `AudioBufferSourceNode` scheduling in `/agy-live` with a dedicated `Pcm24kPlayer` AudioWorklet ring buffer (100 ms pre-buffer, smooth linear resampling on the audio thread, instant zero-lag clear on interrupt, and zero per-chunk DOM updates).
- **Entity-ID Existence Safeguard (`call_ha_service`):** Verified supplied `entity_id` values against `hass.states` before executing service calls; non-existent guessed entity IDs are immediately rejected with a list of matching entities in the same domain so Gemini Live self-corrects on the spot.

## [1.2.1] - 2026-12-07

### Fixed
- **Smoother Audio Playback (Jitter Buffer):** Widened the WebAudio 24 kHz playback jitter buffer from 20–40 ms to 120 ms (resetting only on true underruns) to eliminate micro-stutters from normal network jitter.
- **Speakerphone Orb Label:** Updated the orb label during active speech to display **"Tap to interrupt"** in Speakerphone mode instead of always showing "Speaking".

## [1.2.0] - 2026-12-07

### Added
- **Per-Device Revocable Tokens & Device Management:**
  - Each phone or browser paired via a one-time QR code or pairing link now receives its own unique random token stored persistently in Home Assistant (`.storage/agy_conversation.devices`), instead of sharing the master bridge token.
  - Added optional **Device Name** label when generating a pairing QR code.
  - Added **Paired Devices** card to the Antigravity Live sidebar panel (`GET /api/agy_live/devices`, `POST /api/agy_live/devices/revoke`) showing each device's name, browser, last-seen timestamp, live online indicator, and a **Revoke** button that immediately disconnects any active WebSocket session and invalidates that device's token.

## [1.1.0] - 2026-12-07

### Added
- **Home Assistant Sidebar Panel (`Antigravity Live`):** Built-in custom panel (`panel.js`) featuring:
  - **One-Time Phone Pairing Links & Offline QR Codes:** Authenticated `POST /api/agy_live/pair/create` and single-use `POST /api/agy_live/pair/claim` endpoints (5-minute TTL) with a zero-dependency offline SVG QR code generator and automatic token claiming in `/agy-live?pair=<code>`.
  - **Live System Health Dashboard:** Authenticated `GET /api/agy_live/status` endpoint displaying real-time status checks for Gemini API key, local AGY bridge connectivity, HTTPS external URL, and `/config/AGENTS.md` project memory.
  - **Pre-Filled One-Line Bridge Setup Command:** Collapsible copyable Terminal & SSH install command pre-populated with the integration's bridge token.
  - **One-Click Auto-Paired Launch:** "Open Antigravity Live on This Device" automatically mints a fresh one-time pairing code so new browsers connect without manual token entry.
- **Auto-Generated Bridge Token in Config Flow:** Initial setup now auto-generates a cryptographically secure random bridge token and allows completing setup before the local bridge is started.

### Fixed
- **HTTP-Safe Clipboard Copy:** Added `textarea` + `document.execCommand("copy")` fallback for copying pairing links and setup commands on local HTTP origins and webviews.
- **Password Manager Autofill:** Added non-login autocomplete attributes to `/agy-live` chat and token inputs so browsers no longer autofill Home Assistant usernames into the chat box.

## [1.0.0] - 2026-12-07

### Fixed
- Offloaded `AgyLivePageView.get()` (`index.html` filesystem check & read) to Home Assistant's executor thread (`hass.async_add_executor_job`), eliminating all `homeassistant.util.loop` blocking I/O warnings.

### Changed
- Promoted **Home Assistant Antigravity Live** to `v1.0.0` stable release after end-to-end verification of real-time voice, vision, uploads, Direct Mode, live HA/SQLite tools, and zero-warning HA Core operation.

## [0.0.1] - 2026-12-07

### Added
- **Home Assistant Custom Integration (`agy_conversation`)**:
  - Registers **Antigravity Live** as a native Home Assistant `ConversationEntity` (usable in HA Assist pipelines).
  - Serves the mobile-first **Home Assistant Antigravity Live** Progressive Web App (`/agy-live`, `/agy-live/manifest.json`, `/agy-live/icon.svg`).
  - Bidirectional WebSocket relay (`/api/agy_live/ws`) streaming real-time 16 kHz PCM16 microphone input and 24 kHz PCM16 audio playback directly with the Gemini Multimodal Live API.
  - Config Flow & Options Flow supporting Bridge URL, Bearer Token, optional standalone Gemini API Key (or automatic reuse of HA's Google Generative AI integration key), and TTS voice optimization toggle.
- **4 Built-in Live Tools**:
  - `get_ha_states`: Instant live entity lookup with smart presence fallback (`person.*` + custom presence sensors).
  - `get_recent_activity`: Read-only SQLite recorder query with chronological state-transition deduplication and multi-token SQL filtering.
  - `call_ha_service`: Direct Home Assistant device and service control.
  - `ask_antigravity`: Full delegation to the local Google Antigravity CLI (`agy`) for deep troubleshooting, log analysis, YAML/code edits, visual inspection, and persistent memory updates.
- **Voice, Vision & Mobile UX**:
  - 30 Gemini Live voices, selectable language/accent (`en-GB`, `en-US`, `en-AU`, `de-DE`, `fr-FR`, `es-ES`, `it-IT`, `ja-JP`, `auto`), and selectable Gemini Live models.
  - Half-duplex Speakerphone/Car echo gate (tap orb to interrupt) + Headphones voice barge-in mode.
  - **Direct Mode (`⚡ Direct`)**: Silent strict relay straight to Antigravity without intermediate commentary.
  - **Live Camera Streaming (`📷`)** at 1 fps + periodic snapshots saved to `/config/www/agy_uploads/latest.jpg` for on-demand Antigravity analysis.
  - **File & Screenshot Upload (`📎`)**: Images and text/YAML/log files sent directly into the live session and saved for Antigravity inspection.
  - Animated orb tool-processing spinner with elapsed timer, Screen Wake Lock, and Media Session controls.
  - Optional `/config/AGENTS.md` pre-loading with persistent memory delegation rule.
- **Local AGY CLI Bridge (`bridge/`)**:
  - Dual-stack (`IPv6` + `IPv4`) HTTP bridge (`server.py`) with bearer-token auth, 30-minute rolling conversation continuity, speech markdown cleaner, and effort escalation.
  - One-shot `install.sh` and idempotent `start.sh` for Home Assistant's Terminal & SSH add-on.
- **Documentation & Templates**:
  - Complete start-to-finish installation guide from a fresh Home Assistant OS machine, architecture deep dive, troubleshooting guide, example `AGENTS.example.md`, contributing guide, and GitHub issue templates.
