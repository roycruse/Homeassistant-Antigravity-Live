# Home Assistant Antigravity Live

[![Release](https://img.shields.io/github/v/release/roycruse/Homeassistant-Antigravity-Live?style=flat-square)](https://github.com/roycruse/Homeassistant-Antigravity-Live/releases)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5?style=flat-square)](https://hacs.xyz/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.1%2B-18BCF2?style=flat-square&logo=home-assistant&logoColor=white)](https://www.home-assistant.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg?style=flat-square)](LICENSE)

**Real-time voice, live camera, and full AI engineering control for Home Assistant.**

Home Assistant Antigravity Live turns your phone or browser into a live, low-latency, two-way voice & vision call with **Gemini Multimodal Live**, backed directly by **Google Antigravity CLI (`agy`)** running on your Home Assistant server.

Ask quick smart-home questions (*"Who's home?"*, *"Turn on the living room lights"*, *"What time did the front door open?"*) and get instant answers — or ask deep engineering questions (*"Check why my Zigbee sensor dropped off"*, *"Inspect this photo of my wiring"*, *"Write an automation for the porch light"*) and watch it seamlessly hand off to **Antigravity**, which can read your logs, inspect YAML/SQLite, edit files, and apply fixes directly on your server.

---

## Features

- **Real-Time Native Audio & Dual Distinct Voices (No Whisper / Piper Needed):** Streams 16 kHz PCM microphone audio and 24 kHz PCM responses directly over WebSocket with Gemini Live — natural pacing, 30 voices, selectable languages/accents (`en-GB`, `en-US`, `en-AU`, `de-DE`, `fr-FR`, `es-ES`, `it-IT`, `ja-JP`, or auto-detect), and independent **Gemini Live Voice** + **Antigravity Voice** selectors (streaming Antigravity replies directly via Gemini TTS so you can immediately hear which agent is speaking).
- **Smart Auto Speaker Mute & Clear Mic Mute:** Top-right speaker button defaults to **Auto Mode** (automatically silences voice playback when you type a question and re-enables audio when you speak), with one-tap locked **Muted** / **Always On** overrides — plus an unmistakable SVG **Mute Mic** / **Mic Off** control on the call bar.
- **4 Live Tools Built In:**
  - `get_ha_states` — Instant live Home Assistant entity lookup (with smart presence fallback).
  - `get_recent_activity` — Fast read-only SQLite recorder queries with exact state-transition timestamps (ignores HA-restart duplicates).
  - `call_ha_service` — Direct device & service control with verbal confirmation for critical actions.
  - `ask_antigravity` — Full local engineering agent via `agy` CLI with 30-minute rolling conversation continuity and real-time live thought/tool streaming (`POST /chat_stream`).
- **⚡ Direct Mode:** Toggle **Direct ON** to turn the app into a silent, zero-filler voice relay straight to Antigravity on your server.
- **📷 Live Camera Streaming & 📎 File / Screenshot Uploads:** Stream your phone camera at 1 fps (with automatic 3-second snapshots saved privately to `/config/agy_uploads/latest.jpg`, never exposed over `/local/`) or attach screenshots, photos, YAML files, and logs so both Gemini Live and Antigravity can inspect them.
- **Echo-Free Mobile PWA:** Installable home-screen Progressive Web App (`/agy-live`) featuring a strict half-duplex **Speakerphone / Car** echo gate (tap orb to interrupt), **Headphones** voice barge-in mode, animated orb tool-processing spinner with elapsed timer, Screen Wake Lock, and Media Session controls.
- **Persistent Project Memory (`AGENTS.md`):** Automatically pre-loads `/config/AGENTS.md` on every session and instructs the live model to delegate *"remember this"* preferences to Antigravity so your assistant never forgets across restarts.
- **Native HA Assist Support:** Also registers **Antigravity Live** as a standard Home Assistant `ConversationEntity` for use in Assist pipelines.

---

## Architecture

```mermaid
flowchart LR
    Phone["📱 Phone / Browser PWA<br/>(/agy-live)<br/>16kHz Mic • 24kHz Audio • 1fps Cam"]
    HA["🏠 Home Assistant Core<br/>(custom_components/agy_conversation)<br/>WS Proxy • HA Tools • SQLite"]
    Gemini["✨ Gemini Multimodal Live API<br/>(Real-time Audio & Vision)"]
    Bridge["🌉 Local AGY HTTP Bridge<br/>(Terminal & SSH :8765)<br/>Bearer Auth • Sessions"]
    AGY["🤖 Google Antigravity CLI (agy)<br/>Reads Logs • Edits YAML • Fixes Issues"]

    Phone <-->|"WSS (Bearer Token)"| HA
    HA <-->|"WSS (Server-side API Key)"| Gemini
    HA <-->|"Internal Docker HTTP<br/>(/chat_stream & /chat)"| Bridge
    Bridge <-->|"agy -p --output-format stream-json"| AGY
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for a deep dive into the audio pipeline, echo protection, tool routing, and security model.

---

## Prerequisites

Starting from a **fresh Home Assistant OS** machine, you will need:

1. **Home Assistant OS** (Raspberry Pi, Mini PC, Home Assistant Green/Yellow, or VM) running **HA Core 2025.1+** (tested on **2026.12**).
2. **HTTPS access to Home Assistant** (e.g., Nabu Casa, DuckDNS + NGINX Proxy Manager, Cloudflare Tunnel, or Tailscale HTTPS).
   > **Why HTTPS?** Mobile and desktop browsers only allow microphone (`getUserMedia`) and camera access on `https://` origins (or `http://localhost`).
3. **A Google account** for signing in to the **Google Antigravity CLI (`agy`)**.
4. **A Gemini API Key** from [Google AI Studio](https://aistudio.google.com/apikey) (either pasted into this integration or already configured in HA's official *Google Generative AI* integration).

---

## Complete Installation Guide (Fresh HA OS → Working Live Voice)

### Step 1: Install & Configure the Terminal & SSH Add-on

1. In Home Assistant, enable **Advanced Mode** on your user profile (click your profile icon at bottom-left → toggle **Advanced Mode** on).
2. Go to **Settings → Add-ons → Add-on Store** and install the official **Terminal & SSH** add-on.
3. Open **Terminal & SSH → Configuration** and add `python3` under **`apks`** so Python persists automatically across add-on updates:
   ```yaml
   apks:
     - python3
   ```
   *(If you use the community **Advanced SSH & Web Terminal** add-on instead, add `python3` under `packages:` and note your bridge URL in Step 5 will be `http://a0d7b954-ssh:8765` instead of `http://core-ssh:8765`.)*
4. Enable **Start on boot**, **Watchdog**, and **Show in sidebar**, then click **Start**.

---

### Step 2: Install the Persistent AGY Bridge & Antigravity CLI (`agy`)

> **Important (Why we run the bridge installer BEFORE signing in):** In Home Assistant's **Terminal & SSH** add-on, `/root` lives on ephemeral container storage and is wiped on every add-on restart or update, while `/data` is persistent and backed up. Running `bridge/install.sh` first automatically symlinks `/root/.local -> /data/.local`, `/root/.gemini -> /data/.gemini`, and `/root/.config/antigravity -> /data/.config/antigravity` so the `agy` binary and your Google OAuth sign-in survive restarts and rebuilds automatically.

Open the **Terminal** sidebar panel in Home Assistant and run the one-shot installer:

```bash
curl -fsSL https://raw.githubusercontent.com/roycruse/Homeassistant-Antigravity-Live/main/bridge/install.sh | sh
```

What this installer does automatically:
- Verifies `python3`, `curl`, and `bash` are installed.
- Creates persistent directories in `/data` and symlinks `/root/.local -> /data/.local`, `/root/.gemini -> /data/.gemini`, and `/root/.config/antigravity -> /data/.config/antigravity` (migrating any existing files safely).
- Installs Google Antigravity CLI (`agy`) directly into persistent `/data/.local/bin/agy`.
- Installs `server.py` and `start.sh` into persistent `/data/agy_bridge/`.
- Generates a cryptographically random 64-character bearer token at `/data/agy_bridge/token` (`chmod 600`).
- Wires `/data/.bash_profile` so `PATH`, persistent symlinks, `AGENTS.md`, and the bridge auto-start on future container restarts.
- Starts the dual-stack bridge on `[::]:8765` (internal Home Assistant Docker network only — **not** exposed to your LAN or internet) and verifies `/health` (`"agy_exists": true`).

**Save the Bridge URL and Bearer Token** printed at the end of the installer output. You can print your token again anytime with:

```bash
cat /data/agy_bridge/token
```

---

### Step 3: Sign In to Google Antigravity CLI (`agy`) & Verify

Still inside the Home Assistant **Terminal**, load the updated `PATH` and confirm the persistent symlinks and `agy` binary are in place:

```bash
source /data/.bash_profile
ls -ld /root/.local /root/.gemini /root/.config/antigravity
agy --version
```

Now sign in to your Google Antigravity account interactively:

```bash
agy
```

Follow the on-screen sign-in instructions (open the login URL in your browser and complete authentication). Because `/root/.gemini` and `/root/.config/antigravity` are symlinked into `/data`, your login persists across add-on restarts. Once `agy` reaches its prompt and is ready, press **`Ctrl+D` twice** (or type `/exit`) to return to the shell.

Verify headless execution and live bridge streaming end-to-end:

```bash
agy -p "Reply with just the word OK" --output-format json --effort low
```

```bash
TOKEN="$(cat /data/agy_bridge/token)"
curl -sS -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/health
```

You should see `{"status": "ok", "agy_exists": true, "effort": "low"}`.

---

### Step 4: Install the Home Assistant Integration

#### Option A: HACS (Recommended)

1. Open **HACS** in Home Assistant.
2. Click the **⋮** menu (top right) → **Custom repositories**.
3. Paste `https://github.com/roycruse/Homeassistant-Antigravity-Live` and select category **Integration**, then click **Add**.
4. Search for **Home Assistant Antigravity Live** in HACS and click **Download**.
5. **Restart Home Assistant Core** (*Settings → System → Restart*).

#### Option B: Manual Install (Directly from Terminal)

If you don't use HACS, you can install directly in your Home Assistant Terminal:

```bash
cd /tmp
git clone --depth 1 https://github.com/roycruse/Homeassistant-Antigravity-Live.git
cp -r Homeassistant-Antigravity-Live/custom_components/agy_conversation /homeassistant/custom_components/
rm -rf /tmp/Homeassistant-Antigravity-Live
ha core restart
```

---

### Step 5: Configure the Integration & Gemini API Key

1. If you don't already have a Gemini API key, create one at [Google AI Studio](https://aistudio.google.com/apikey).
2. In Home Assistant, go to **Settings → Devices & Services → + Add Integration**.
3. Search for **Home Assistant Antigravity Live** (or **Antigravity**) and click it.
4. Fill in the setup form:
   - **Bridge URL:** `http://core-ssh:8765` *(or `http://a0d7b954-ssh:8765` for Advanced SSH & Web Terminal)*
   - **Bearer Token:** Paste the 64-character token from Step 2 (`/data/agy_bridge/token`).
   - **Gemini API Key:** Paste your Gemini API key — **or leave blank** if you already have Home Assistant's official *Google Generative AI* integration configured (AGY Live automatically reuses its key!).
   - **Optimize Assist replies for spoken TTS:** Leave checked.
5. Click **Submit**. Home Assistant validates live connectivity to your bridge automatically.

---

### Step 6: Open & Install the Mobile PWA

1. **Easiest method (QR Code):** Open the **Antigravity Live** panel in your Home Assistant sidebar, enter an optional device name, click **Generate Pairing QR Code**, and scan it with your phone (each paired device gets its own revocable token).
2. **Manual method:** On your phone (Chrome on Android or Safari on iOS), open:
   ```text
   https://<your-ha-domain>/agy-live
   ```
   *(Quick setup shortcut: you can open `https://<your-ha-domain>/agy-live#token=<YOUR_TOKEN>` once — the app saves the token to local storage and immediately scrubs it from the address bar!)*
3. In **⚙️ Settings**, pick your preferred **Voice**, **Language / Accent**, **Live Model**, and **Echo Protection** mode, and tap **Save**.
4. **Install to Home Screen** (in Chrome: **⋮ → Add to Home screen / Install app**; in Safari: **Share → Add to Home Screen**).
5. Grant **Microphone** (and **Camera** if you want live vision) permissions when prompted.
6. *(Android tip)* To prevent Android from throttling audio when switching apps, set your browser's battery usage to **Unrestricted** in Android App Info.

---

### Step 7 (Optional but Recommended): Add Persistent Home Memory (`AGENTS.md`)

Both `agy` and **Home Assistant Antigravity Live** automatically load `/homeassistant/AGENTS.md` on every session so your assistant knows your hardware, quirks, and preferences without re-discovering them every time.

Copy the starter template from this repo:

```bash
curl -fsSL https://raw.githubusercontent.com/roycruse/Homeassistant-Antigravity-Live/main/AGENTS.example.md -o /homeassistant/AGENTS.md
ln -sf /homeassistant/AGENTS.md /root/AGENTS.md
```

Edit `/homeassistant/AGENTS.md` (or simply ask Antigravity to audit your Home Assistant setup and fill it in for you!). Whenever you tell AGY Live *"Remember that..."* or *"In the future, always check X"*, it will automatically delegate to Antigravity to update `AGENTS.md`.

---

### Step 8 (Optional): Use Antigravity in Home Assistant Assist

You can also use the text/voice conversation entity directly inside Home Assistant's built-in **Assist** pipelines:
1. Go to **Settings → Voice Assistants → Add Assistant** (or edit an existing one).
2. Under **Conversation agent**, select **Antigravity Live**.

---

## Using the App

| Control | What It Does |
| --- | --- |
| **Green / Blue / Amber Orb** | Tap to start a call, **tap while speaking to interrupt cleanly** (in Speakerphone mode), or tap while listening to mute. Turns amber with a rotating spinner & timer while tools or Antigravity are working. |
| **⚡ Direct** | Reconnects in strict silent relay mode — every message goes straight to Antigravity with zero spoken filler phrases. |
| **📷 Camera** | Streams your rear/front camera at 1 fps to Gemini Live and saves snapshots every 3 seconds privately to `/config/agy_uploads/latest.jpg` so you can ask Antigravity to inspect hardware, screens, or error codes. |
| **📎 Attach** | Upload screenshots, photos, YAML files, or logs directly into the conversation (images are also saved privately to `/config/agy_uploads/latest.jpg`). |
| **⚙️ Settings** | Configure Access Token, 30 Voices, Language/Accent, Live Model, Speakerphone vs. Headphones echo mode, and Auto-connect on launch. |

Say **"new conversation"** or **"start fresh"** at any time to reset Antigravity's rolling 30-minute conversation context.

---

## Bridge Environment Variables

You can customize `bridge/server.py` via environment variables before launching `start.sh`:

| Variable | Default | Description |
| --- | --- | --- |
| `AGY_BRIDGE_DIR` | `/data/agy_bridge` | Directory storing `token`, `sessions.json`, and `bridge.log`. |
| `AGY_BIN` | `/root/.local/bin/agy` | Path to the `agy` CLI binary. |
| `AGY_BRIDGE_HOST` | `::` | Dual-stack bind address (`::` listens on both IPv6 and IPv4 inside the add-on container). |
| `AGY_BRIDGE_PORT` | `8765` | Internal HTTP bridge port. |
| `AGY_SESSION_TTL` | `1800` | Rolling conversation continuity window in seconds (default 30 minutes). |
| `AGY_EFFORT` | `low` | Default `agy --effort` level (`low`, `medium`, `high`). Automatically escalates to `high` when you say *"deep dive"*, *"think hard"*, or *"full audit"*. |
| `AGY_TIMEOUT` | `180` | Max subprocess timeout in seconds per Antigravity turn. |

---

## Security & Privacy Model

- **Server-side Gemini API Key:** Your Gemini API key never leaves Home Assistant Core — the browser connects only to `/api/agy_live/ws` on your own HA instance.
- **Constant-Time Bearer Auth & Per-IP Lockout Protection:** Every WebSocket connection requires a constant-time (`hmac.compare_digest`) 192-bit per-device or 256-bit bridge token. Repeated failed WebSocket or pairing attempts (5 within 15 minutes) automatically lock out the offending IP (`HTTP 429`) in persistent storage, with full visibility and one-click **Unban / Clear All** management in the Home Assistant **Antigravity Live** sidebar panel.
- **Private Uploads (Never Exposed on `/local/`):** Camera snapshots and uploaded screenshots are saved to `/config/agy_uploads/latest.jpg` (outside `/config/www/`) so they are readable by Antigravity on disk and never served over HTTP.
- **Internal Docker Network Only:** The AGY bridge on port `8765` is never published on host ports; only Home Assistant Core can reach `http://core-ssh:8765` over Supervisor's internal network.
- **Note on Permissions:** The bridge invokes `agy` with `--dangerously-skip-permissions` so Antigravity can run non-interactively on your server. Protect your bearer token like a root SSH password, and only run this on a Home Assistant instance you control.

---

## Documentation & Support

- [Architecture Deep Dive](docs/ARCHITECTURE.md)
- [Troubleshooting Guide](docs/TROUBLESHOOTING.md)
- [Changelog](CHANGELOG.md)
- [Contributing](CONTRIBUTING.md)
- [Issues & Feature Requests](https://github.com/roycruse/Homeassistant-Antigravity-Live/issues)

---

## License

Released under the [MIT License](LICENSE).
