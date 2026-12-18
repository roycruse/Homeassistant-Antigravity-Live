/**
 * Home Assistant Antigravity Live — Sidebar Pairing & Setup Panel
 * Zero external dependencies: includes a compact offline QR Code SVG encoder (Byte mode, ECC-L, V1-V6).
 */

// --- Compact Offline QR Code Encoder (Byte Mode, ECC Level L, Versions 1..6) ---
const QR_VERSIONS = [
  null,
  { size: 21, dataCw: 19, ecCw: 7, align: [] },
  { size: 25, dataCw: 34, ecCw: 10, align: [6, 18] },
  { size: 29, dataCw: 55, ecCw: 15, align: [6, 22] },
  { size: 33, dataCw: 80, ecCw: 20, align: [6, 26] },
  { size: 37, dataCw: 108, ecCw: 26, align: [6, 30] },
  { size: 41, dataCw: 136, ecCw: 18, blocks: 2, align: [6, 34] }, // V6-L: 2 blocks of (68 data, 18 ec)
];

const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
(() => {
  let x = 1;
  for (let i = 0; i < 255; i++) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
})();

function gfMul(a, b) {
  return a === 0 || b === 0 ? 0 : GF_EXP[GF_LOG[a] + GF_LOG[b]];
}

function rsGenerator(degree) {
  let poly = [1];
  for (let i = 0; i < degree; i++) {
    const next = new Array(poly.length + 1).fill(0);
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= poly[j];
      next[j + 1] ^= gfMul(poly[j], GF_EXP[i]);
    }
    poly = next;
  }
  return poly;
}

function rsCompute(data, ecLen) {
  const gen = rsGenerator(ecLen);
  const rem = new Uint8Array(ecLen);
  for (let i = 0; i < data.length; i++) {
    const factor = data[i] ^ rem[0];
    rem.copyWithin(0, 1);
    rem[ecLen - 1] = 0;
    if (factor !== 0) {
      for (let j = 0; j < ecLen; j++) {
        rem[j] ^= gfMul(gen[j + 1], factor);
      }
    }
  }
  return rem;
}

function generateQrSvg(text) {
  const bytes = new TextEncoder().encode(text);
  let ver = 0;
  for (let v = 1; v < QR_VERSIONS.length; v++) {
    if (bytes.length + 2 <= QR_VERSIONS[v].dataCw) {
      ver = v;
      break;
    }
  }
  if (!ver) return "";

  const cfg = QR_VERSIONS[ver];
  const size = cfg.size;

  // Build bit buffer: 0100 (Byte) + 8-bit length + bytes + terminator + pad
  const bits = [];
  const pushBits = (val, len) => {
    for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1);
  };
  pushBits(0b0100, 4);
  pushBits(bytes.length, 8);
  for (const b of bytes) pushBits(b, 8);
  const maxBits = cfg.dataCw * 8;
  for (let i = 0; i < 4 && bits.length < maxBits; i++) bits.push(0);
  while (bits.length % 8 !== 0) bits.push(0);
  const padBytes = [0xec, 0x11];
  let padIdx = 0;
  while (bits.length < maxBits) {
    pushBits(padBytes[padIdx % 2], 8);
    padIdx++;
  }

  const dataCw = new Uint8Array(cfg.dataCw);
  for (let i = 0; i < cfg.dataCw; i++) {
    let b = 0;
    for (let j = 0; j < 8; j++) b = (b << 1) | bits[i * 8 + j];
    dataCw[i] = b;
  }

  // Error correction + interleaving
  const numBlocks = cfg.blocks || 1;
  const blockDataLen = cfg.dataCw / numBlocks;
  const dataBlocks = [];
  const ecBlocks = [];
  for (let b = 0; b < numBlocks; b++) {
    const slice = dataCw.slice(b * blockDataLen, (b + 1) * blockDataLen);
    dataBlocks.push(slice);
    ecBlocks.push(rsCompute(slice, cfg.ecCw));
  }
  const codewords = [];
  for (let i = 0; i < blockDataLen; i++) {
    for (let b = 0; b < numBlocks; b++) codewords.push(dataBlocks[b][i]);
  }
  for (let i = 0; i < cfg.ecCw; i++) {
    for (let b = 0; b < numBlocks; b++) codewords.push(ecBlocks[b][i]);
  }

  // Matrix setup: -1 = empty, 0 = light, 1 = dark
  const mat = Array.from({ length: size }, () => new Int8Array(size).fill(-1));
  const isFunc = Array.from({ length: size }, () => new Uint8Array(size));

  const setFunc = (r, c, val) => {
    if (r >= 0 && r < size && c >= 0 && c < size) {
      mat[r][c] = val ? 1 : 0;
      isFunc[r][c] = 1;
    }
  };

  // Finder patterns + separators
  const drawFinder = (r0, c0) => {
    for (let r = -1; r <= 7; r++) {
      for (let c = -1; c <= 7; c++) {
        const inOuter = r >= 0 && r <= 6 && c >= 0 && c <= 6;
        const dark =
          inOuter &&
          (r === 0 || r === 6 || c === 0 || c === 6 || (r >= 2 && r <= 4 && c >= 2 && c <= 4));
        setFunc(r0 + r, c0 + c, dark);
      }
    }
  };
  drawFinder(0, 0);
  drawFinder(0, size - 7);
  drawFinder(size - 7, 0);

  // Timing patterns
  for (let i = 8; i < size - 8; i++) {
    setFunc(6, i, i % 2 === 0);
    setFunc(i, 6, i % 2 === 0);
  }

  // Alignment patterns
  for (const r0 of cfg.align) {
    for (const c0 of cfg.align) {
      if (isFunc[r0][c0]) continue;
      for (let r = -2; r <= 2; r++) {
        for (let c = -2; c <= 2; c++) {
          const dark = Math.max(Math.abs(r), Math.abs(c)) !== 1;
          setFunc(r0 + r, c0 + c, dark);
        }
      }
    }
  }

  // Reserve format info + dark module
  for (let i = 0; i < 9; i++) {
    if (!isFunc[8][i]) setFunc(8, i, 0);
    if (!isFunc[i][8]) setFunc(i, 8, 0);
  }
  for (let i = size - 8; i < size; i++) {
    if (!isFunc[8][i]) setFunc(8, i, 0);
    if (!isFunc[i][8]) setFunc(i, 8, 0);
  }
  setFunc(size - 8, 8, 1);

  // Place data bits with Mask 0: (r + c) % 2 === 0
  let bitIdx = 0;
  const totalBits = codewords.length * 8;
  let upward = true;
  for (let col = size - 1; col >= 1; col -= 2) {
    if (col === 6) col--;
    for (let i = 0; i < size; i++) {
      const r = upward ? size - 1 - i : i;
      for (let dx = 0; dx < 2; dx++) {
        const c = col - dx;
        if (isFunc[r][c]) continue;
        let bit = 0;
        if (bitIdx < totalBits) {
          bit = (codewords[bitIdx >>> 3] >>> (7 - (bitIdx & 7))) & 1;
          bitIdx++;
        }
        if ((r + c) % 2 === 0) bit ^= 1;
        mat[r][c] = bit;
      }
    }
    upward = !upward;
  }

  // Format bits for ECC Level L (01) + Mask 0 (000) => 0b111011111000100 (0x77C4)
  const fmt = 0x77c4;
  const fmtCoords1 = [
    [8, 0], [8, 1], [8, 2], [8, 3], [8, 4], [8, 5], [8, 7], [8, 8],
    [7, 8], [5, 8], [4, 8], [3, 8], [2, 8], [1, 8], [0, 8],
  ];
  const fmtCoords2 = [
    [size - 1, 8], [size - 2, 8], [size - 3, 8], [size - 4, 8],
    [size - 5, 8], [size - 6, 8], [size - 7, 8],
    [8, size - 8], [8, size - 7], [8, size - 6], [8, size - 5],
    [8, size - 4], [8, size - 3], [8, size - 2], [8, size - 1],
  ];
  for (let i = 0; i < 15; i++) {
    const bit = (fmt >>> (14 - i)) & 1;
    const [r1, c1] = fmtCoords1[i];
    const [r2, c2] = fmtCoords2[i];
    mat[r1][c1] = bit;
    mat[r2][c2] = bit;
  }

  const quiet = 4;
  const full = size + quiet * 2;
  let path = "";
  for (let r = 0; r < size; r++) {
    for (let c = 0; c < size; c++) {
      if (mat[r][c] === 1) {
        path += `M${c + quiet},${r + quiet}h1v1h-1z`;
      }
    }
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${full} ${full}" width="240" height="240" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#ffffff"/><path d="${path}" fill="#000000"/></svg>`;
}

// --- Home Assistant Custom Panel Web Component ---
class AgyLivePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._countdownTimer = null;
    this._expiresAt = 0;
    this._currentUrl = "";
    this._narrow = false;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._rendered) {
      this._render();
      this._rendered = true;
    }
    this._syncMenuButton();
  }

  set narrow(narrow) {
    this._narrow = Boolean(narrow);
    this._syncMenuButton();
  }

  _syncMenuButton() {
    if (!this.shadowRoot) return;
    const menuBtn = this.shadowRoot.getElementById("haMenuBtn");
    if (menuBtn) {
      menuBtn.hass = this._hass;
      menuBtn.narrow = this._narrow;
    }
    const fallbackBtn = this.shadowRoot.getElementById("fallbackMenuBtn");
    if (fallbackBtn) {
      const hasNative = Boolean(customElements.get("ha-menu-button"));
      const showFallback = !hasNative && (this._narrow || this._hass?.dockedSidebar === "always_hidden");
      fallbackBtn.style.display = showFallback ? "inline-flex" : "none";
    }
  }

  disconnectedCallback() {
    if (this._countdownTimer) clearInterval(this._countdownTimer);
  }

  _render() {
    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
          min-height: 100vh;
          background: var(--primary-background-color, #111);
          color: var(--primary-text-color, #fff);
          font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif);
          box-sizing: border-box;
        }
        .ha-toolbar {
          position: sticky;
          top: 0;
          z-index: 4;
          display: flex;
          align-items: center;
          gap: 8px;
          height: var(--header-height, 56px);
          padding: 0 16px 0 8px;
          background: var(--app-header-background-color, var(--primary-background-color, #111));
          color: var(--app-header-text-color, var(--primary-text-color, #fff));
          border-bottom: 1px solid var(--divider-color, rgba(255,255,255,0.12));
          box-sizing: border-box;
        }
        .ha-toolbar-title {
          font-size: 20px;
          font-weight: 500;
          letter-spacing: 0.01em;
          margin-left: 4px;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .menu-fallback-btn {
          display: none;
          align-items: center;
          justify-content: center;
          width: 40px;
          height: 40px;
          padding: 0;
          border-radius: 50%;
          background: transparent;
          color: inherit;
          cursor: pointer;
          border: none;
        }
        .menu-fallback-btn:hover {
          background: rgba(255, 255, 255, 0.08);
        }
        .content {
          padding: 20px 16px 28px;
          box-sizing: border-box;
        }
        .wrap {
          max-width: 680px;
          margin: 0 auto;
        }
        .card {
          background: var(--card-background-color, #1c1c1c);
          border-radius: 16px;
          padding: 24px;
          box-shadow: 0 2px 12px rgba(0,0,0,0.2);
          margin-bottom: 20px;
        }
        h1 {
          margin: 0 0 8px;
          font-size: 24px;
          font-weight: 600;
        }
        p {
          margin: 0 0 16px;
          color: var(--secondary-text-color, #aaa);
          line-height: 1.5;
        }
        .btn-row {
          display: flex;
          flex-wrap: wrap;
          gap: 12px;
          margin-top: 12px;
        }
        button {
          cursor: pointer;
          border: none;
          border-radius: 10px;
          padding: 12px 18px;
          font-size: 14px;
          font-weight: 600;
          transition: opacity 0.15s;
        }
        button:hover { opacity: 0.9; }
        button:disabled { opacity: 0.5; cursor: not-allowed; }
        .primary {
          background: var(--primary-color, #03a9f4);
          color: #fff;
        }
        .secondary {
          background: var(--secondary-background-color, #2c2c2c);
          color: var(--primary-text-color, #fff);
        }
        .pair-box {
          display: none;
          margin-top: 24px;
          padding-top: 20px;
          border-top: 1px solid var(--divider-color, #333);
          text-align: center;
        }
        .pair-box.visible { display: block; }
        .qr-frame {
          display: inline-block;
          padding: 12px;
          background: #fff;
          border-radius: 14px;
          margin: 12px 0;
        }
        .url-box {
          word-break: break-all;
          font-family: monospace;
          font-size: 12px;
          background: var(--secondary-background-color, #252525);
          padding: 10px 12px;
          border-radius: 8px;
          margin: 10px 0 14px;
          color: var(--primary-text-color, #eee);
        }
        .meta {
          font-size: 13px;
          color: var(--secondary-text-color, #aaa);
          margin-bottom: 12px;
        }
        .error {
          color: var(--error-color, #ef5350);
          margin-top: 12px;
          font-size: 14px;
        }
        .status-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
          gap: 10px;
          margin: 14px 0 16px;
        }
        .pill {
          display: flex;
          align-items: center;
          gap: 10px;
          padding: 10px 12px;
          border-radius: 10px;
          background: var(--secondary-background-color, #252525);
          font-size: 13px;
        }
        .dot {
          width: 10px;
          height: 10px;
          border-radius: 50%;
          flex-shrink: 0;
        }
        .dot.ok { background: #4caf50; }
        .dot.bad { background: #ef5350; }
        .dot.warn { background: #ffb300; }
        .pill-label { font-weight: 600; }
        .pill-sub { font-size: 11px; color: var(--secondary-text-color, #aaa); }
        details {
          margin-top: 14px;
          padding-top: 12px;
          border-top: 1px solid var(--divider-color, #333);
        }
        summary {
          cursor: pointer;
          font-size: 13px;
          font-weight: 600;
          color: var(--primary-color, #03a9f4);
          user-select: none;
        }
        .danger {
          background: var(--error-color, #d32f2f);
          color: #fff;
          padding: 8px 14px;
          font-size: 13px;
        }
        .field {
          width: 100%;
          box-sizing: border-box;
          padding: 10px 12px;
          border-radius: 8px;
          border: 1px solid var(--divider-color, #444);
          background: var(--secondary-background-color, #252525);
          color: var(--primary-text-color, #fff);
          font-size: 14px;
          margin-bottom: 12px;
        }
        .dev-row {
          display: flex;
          justify-content: space-between;
          align-items: center;
          gap: 12px;
          padding: 12px;
          border-radius: 10px;
          background: var(--secondary-background-color, #252525);
          margin-bottom: 8px;
        }
        .dev-name { font-weight: 600; font-size: 14px; }
        .dev-meta { font-size: 12px; color: var(--secondary-text-color, #aaa); margin-top: 2px; }
      </style>
      <div class="ha-toolbar">
        <ha-menu-button id="haMenuBtn"></ha-menu-button>
        <button id="fallbackMenuBtn" class="menu-fallback-btn" aria-label="Open menu" title="Open menu">
          <svg viewBox="0 0 24 24" width="24" height="24" fill="currentColor"><path d="M3 6h18v2H3V6zm0 5h18v2H3v-2zm0 5h18v2H3v-2z"/></svg>
        </button>
        <div class="ha-toolbar-title">Antigravity Live</div>
      </div>
      <div class="content">
      <div class="wrap">
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
            <h1 style="margin:0;font-size:20px;">System Health</h1>
            <button id="refreshStatusBtn" class="secondary" style="padding:8px 14px;font-size:13px;">Refresh Health</button>
          </div>
          <div id="statusGrid" class="status-grid">
            <div class="pill"><span class="dot warn"></span><div><div class="pill-label">Checking system health...</div></div></div>
          </div>
          <details id="installDetails">
            <summary>One-Line Bridge Setup Command (Terminal &amp; SSH)</summary>
            <p style="margin:10px 0 8px;font-size:13px;">Paste this once in Home Assistant's <strong>Terminal &amp; SSH</strong> add-on to install and start the local Antigravity bridge with your auto-generated token:</p>
            <div id="installCmdBox" class="url-box">Loading...</div>
            <button id="copyCmdBtn" class="secondary">Copy Setup Command</button>
          </details>
        </div>

        <div class="card">
          <h1 style="font-size:20px;">Pair a Phone or Browser</h1>
          <p>Generate a single-use link and QR code. Each paired device receives its own unique revocable token so you can kick off any device at any time.</p>
          <input id="deviceLabelInput" class="field" type="text" placeholder="Optional device name (e.g. My Phone, Living Room Tablet)" maxlength="60" autocomplete="off" />
          <div class="btn-row">
            <button id="genBtn" class="primary">Generate One-Time Pairing QR Code</button>
            <button id="openLocalBtn" class="secondary">Open Antigravity Live on This Device</button>
          </div>
          <div id="errEl" class="error"></div>

          <div id="pairBox" class="pair-box">
            <div id="qrFrame" class="qr-frame"></div>
            <div id="countdownEl" class="meta"></div>
            <div id="urlBox" class="url-box"></div>
            <div class="btn-row" style="justify-content:center;">
              <button id="copyBtn" class="secondary">Copy Pairing Link</button>
            </div>
          </div>
        </div>

        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:8px;">
            <h1 style="font-size:20px;margin:0;">Antigravity Model &amp; Quota</h1>
            <button id="refreshQuotaBtn" class="secondary" style="padding:8px 14px;font-size:13px;">Refresh</button>
          </div>
          <select id="agyModelSel" style="width:100%;padding:10px;border-radius:10px;font-size:14px;margin-bottom:6px;"><option value="auto">Auto — Gemini 4 Neon, Claude on quota limit</option></select>
          <p id="agyModelInfo" style="font-size:13px;margin:0 0 12px;">Loading…</p>
          <div id="quotaList"><p style="margin:0;">Loading quota…</p></div>
        </div>

        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:12px;">
            <h1 style="font-size:20px;margin:0;">Paired Devices</h1>
            <button id="refreshDevicesBtn" class="secondary" style="padding:8px 14px;font-size:13px;">Refresh</button>
          </div>
          <div id="devicesList"><p style="margin:0;">Loading paired devices...</p></div>
        </div>

        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:8px;">
            <h1 style="font-size:20px;margin:0;">Security &amp; IP Lockouts</h1>
            <div style="display:flex;gap:8px;">
              <button id="unbanAllBtn" class="danger" style="display:none;padding:8px 14px;font-size:13px;">Clear All</button>
              <button id="refreshSecurityBtn" class="secondary" style="padding:8px 14px;font-size:13px;">Refresh</button>
            </div>
          </div>
          <p id="securitySub" style="font-size:13px;margin-bottom:12px;">Automatically locks out any IP after 5 failed WebSocket or pairing attempts within 15 minutes. Authenticated Home Assistant sessions can always view and remove lockouts here.</p>
          <div id="securityList"><p style="margin:0;">Loading security status...</p></div>
        </div>
      </div>
      </div>
    `;

    this.shadowRoot.getElementById("fallbackMenuBtn").addEventListener("click", () => {
      this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true }));
    });
    this._syncMenuButton();
    this.shadowRoot.getElementById("refreshStatusBtn").addEventListener("click", () => this._loadStatus());
    this.shadowRoot.getElementById("refreshDevicesBtn").addEventListener("click", () => this._loadDevices());
    this.shadowRoot.getElementById("refreshSecurityBtn").addEventListener("click", () => this._loadSecurity());
    this.shadowRoot.getElementById("unbanAllBtn").addEventListener("click", () => this._unbanIp(null, true));
    this.shadowRoot.getElementById("copyCmdBtn").addEventListener("click", () => this._copyText(this._installCmd, "copyCmdBtn", "Copy Setup Command"));
    this.shadowRoot.getElementById("genBtn").addEventListener("click", () => this._generate());
    this.shadowRoot.getElementById("openLocalBtn").addEventListener("click", () => this._openLocal());
    this.shadowRoot.getElementById("copyBtn").addEventListener("click", () => this._copyText(this._currentUrl, "copyBtn", "Copy Pairing Link"));
    this.shadowRoot.getElementById("refreshQuotaBtn").addEventListener("click", () => this._loadQuota(true));
    this.shadowRoot.getElementById("agyModelSel").addEventListener("change", (e) => this._setModel(e.target.value));
    this._loadStatus();
    this._loadDevices();
    this._loadSecurity();
    this._loadModels();
  }

  async _loadModels() {
    const sel = this.shadowRoot.getElementById("agyModelSel");
    try {
      const j = await this._hass.callApi("GET", "agy_live/model_info?what=models");
      sel.innerHTML = '<option value="auto">Auto — Gemini 4 Neon, Claude on quota limit</option>';
      (j.models || []).forEach((m) => {
        const o = document.createElement("option");
        o.value = m.id;
        o.textContent = m.name + (/^Orchestrator/.test(m.name) ? " — uses quota faster" : "");
        sel.appendChild(o);
      });
      sel.value = j.pref || "auto";
    } catch (e) {
      this.shadowRoot.getElementById("agyModelInfo").textContent = "Could not load models: " + (e.body?.error || e.message || e);
    }
    this._loadQuota(false);
  }

  async _setModel(model) {
    try {
      const j = await this._hass.callApi("POST", "agy_live/model", { model, clear_fallback: model !== "auto" });
      this._renderModelInfo(j);
    } catch (e) {
      this.shadowRoot.getElementById("agyModelInfo").textContent = "Could not set model: " + (e.body?.error || e.message || e);
    }
  }

  _renderModelInfo(j) {
    const el = this.shadowRoot.getElementById("agyModelInfo");
    if (!j || !j.active) return;
    const until = j.fallback_until ? new Date(j.fallback_until * 1000).toLocaleString() : "";
    el.textContent = j.fallback_active
      ? `⚠ Quota fallback active — using ${j.active_name} until ${until}.`
      : `Active: ${j.active_name}.`;
  }

  async _loadQuota(force) {
    const list = this.shadowRoot.getElementById("quotaList");
    try {
      const j = await this._hass.callApi("GET", "agy_live/model_info?what=usage" + (force ? "&force=1" : ""));
      this._renderModelInfo(j);
      const groups = j.usage?.groups || [];
      if (!groups.length) { list.innerHTML = '<p style="margin:0;">Quota unavailable.</p>'; return; }
      list.innerHTML = groups.map((g) => {
        const rows = (g.buckets || []).map((b) => {
          const isNum = typeof b.remaining === "number";
          const pct = isNum ? Math.round(b.remaining * 100) : null;
          const col = !isNum ? "#64748b" : b.remaining <= 0.02 ? "#f87171" : b.remaining < 0.25 ? "#f59e0b" : "#34d399";
          const reset = b.reset_time ? "resets " + new Date(b.reset_time).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : (isNum ? "not currently applied" : "");
          const label = b.window === "weekly" ? "Weekly" : b.window === "5h" ? "5-hour" : b.window;
          return `<div style="display:grid;grid-template-columns:70px 1fr 48px;gap:10px;align-items:center;font-size:13px;margin:6px 0 2px;">
            <span>${label}</span>
            <div style="height:10px;border-radius:5px;background:rgba(127,127,127,0.2);overflow:hidden;"><div style="height:100%;width:${isNum ? pct : 0}%;background:${col};"></div></div>
            <span style="text-align:right;">${isNum ? pct + "%" : "—"}</span></div>
            <div style="font-size:11px;opacity:0.7;margin-left:80px;">${reset}</div>`;
        }).join("");
        return `<div style="margin-bottom:10px;"><div style="font-weight:600;font-size:14px;">${(g.name || "").replace(/ models$/i, "")}</div>${rows}</div>`;
      }).join("");
    } catch (e) {
      list.innerHTML = `<p style="margin:0;">Quota error: ${e.body?.error || e.message || e}</p>`;
    }
  }

  async _loadSecurity() {
    const list = this.shadowRoot.getElementById("securityList");
    const sub = this.shadowRoot.getElementById("securitySub");
    const clearAllBtn = this.shadowRoot.getElementById("unbanAllBtn");
    try {
      const res = await this._hass.callApi("GET", "agy_live/security");
      const maxAtt = res.max_attempts || 5;
      const winMin = res.window_minutes || 15;
      sub.textContent = `Automatically locks out any IP after ${maxAtt} failed WebSocket or pairing attempts within ${winMin} minutes. Authenticated Home Assistant sessions can always view and remove lockouts here.`;

      const locked = res.locked_ips || [];
      const recent = res.recent_failures || [];
      clearAllBtn.style.display = locked.length || recent.length ? "inline-block" : "none";

      if (!locked.length && !recent.length) {
        list.innerHTML = `<div class="pill"><span class="dot ok"></span><div><div class="pill-label">All clear</div><div class="pill-sub">No locked-out IPs or recent failed auth attempts.</div></div></div>`;
        return;
      }

      const rows = [];
      locked.forEach((item) => {
        const hits = item.blocked_hits ? ` • ${item.blocked_hits} blocked` : "";
        rows.push(`
          <div class="dev-row" style="border:1px solid rgba(239,83,80,0.4);">
            <div>
              <div class="dev-name">🔒 ${this._esc(item.ip)}</div>
              <div class="dev-meta">${this._esc(item.reason)} • ${item.attempts} failed${hits} • Locked: ${this._esc(item.locked_at)} • ${this._esc(item.user_agent || "Unknown client")}</div>
            </div>
            <button class="primary" style="padding:8px 14px;font-size:13px;" data-unban="${this._esc(item.ip)}">Unban</button>
          </div>`);
      });
      recent.forEach((item) => {
        rows.push(`
          <div class="dev-row" style="border:1px solid rgba(255,179,0,0.35);">
            <div>
              <div class="dev-name">⚠️ ${this._esc(item.ip)} (${item.attempts}/${maxAtt} failed)</div>
              <div class="dev-meta">${this._esc(item.reason)} • Last: ${this._esc(item.last_attempt)} • ${this._esc(item.user_agent || "Unknown client")}</div>
            </div>
            <button class="secondary" style="padding:8px 14px;font-size:13px;" data-unban="${this._esc(item.ip)}">Clear</button>
          </div>`);
      });

      list.innerHTML = rows.join("");
      list.querySelectorAll("[data-unban]").forEach((btn) => {
        btn.addEventListener("click", () => this._unbanIp(btn.getAttribute("data-unban"), false, btn));
      });
    } catch (err) {
      list.innerHTML = `<div class="error">Failed to load security status: ${this._esc(err?.message || String(err))}</div>`;
    }
  }

  async _unbanIp(ip, all, btn) {
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Working...";
    }
    try {
      const payload = all ? { all: true } : { ip };
      await this._hass.callApi("POST", "agy_live/security/unban", payload);
      await Promise.all([this._loadSecurity(), this._loadStatus()]);
    } catch (err) {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Unban";
      }
      alert("Failed to update lockout: " + (err?.message || err));
    }
  }

  async _loadDevices() {
    const list = this.shadowRoot.getElementById("devicesList");
    try {
      const res = await this._hass.callApi("GET", "agy_live/devices");
      const devs = res.devices || [];
      if (!devs.length) {
        list.innerHTML = `<p style="margin:0;">No individually paired devices yet. Generate a QR code above to pair a phone or browser.</p>`;
        return;
      }
      list.innerHTML = devs
        .map(
          (d) => `
          <div class="dev-row">
            <div>
              <div class="dev-name">${d.online ? "🟢 " : ""}${this._esc(d.label)}</div>
              <div class="dev-meta">${this._esc(d.user_agent)} • Last seen: ${this._esc(d.last_seen || d.created_at)}</div>
            </div>
            <button class="danger" data-revoke="${this._esc(d.id)}">Revoke</button>
          </div>`
        )
        .join("");
      list.querySelectorAll("[data-revoke]").forEach((btn) => {
        btn.addEventListener("click", () => this._revokeDevice(btn.getAttribute("data-revoke"), btn));
      });
    } catch (err) {
      list.innerHTML = `<div class="error">Failed to load devices: ${this._esc(err?.message || String(err))}</div>`;
    }
  }

  async _revokeDevice(id, btn) {
    btn.disabled = true;
    btn.textContent = "Revoking...";
    try {
      await this._hass.callApi("POST", "agy_live/devices/revoke", { id });
      await this._loadDevices();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "Revoke";
      alert("Failed to revoke device: " + (err?.message || err));
    }
  }

  _esc(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  async _loadStatus() {
    const grid = this.shadowRoot.getElementById("statusGrid");
    const cmdBox = this.shadowRoot.getElementById("installCmdBox");
    const details = this.shadowRoot.getElementById("installDetails");
    try {
      const s = await this._hass.callApi("GET", "agy_live/status");
      this._installCmd = s.install_command || "";
      cmdBox.textContent = this._installCmd || "Configure a bridge token in Settings → Devices & Services → Antigravity Live first.";
      if (!s.bridge_reachable) details.open = true;

      const items = [
        {
          ok: s.gemini_key_ok,
          label: "Gemini API Key",
          sub: s.gemini_key_ok ? "Configured & ready" : "Missing — add in Integration Options or Google Generative AI",
        },
        {
          ok: s.bridge_reachable,
          label: "Local AGY Bridge",
          sub: s.bridge_reachable ? `Connected (${s.bridge_url})` : (s.bridge_error || "Not reachable — run setup command below"),
        },
        {
          ok: s.https_ok,
          label: "HTTPS External URL",
          sub: s.https_ok ? s.external_url : "Not set (HTTPS required for phone mic & camera)",
        },
        {
          ok: s.agents_md_ok,
          warn: !s.agents_md_ok,
          label: "Project Memory (AGENTS.md)",
          sub: s.agents_md_ok ? "Loaded from /config/AGENTS.md" : "Optional — create /config/AGENTS.md for memory",
        },
        ...(s.locked_ip_count > 0
          ? [
              {
                ok: false,
                warn: true,
                label: `IP Lockouts (${s.locked_ip_count})`,
                sub: "Review or unban in Security card below",
              },
            ]
          : []),
      ];
      grid.innerHTML = items
        .map(
          (i) =>
            `<div class="pill"><span class="dot ${i.ok ? "ok" : i.warn ? "warn" : "bad"}"></span><div><div class="pill-label">${i.label}</div><div class="pill-sub">${i.sub}</div></div></div>`
        )
        .join("");
    } catch (err) {
      grid.innerHTML = `<div class="pill"><span class="dot bad"></span><div><div class="pill-label">Health check failed</div><div class="pill-sub">${err?.message || err}</div></div></div>`;
    }
  }

  async _openLocal() {
    const btn = this.shadowRoot.getElementById("openLocalBtn");
    const errEl = this.shadowRoot.getElementById("errEl");
    errEl.textContent = "";
    btn.disabled = true;
    try {
      const label = (this.shadowRoot.getElementById("deviceLabelInput")?.value || "").trim();
      const res = await this._hass.callApi("POST", "agy_live/pair/create", { label });
      const base = res.external_url || window.location.origin;
      const url = `${base}/agy-live?pair=${encodeURIComponent(res.code)}`;
      window.open(url, "_blank", "noopener");
    } catch (err) {
      errEl.textContent = "Failed to open Antigravity Live: " + (err?.message || err);
    } finally {
      btn.disabled = false;
    }
  }

  async _generate() {
    const genBtn = this.shadowRoot.getElementById("genBtn");
    const errEl = this.shadowRoot.getElementById("errEl");
    const pairBox = this.shadowRoot.getElementById("pairBox");
    const qrFrame = this.shadowRoot.getElementById("qrFrame");
    const urlBox = this.shadowRoot.getElementById("urlBox");

    errEl.textContent = "";
    genBtn.disabled = true;
    try {
      const label = (this.shadowRoot.getElementById("deviceLabelInput")?.value || "").trim();
      const res = await this._hass.callApi("POST", "agy_live/pair/create", { label });
      const base = res.external_url || window.location.origin;
      this._currentUrl = `${base}/agy-live?pair=${encodeURIComponent(res.code)}`;
      qrFrame.innerHTML = generateQrSvg(this._currentUrl);
      urlBox.textContent = this._currentUrl;
      pairBox.classList.add("visible");

      this._expiresAt = Date.now() + (res.expires_in || 300) * 1000;
      if (this._countdownTimer) clearInterval(this._countdownTimer);
      this._updateCountdown();
      this._countdownTimer = setInterval(() => this._updateCountdown(), 1000);
    } catch (err) {
      errEl.textContent = "Failed to generate pairing code: " + (err?.message || err);
    } finally {
      genBtn.disabled = false;
    }
  }

  _updateCountdown() {
    const el = this.shadowRoot.getElementById("countdownEl");
    const secs = Math.max(0, Math.floor((this._expiresAt - Date.now()) / 1000));
    if (secs <= 0) {
      el.textContent = "Pairing code expired — click Generate to create a new one.";
      clearInterval(this._countdownTimer);
      this._countdownTimer = null;
      return;
    }
    const m = Math.floor(secs / 60);
    const s = String(secs % 60).padStart(2, "0");
    el.textContent = `Single-use code — expires in ${m}:${s} (or immediately after one device claims it)`;
  }

  async _copyText(text, btnId, defaultLabel) {
    const btn = this.shadowRoot.getElementById(btnId);
    let copied = false;
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        copied = true;
      } catch {
        copied = false;
      }
    }
    if (!copied) {
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        ta.setSelectionRange(0, ta.value.length);
        copied = document.execCommand("copy");
        document.body.removeChild(ta);
      } catch {
        copied = false;
      }
    }
    btn.textContent = copied ? "Copied!" : "Copy failed";
    setTimeout(() => { btn.textContent = defaultLabel; }, 1800);
  }
}

customElements.define("agy-live-panel", AgyLivePanel);
