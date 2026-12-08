#!/bin/sh
# Installer for Home Assistant Antigravity Live local AGY CLI bridge
# Run inside Home Assistant's Terminal & SSH add-on.
set -eu

REPO_RAW="https://raw.githubusercontent.com/roycruse/Homeassistant-Antigravity-Live/main"
BRIDGE_DIR="/data/agy_bridge"
PROFILE_FILE="/data/.bash_profile"

echo "=== Home Assistant Antigravity Live — Bridge Installer ==="

# 1. Ensure Python 3, curl, and bash are installed
if ! command -v python3 >/dev/null 2>&1 || ! command -v curl >/dev/null 2>&1 || ! command -v bash >/dev/null 2>&1; then
    if command -v apk >/dev/null 2>&1; then
        echo "[1/5] Installing python3, curl, and bash via apk..."
        apk add --no-cache python3 curl bash
    else
        echo "ERROR: Please install python3, curl, and bash first." >&2
        exit 1
    fi
else
    echo "[1/5] python3, curl, and bash already present."
fi

# 2. Persist /root/.local, /root/.gemini, and /root/.config/antigravity into /data so agy and auth survive SSH add-on restarts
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

# Install Google Antigravity CLI (agy) if not already installed
if [ ! -x "/root/.local/bin/agy" ] && ! command -v agy >/dev/null 2>&1; then
    echo "[2/5] Installing Google Antigravity CLI (agy)..."
    curl -fsSL https://antigravity.google/cli/install.sh | bash
else
    echo "[2/5] Antigravity CLI (agy) already installed."
fi
export PATH="/root/.local/bin:$PATH"

# 3. Deploy bridge files into persistent /data/agy_bridge
echo "[3/5] Installing bridge scripts into ${BRIDGE_DIR}..."
mkdir -p "${BRIDGE_DIR}"

SCRIPT_DIR="$(cd "$(dirname "$0")" 2>/dev/null && pwd || true)"
if [ -f "${SCRIPT_DIR}/server.py" ] && [ -f "${SCRIPT_DIR}/start.sh" ]; then
    cp "${SCRIPT_DIR}/server.py" "${BRIDGE_DIR}/server.py"
    cp "${SCRIPT_DIR}/start.sh" "${BRIDGE_DIR}/start.sh"
else
    curl -fsSL "${REPO_RAW}/bridge/server.py" -o "${BRIDGE_DIR}/server.py"
    curl -fsSL "${REPO_RAW}/bridge/start.sh" -o "${BRIDGE_DIR}/start.sh"
fi
chmod +x "${BRIDGE_DIR}/server.py" "${BRIDGE_DIR}/start.sh"

# Generate bearer token if missing
if [ ! -s "${BRIDGE_DIR}/token" ]; then
    python3 -c "import secrets, os; p='${BRIDGE_DIR}/token'; open(p,'w').write(secrets.token_hex(32)+'\n'); os.chmod(p, 0o600)"
    echo "    Generated new bearer token at ${BRIDGE_DIR}/token"
else
    chmod 600 "${BRIDGE_DIR}/token"
    echo "    Keeping existing bearer token at ${BRIDGE_DIR}/token"
fi

# 4. Wire up /data/.bash_profile so PATH, persistent symlinks, AGENTS.md, and bridge auto-start survive restarts
echo "[4/5] Configuring ${PROFILE_FILE}..."
touch "${PROFILE_FILE}"
if ! grep -q '/root/.local/bin' "${PROFILE_FILE}"; then
    printf '\nexport PATH="/root/.local/bin:$PATH"\n' >> "${PROFILE_FILE}"
fi
if ! grep -q '/data/agy_bridge/start.sh' "${PROFILE_FILE}"; then
    printf '\n# Auto-restore persistent symlinks and start Home Assistant Antigravity Live bridge\n[ -x /data/agy_bridge/start.sh ] && /data/agy_bridge/start.sh\n' >> "${PROFILE_FILE}"
fi

# 5. Restart bridge and verify health
echo "[5/5] Starting AGY bridge and checking health..."
if [ -f "${BRIDGE_DIR}/bridge.pid" ]; then
    kill "$(cat "${BRIDGE_DIR}/bridge.pid")" 2>/dev/null || true
    rm -f "${BRIDGE_DIR}/bridge.pid"
    sleep 1
fi
"${BRIDGE_DIR}/start.sh"
sleep 1

TOKEN="$(cat "${BRIDGE_DIR}/token")"
HEALTH="$(curl -fsS -H "Authorization: Bearer ${TOKEN}" http://127.0.0.1:8765/health || true)"

echo ""
echo "================================================================"
echo "  Bridge Health : ${HEALTH:-FAILED - check /data/agy_bridge/bridge.log}"
echo "  Bridge URL    : http://core-ssh:8765"
echo "                  (use http://a0d7b954-ssh:8765 for Advanced SSH add-on)"
echo "  Bearer Token  : ${TOKEN}"
echo "================================================================"
echo ""
echo "Next steps:"
echo "  1. Add 'python3' to Terminal & SSH add-on Configuration -> apks so it survives add-on updates."
echo "  2. If you haven't signed in to Antigravity yet, run:  agy"
echo "     Follow the sign-in prompt, then press Ctrl+D twice to exit."
echo "  3. Add the 'Home Assistant Antigravity Live' integration in Home Assistant"
echo "     using the Bridge URL and Bearer Token printed above."
echo "  4. Open https://<your-ha-url>/agy-live on your phone and paste the Bearer Token!"
