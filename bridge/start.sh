#!/bin/sh
PIDFILE="/data/agy_bridge/bridge.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    exit 0
fi
setsid python3 /data/agy_bridge/server.py </dev/null >/dev/null 2>&1 &
echo $! > "$PIDFILE"
