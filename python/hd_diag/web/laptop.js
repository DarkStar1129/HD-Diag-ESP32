// SPDX-License-Identifier: GPL-3.0-or-later
// Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
// Added by `hd-diag web` after the firmware's own main.js: the firmware web UI served from a computer.
//  - Security functions (anti-theft PIN, key fobs, TPMS sensor IDs, pairing, VIN and identity writes) answer
//    403 {"error":"disclaimer_required"} until the disclaimer is accepted for this login; the request is then
//    sent again.
//  - Settings that only exist on the ESP32 (Wi-Fi, firmware update, safe boot, reboot) are hidden.
(function () {
  'use strict';
  let pending = null;

  function showDisclaimer(text) {
    return new Promise(resolve => {
      const old = document.getElementById('hd-disclaimer-overlay');
      if (old) old.remove();
      const ov = document.createElement('div');
      ov.id = 'hd-disclaimer-overlay';
      ov.setAttribute('role', 'dialog');
      ov.setAttribute('aria-modal', 'true');
      ov.setAttribute('style', 'position:fixed;inset:0;z-index:100001;display:flex;align-items:center;' +
        'justify-content:center;padding:16px;background:rgba(8,10,14,0.94);color:#e8edf2;font-family:inherit');
      const box = document.createElement('div');
      box.setAttribute('style', 'width:100%;max-width:420px;display:flex;flex-direction:column;gap:14px;' +
        'background:#151a21;border:1px solid #ff8a00;border-radius:12px;padding:22px');
      const title = document.createElement('div');
      title.setAttribute('style', 'font-weight:700;font-size:18px;color:#ff8a00');
      title.textContent = 'Security functions';
      const body = document.createElement('div');
      body.id = 'hd-disclaimer-text';
      body.setAttribute('style', 'font-size:14px;line-height:1.5');
      body.textContent = text;
      const row = document.createElement('div');
      row.setAttribute('style', 'display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap');
      const btn = (label, primary) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = label;
        b.setAttribute('style', 'padding:10px 16px;border-radius:8px;font-weight:700;font-size:15px;cursor:pointer;' +
          (primary ? 'border:0;background:#ff8a00;color:#111' : 'border:1px solid rgba(255,255,255,0.25);background:transparent;color:#e8edf2'));
        return b;
      };
      const decline = btn('Decline', false);
      const accept = btn('Accept', true);
      accept.id = 'hd-disclaimer-accept';
      decline.id = 'hd-disclaimer-decline';
      decline.onclick = () => { ov.remove(); resolve(false); };
      accept.onclick = () => { ov.remove(); resolve(true); };
      row.append(decline, accept);
      box.append(title, body, row);
      ov.appendChild(box);
      document.body.appendChild(ov);
      accept.focus();
    });
  }

  const authFetch = window.fetch;     // main.js's wrapper (adds the login token)
  window.fetch = async function (input, init) {
    const resp = await authFetch(input, init);
    if (resp.status !== 403) return resp;
    let body = null;
    try { body = await resp.clone().json(); } catch (e) { return resp; }
    if (!body || body.error !== 'disclaimer_required') return resp;
    if (!pending) {
      pending = showDisclaimer(body.msg || '').then(async ok => {
        if (ok) {
          const r = await authFetch('/api/laptop/disclaimer', { method: 'POST', cache: 'no-store' });
          ok = r.ok;
        }
        return ok;
      }).finally(() => { pending = null; });
    }
    const accepted = await pending;
    return accepted ? authFetch(input, init) : resp;
  };

  // ESP32-only settings (Wi-Fi, admin password, pins, firmware update, reboot, safe boot, factory reset): nothing
  // to configure on a computer - hidden. The header says where the page comes from.
  function hide(el) { if (el) el.style.display = 'none'; }
  function adaptPage() {
    hide(document.getElementById('settings-form'));
    document.querySelectorAll('.system-maintenance-section, [onclick="promptFirmwareUpdate()"], ' +
      'button[form="settings-form"]').forEach(hide);
    document.querySelectorAll('#settings-form ~ hr.modal-divider').forEach((el, i) => { if (i === 0) hide(el); });
    const brand = document.querySelector('#app-header-info .brand-esp');
    if (brand) brand.textContent = 'Diag (laptop)';
    const mode = document.getElementById('bottom-wifi-mode-text');
    if (mode) mode.textContent = 'hd-diag';
    hide(document.getElementById('bottom-wifi-signal-text'));
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', adaptPage);
  else adaptPage();
  // main.js rewrites the Wi-Fi pill from /api/status; keep it saying where the page is served from.
  const pill = document.getElementById('bottom-wifi-pill');
  if (pill && window.MutationObserver) {
    new MutationObserver(() => {
      const mode = document.getElementById('bottom-wifi-mode-text');
      if (mode && mode.textContent !== 'hd-diag') mode.textContent = 'hd-diag';
    }).observe(pill, { subtree: true, childList: true, characterData: true });
  }
})();
