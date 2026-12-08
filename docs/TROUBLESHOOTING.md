# Troubleshooting Guide

## 1. "Could not connect to the AGY bridge" during integration setup

1. Open Home Assistant's **Terminal** and check if the bridge is running:
   ```bash
   TOKEN="$(cat /data/agy_bridge/token)"
   curl -i -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/health
   ```
   Confirm the JSON response includes `"status": "ok"` **and** `"agy_exists": true`. If `"agy_exists": false`, see Section 2 below.
2. If it fails to connect, start it manually and inspect `/data/agy_bridge/bridge.log`:
   ```bash
   /data/agy_bridge/start.sh
   tail -n 50 /data/agy_bridge/bridge.log
   ```
3. Confirm you used the right **Bridge URL** for your SSH add-on:
   - Official **Terminal & SSH** add-on: `http://core-ssh:8765`
   - Community **Advanced SSH & Web Terminal** add-on: `http://a0d7b954-ssh:8765`
4. Make sure **Protection Mode** / network isolation didn't change the add-on hostname — you can check the exact hostname with `hostname` inside the Terminal.

---

## 2. Bridge stopped or `agy` missing after a Terminal & SSH add-on restart/update or host reboot

- On the official **Terminal & SSH** add-on, `/data` persists across restarts and updates, while installed `apk` packages and `/root` are ephemeral and wiped whenever the container restarts.
- Make sure `python3` is listed under **Terminal & SSH → Configuration → `apks`**:
  ```yaml
  apks:
    - python3
  ```
- **Persistent `agy` binary & OAuth login:** `bridge/install.sh` and `bridge/start.sh` automatically store `agy` and its credentials on persistent `/data` via symlinks:
  - `/root/.local -> /data/.local` (`agy` binary)
  - `/root/.gemini -> /data/.gemini` (OAuth token & conversation history)
  - `/root/.config/antigravity -> /data/.config/antigravity` (credential scope)
  Verify all three symlinks are intact:
  ```bash
  ls -ld /root/.local /root/.gemini /root/.config/antigravity
  ```
  If you previously installed `agy` before `v1.4.2` without `/data` symlinks and a restart wiped `/root/.local/bin/agy`, simply re-run the bridge installer (`curl -fsSL https://raw.githubusercontent.com/roycruse/Homeassistant-Antigravity-Live/main/bridge/install.sh | sh`) to set up the `/data` symlinks and reinstall `agy` into `/data/.local/bin/agy`, then sign in once with `agy`. Future restarts will preserve both `agy` and your sign-in automatically.
- `/data/.bash_profile` calls `/data/agy_bridge/start.sh` automatically whenever a shell opens, restoring the symlinks and starting the bridge. After a host reboot or add-on restart on official **Terminal & SSH**, open the Terminal sidebar once (or, on **Advanced SSH & Web Terminal**, add `/data/agy_bridge/start.sh` to `init_commands:` for zero-touch startup).

---

## 3. Microphone or Camera Permission Denied in Browser

- Browsers block `navigator.mediaDevices.getUserMedia` on plain `http://` (except `localhost`).
- Always access `/agy-live` over **`https://`** (via Nabu Casa, DuckDNS + NGINX Proxy Manager, Cloudflare Tunnel, or Tailscale HTTPS).
- Check that your reverse proxy forwards **WebSocket upgrades** (`Upgrade: websocket` and `Connection: Upgrade`) on `/api/agy_live/ws`.

---

## 4. "Gemini API key not configured" (HTTP 503)

- Go to **Settings → Devices & Services → Home Assistant Antigravity Live → Configure** and paste your Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey), **or** configure Home Assistant's built-in **Google Generative AI** integration (AGY Live automatically falls back to its API key).

---

## 5. Audio Echo or Self-Interruption on Speakerphone

- Open **⚙️ Settings** in `/agy-live` and verify **Echo Protection** is set to **Speakerphone / Car (Zero Echo — tap orb to interrupt)**.
- Only use **Headphones / Earbuds** mode when wearing headphones or earbuds.
- Tap the orb once while the assistant is speaking to interrupt cleanly.

---

## 6. Mobile Browser Disconnects When Switching Apps or Screen Locks

- While the app is foregrounded, it holds a **Screen Wake Lock** and registers a **Media Session**.
- On Android, battery optimization may still throttle background tabs after a minute or two. Go to **Android Settings → Apps → Chrome → App battery usage → Unrestricted** to keep sessions alive in the background.

---

## 7. Antigravity (`agy`) Returns an Error or Times Out

Check the bridge log inside Terminal:

```bash
tail -n 80 /data/agy_bridge/bridge.log
```

Common causes:
- **`agy` binary missing (`"agy_exists": false` in `/health`):** Run `/data/agy_bridge/start.sh` to restore the `/root/.local -> /data/.local` symlink, or re-run `bridge/install.sh` (see Section 2).
- **`agy` not signed in:** Run `agy` interactively in Terminal and complete sign-in.
- **Stale session ID:** Say *"new conversation"* or delete `/data/agy_bridge/sessions.json`.
- **Long-running task exceeded 180 s:** Increase `AGY_TIMEOUT` (e.g. `AGY_TIMEOUT=300`) in `/data/agy_bridge/start.sh`.

---

## 8. Checking Live Transcripts, Tool Calls & Tool Errors

Every live session, tool invocation, and tool error (`TOOL_ERROR`) is logged to `/config/agy_live.log` (accessible as `/homeassistant/agy_live.log` in Terminal):

```bash
tail -n 50 /homeassistant/agy_live.log
```
