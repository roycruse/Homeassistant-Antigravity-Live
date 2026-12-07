# Home Assistant Project Memory (`AGENTS.md`)

> Copy this file to `/homeassistant/AGENTS.md` (and symlink `/root/AGENTS.md -> /homeassistant/AGENTS.md`).
> Both **Antigravity CLI (`agy`)** and **Home Assistant Antigravity Live** automatically load this file
> at the start of every session so your assistant always knows your home's architecture and quirks.

---

## System Snapshot

- **Host:** e.g., Raspberry Pi 5 / Mini PC / Home Assistant Green running Home Assistant OS.
- **Network:** e.g., Local LAN `192.168.1.x`, remote HTTPS via Nabu Casa / DuckDNS + Reverse Proxy.
- **Heating / Climate:** e.g., Boiler / Heat Pump / Thermostats / TRVs.
- **Lighting & Zigbee / Matter:** e.g., Zigbee2MQTT / ZHA / Matter devices.
- **Cameras & Security:** e.g., Reolink / Frigate / UniFi Protect.
- **Backups:** e.g., Daily encrypted local + cloud backups.

---

## Important Notes, Custom Sensors & Quirks

- **Presence Detection:** List any custom presence sensors (e.g. router Wi-Fi trackers or template sensors) if you don't rely solely on default GPS `person.*` entities.
- **Do-Not-Touch Quirks:** Document any fragile device settings, calibration values, or known sensor quirks so Antigravity never undoes them.
- **Critical Infrastructure:** Note any switches/entities that should never be turned off without explicit verbal confirmation (e.g. server UPS, boiler power switch, fridge plug).

---

## Standing Preferences

- Keep spoken answers concise and practical.
- Always update this file when completing a troubleshooting task or config change.
- Keep this file concise (under ~18 KB) and archive older logs if it grows large.

---

## Session Diary

### YYYY-MM-DD — Initial Setup
- Installed Home Assistant Antigravity Live (`v1.0.0`) and created initial `AGENTS.md`.
