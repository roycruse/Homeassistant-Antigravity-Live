# Troubleshooting Guide

## 1. "Could not connect to the AGY bridge" during integration setup

1. Open Home Assistant's **Terminal** and check if the bridge is running:
   ```bash
   TOKEN="$(cat /data/agy_bridge/token)"
   curl -i -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/health
   ```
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

## 2. Bridge stopped after a Terminal & SSH add-on update or host reboot

- On the official **Terminal & SSH** add-on, `/data` persists across updates, while installed `apk` packages and `/root` are rebuilt from the container image.
- Make sure `python3` is listed under **Terminal & SSH → Configuration → `apks`**:
  ```yaml
  apks:
    - python3
  ```
- If the add-on container itself was rebuilt, re-run the `agy` installer once (`curl -fsSL https://antigravity.google/cli/install.sh | bash`) and re-authenticate with `agy`.
- `/data/.bash_profile` starts the bridge automatically whenever a shell opens. To start it right after a host reboot before opening Terminal, either open Terminal once or add a startup command if using **Advanced SSH & Web Terminal** (`init_commands: ["/data/agy_bridge/start.sh"]`).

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
- **`agy` not signed in:** Run `agy` interactively in Terminal and complete sign-in.
- **Stale session ID:** Say *"new conversation"* or delete `/data/agy_bridge/sessions.json`.
- **Long-running task exceeded 180 s:** Increase `AGY_TIMEOUT` (e.g. `AGY_TIMEOUT=300`) in `/data/agy_bridge/start.sh`.

---

## 8. Checking Live Transcripts & Tool Calls

Every live session is logged to `/config/agy_live.log` (accessible as `/homeassistant/agy_live.log` in Terminal):

```bash
tail -n 50 /homeassistant/agy_live.log
```
