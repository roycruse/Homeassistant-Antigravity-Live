#!/bin/sh
# Restore persistent symlinks so agy binary, auth, config, and memory survive core-ssh restarts
mkdir -p /data/.local/bin /data/.gemini /data/.config/antigravity /root/.config
if [ ! -L /root/.local ]; then
    [ -d /root/.local ] && cp -a /root/.local/. /data/.local/ 2>/dev/null || true
    rm -rf /root/.local
    ln -s /data/.local /root/.local
fi
if [ ! -L /root/.gemini ]; then
    [ -d /root/.gemini ] && cp -a /root/.gemini/. /data/.gemini/ 2>/dev/null || true
    rm -rf /root/.gemini
    ln -s /data/.gemini /root/.gemini
fi
if [ ! -L /root/.config/antigravity ]; then
    [ -d /root/.config/antigravity ] && cp -a /root/.config/antigravity/. /data/.config/antigravity/ 2>/dev/null || true
    rm -rf /root/.config/antigravity
    ln -s /data/.config/antigravity /root/.config/antigravity
fi
[ -f /homeassistant/AGENTS.md ] && [ ! -L /root/AGENTS.md ] && ln -sf /homeassistant/AGENTS.md /root/AGENTS.md
[ -f /data/.gitconfig ] && [ ! -L /root/.gitconfig ] && ln -sf /data/.gitconfig /root/.gitconfig

PIDFILE="/data/agy_bridge/bridge.pid"
if [ -f "$PIDFILE" ]; then
    OLD_PID="$(cat "$PIDFILE" 2>/dev/null || true)"
    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null && grep -qa "agy_bridge/server.py" "/proc/${OLD_PID}/cmdline" 2>/dev/null; then
        exit 0
    fi
    rm -f "$PIDFILE"
fi

if ! command -v python3 >/dev/null 2>&1; then
    mkdir -p /data/agy_bridge
    printf '%s [ERROR] python3 not found; add python3 to Terminal & SSH apks\n' "$(date '+%Y-%m-%d %H:%M:%S')" >> /data/agy_bridge/bridge.log
    exit 1
fi

setsid python3 /data/agy_bridge/server.py </dev/null >/dev/null 2>&1 &
echo $! > "$PIDFILE"
