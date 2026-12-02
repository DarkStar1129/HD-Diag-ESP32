/**
 * ============================================================================
 * File     : web_src/js/01-core-auth.js (first part of main.js - see build_web_ui.py)
 * Project  : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright: (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License  : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version  : @@FW_VERSION@@ (Build #@@FW_BUILD@@) - injected from src/config.h by build_web_ui.py
 * ============================================================================
 */

// ----------------------------------------------------------------------------
// Login + session token (see src/core/web_auth.h). Every same-origin request
// carries the token in the X-Auth-Token header; a 401 opens the login dialog
// and the request is retried once the user has logged in. The password is the
// device password printed on the USB serial console at boot, unless an admin
// password was set in Settings.
// NOTE: the same block is duplicated in web_src/safeboot.html - keep both in sync.
// ----------------------------------------------------------------------------
const hdAuth = {
  token: (() => { try { return sessionStorage.getItem('hdAuthToken') || ''; } catch (e) { return ''; } })(),
  pending: null,
  onLogin: [],
  setToken(t) {
    this.token = t || '';
    try { if (t) sessionStorage.setItem('hdAuthToken', t); else sessionStorage.removeItem('hdAuthToken'); } catch (e) {}
  },
  // Resolves once the user has logged in (one dialog shared by every request that got a 401).
  login() {
    if (!this.pending) {
      this.pending = new Promise(resolve => hdShowLoginDialog(resolve)).then(() => {
        this.pending = null;
        this.onLogin.forEach(fn => { try { fn(); } catch (e) {} });
      });
    }
    return this.pending;
  }
};
const hdNativeFetch = window.fetch.bind(window);
window.fetch = async function (input, init) {
  const url = typeof input === 'string' ? input : ((input && input.url) || '');
  const sameOrigin = url.startsWith('/') && !url.startsWith('//');
  if (!sameOrigin || url.startsWith('/api/login')) return hdNativeFetch(input, init);
  const opts = Object.assign({}, init || {});
  const noPrompt = !!opts.hdNoAuthPrompt;   // caller handles 401 itself
  delete opts.hdNoAuthPrompt;
  let sentToken = '';
  const send = () => {
    const headers = new Headers(opts.headers || {});
    sentToken = hdAuth.token;
    if (sentToken) headers.set('X-Auth-Token', sentToken);
    return hdNativeFetch(input, Object.assign({}, opts, { headers }));
  };
  const resp = await send();
  if (resp.status !== 401 || noPrompt) return resp;
  if (hdAuth.token === sentToken) hdAuth.setToken('');   // don't drop a token from a login that happened meanwhile
  await hdAuth.login();
  return send();
};
function hdShowLoginDialog(onSuccess) {
  let ov = document.getElementById('hd-login-overlay');
  if (ov) ov.remove();
  ov = document.createElement('div');
  ov.id = 'hd-login-overlay';
  ov.setAttribute('style', 'position:fixed;inset:0;z-index:100000;display:flex;align-items:center;justify-content:center;' +
    'padding:16px;background:rgba(8,10,14,0.94);color:#e8edf2;font-family:inherit');
  ov.innerHTML =
    '<form id="hd-login-form" style="width:100%;max-width:340px;display:flex;flex-direction:column;gap:12px;' +
      'background:#151a21;border:1px solid rgba(255,255,255,0.12);border-radius:12px;padding:22px">' +
      '<div style="font-weight:700;font-size:18px">HD-Diag-ESP32 login</div>' +
      '<div style="opacity:0.8;font-size:13px;line-height:1.45">Enter the admin password. By default this is the ' +
        'device password printed on the USB serial console at every boot (the same as the Wi-Fi AP password).</div>' +
      '<input id="hd-login-pass" type="password" autocomplete="current-password" required ' +
        'style="padding:10px 12px;border-radius:8px;border:1px solid rgba(255,255,255,0.2);background:#0d1117;color:#e8edf2;font-size:15px">' +
      '<div id="hd-login-err" style="color:#ff6b6b;font-size:13px;min-height:1em"></div>' +
      '<button type="submit" style="padding:10px;border:0;border-radius:8px;background:#ff8a00;color:#111;font-weight:700;font-size:15px;cursor:pointer">Log in</button>' +
    '</form>';
  document.body.appendChild(ov);
  const pass = document.getElementById('hd-login-pass');
  const err = document.getElementById('hd-login-err');
  pass.focus();
  document.getElementById('hd-login-form').onsubmit = (e) => {
    e.preventDefault();
    err.textContent = '';
    hdNativeFetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: 'password=' + encodeURIComponent(pass.value)
    })
      .then(r => r.json().catch(() => ({})).then(j => ({ status: r.status, j })))
      .then(({ status, j }) => {
        if (j && j.ok && j.token) { hdAuth.setToken(j.token); ov.remove(); onSuccess(); return; }
        err.textContent = status === 429 ? 'Too many attempts - wait 30 seconds and try again.' : 'Wrong password.';
        pass.select();
      })
      .catch(() => { err.textContent = 'Device not reachable - check the Wi-Fi connection.'; });
  };
}
hdAuth.onLogin.push(() => { if (typeof initTelemetryWebSocket === 'function') initTelemetryWebSocket(); });

// Firmware identity: injected from src/config.h at build time, refreshed at runtime from /api/status.
let fwVersion = '@@FW_VERSION@@';
let fwBuild = '@@FW_BUILD@@';
function applyFwIdentity() {
  const fwStr = `${fwVersion} (Build #${fwBuild})`;
  const setTextById = (elementId, textValue) => { const element = document.getElementById(elementId); if (element) element.textContent = textValue; };
  setTextById('st-fw-badge', `FW: ${fwStr}`);
  setTextById('st-card-fw', `Build: ${fwStr}`);
  setTextById('bottom-version-tag', `v${fwVersion} build ${fwBuild}`);
}

// HD modules on the bus (9 Modules): SCM 0x7D0 (reply 0x7D8), 0x7E0..0x7E3,
// 0x7E5 and 0x7E7 (replies request+8) and 0x7F1/0x7F2.
// Display order (modules list, Display All, and canonical Search/Scan DTC ordering): ECM ABS BCM SCM SPDO RAD LHC RHC EHCU.
const ALL_HD_MODULES = [
  { id: 0x7E0, idHex: '0x7E0', acronym: 'ECM', descText: 'ECM (Engine Control Module)', isPrimary: true, responseId: '0x7E8' },
  { id: 0x7E1, idHex: '0x7E1', acronym: 'ABS', descText: 'ABS (Anti-lock Braking System)', isPrimary: true, responseId: '0x7E9' },
  { id: 0x7E2, idHex: '0x7E2', acronym: 'BCM', descText: 'BCM (Body Control Module)', isPrimary: true, responseId: '0x7EA' },
  { id: 0x7D0, idHex: '0x7D0', acronym: 'SCM', descText: 'SCM (Security Control Module)', isPrimary: true, responseId: '0x7D8' },
  { id: 0x7F2, idHex: '0x7F2', acronym: 'SPDO', descText: 'SPDO (Speedometer Module)', isPrimary: true, responseId: '0x7FA' },
  { id: 0x7F1, idHex: '0x7F1', acronym: 'RAD', descText: 'RAD (Radio / Infotainment Module)', isPrimary: true, responseId: '0x7F9' },
  { id: 0x7E3, idHex: '0x7E3', acronym: 'LHC', descText: 'LHC (Left Hand Controls)', isPrimary: true, responseId: '0x7EB' },
  { id: 0x7E5, idHex: '0x7E5', acronym: 'RHC', descText: 'RHC (Right Hand Controls)', isPrimary: true, responseId: '0x7ED' },
  { id: 0x7E7, idHex: '0x7E7', acronym: 'EHCU', descText: 'EHCU (Electro-Hydraulic Control Unit)', isPrimary: true, responseId: '0x7EF' }
];

// Re-orders a list of found modules (from /api/uds/search_modules) to match the canonical
// ALL_HD_MODULES order above, dropping nothing except modules that simply weren't found.
// Any module id the backend returns that isn't in ALL_HD_MODULES is kept, appended at the end.
function orderModulesCanonical(modules) {
  if (!Array.isArray(modules)) return modules;
  const hexOf = moduleEntry => (moduleEntry.idHex || moduleEntry.id_hex || ('0x' + Number(moduleEntry.id).toString(16).toUpperCase())).toUpperCase();
  const moduleByHex = {};
  modules.forEach(moduleEntry => { moduleByHex[hexOf(moduleEntry)] = moduleEntry; });
  const orderedModules = [];
  ALL_HD_MODULES.forEach(referenceModule => {
    const referenceHex = referenceModule.idHex.toUpperCase();
    if (moduleByHex[referenceHex]) { orderedModules.push(moduleByHex[referenceHex]); delete moduleByHex[referenceHex]; }
  });
  modules.forEach(moduleEntry => { if (moduleByHex[hexOf(moduleEntry)]) orderedModules.push(moduleEntry); });
  return orderedModules;
}

// Active State
let currentActiveModule = null;
let currentActiveOperation = null;
let currentWifiMode = 'STA';
let currentWifiRssi = -48;
let lastKnownDtcCount = -1; // -1: unread, 0: clean, >0: count
let moduleDtcCounts = {};   // Map of idHex -> number | 'scanning'
let moduleSelectPromise = null;
let isDiagOperationRunning = false;
let isReadingEcuInfo = false;
let ecuInfoRunId = 0;
let scanAllDtcRunId = 0;

// WebSocket & ECM (0x7E0) / ABS (0x7E1) / BCM (0x7E2) DID 0x0200 Live Stream State
let telemetryWs = null;
let ecmStreamActive = false;
let ecmStreamPollTimer = null;
let ecmStopPending = null;   // Promise of an in-flight HTTP stop request (ordering guard)
let ecmStartSeq = 0;         // Invalidates a delayed start if the user navigates away meanwhile
let ecmStreamFrameCount = 0;
let absStreamFrameCount = 0;
let bcmStreamFrameCount = 0;
let latestEcm0200Data = null;
let latestAbs0200Data = null;
let latestBcm0200Data = null;

function sleepMs(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

// ----------------------------------------------------------------------------
// Utilities: Clean ASCII Strings & Hex Fallback
// ----------------------------------------------------------------------------
function cleanAscii(str) {
  if (!str) return 'N/A';
  // Cut trailing dots '....', spaces, nulls, and non-printable chars
  let cleaned = str.replace(/[\x00-\x1F\x7F-\xFF]+$/g, '');
  cleaned = cleaned.replace(/\.+$/g, '').trim();
  
  if (cleaned.length === 0) return 'N/A';
  return cleaned;
}

