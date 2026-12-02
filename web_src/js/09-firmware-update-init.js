// web_src/js/09-firmware-update-init.js - one part of the web UI script. build_web_ui.py joins web_src/js/*.js in name order
// into main.js (one shared global scope, same as a single file), so order matters.
// ----------------------------------------------------------------------------
// Seamless firmware update (Tasmota-style handoff)
// ----------------------------------------------------------------------------
// The main app runs from ota_0 and cannot erase/write the slot it is executing
// from, and a 4 MB flash has no room to stage a 2.8 MB copy. So instead of
// flashing here, we keep the chosen .bin in browser memory, reboot the device
// into Safe Boot (the recovery firmware in the factory partition, which CAN
// erase+write ota_0), wait for it to rejoin the SAME Wi-Fi at the SAME IP, then
// POST the file straight to Safe Boot's /update. One file pick, one upload,
// automatic reboot into the new app - the Safe Boot step is hidden from the user.
function promptFirmwareUpdate() {
  let inp = document.getElementById('hd-fw-file');
  if (!inp) {
    inp = document.createElement('input');
    inp.type = 'file'; inp.accept = '.bin,application/octet-stream'; inp.id = 'hd-fw-file';
    inp.style.display = 'none';
    inp.addEventListener('change', () => {
      const f = inp.files && inp.files[0];
      inp.value = '';                 // reset so the same file can be re-picked later
      if (f) confirmFirmwareUpdate(f);
    });
    document.body.appendChild(inp);
  }
  inp.click();
}

async function confirmFirmwareUpdate(file) {
  const mb = (file.size / 1048576).toFixed(2);
  const safeName = String(file.name).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const html =
    '<div class="confirm-modal-centered">' +
      'Flash <span class="confirm-fw-name">"' + safeName + '"</span> (' + mb + ' MB) as the new main firmware?<br><br>' +
      'The device restarts into the Safe Boot updater,<br>' +
      'writes the firmware, then reboots into the app automatically.<br><br>' +
      'Keep this page open and stay on the same Wi-Fi until it finishes.' +
    '</div>';
  const ok = await hdConfirm(html, 'Update firmware', true);
  if (ok) runFirmwareHandoff(file);
}

function hdFwOverlay() {
  if (!document.getElementById('hd-spin-kf')) {
    const st = document.createElement('style'); st.id = 'hd-spin-kf';
    st.textContent = '@keyframes hd-spin{to{transform:rotate(360deg)}}'; document.head.appendChild(st);
  }
  let ov = document.getElementById('hd-fw-overlay');
  if (!ov) { ov = document.createElement('div'); ov.id = 'hd-fw-overlay'; document.body.appendChild(ov); }
  ov.setAttribute('style', 'position:fixed;inset:0;z-index:99999;display:flex;flex-direction:column;' +
    'align-items:center;justify-content:center;gap:16px;text-align:center;padding:24px;' +
    'background:rgba(8,10,14,0.92);color:#e8edf2;font-size:15px;backdrop-filter:blur(2px)');
  ov.innerHTML =
    '<div style="width:46px;height:46px;border:4px solid rgba(255,255,255,0.18);' +
      'border-top-color:#ff8a00;border-radius:50%;animation:hd-spin 0.9s linear infinite"></div>' +
    '<div id="hd-fw-stage" style="font-weight:700;font-size:17px">Starting updater…</div>' +
    '<div id="hd-fw-sub" style="opacity:0.85;max-width:380px;line-height:1.4"></div>' +
    '<div style="width:300px;max-width:80vw;height:10px;border-radius:6px;background:rgba(255,255,255,0.12);overflow:hidden">' +
      '<div id="hd-fw-bar" style="height:100%;width:0%;background:#ff8a00;transition:width 0.2s"></div>' +
    '</div>' +
    '<div id="hd-fw-pct" style="opacity:0.7;font-size:12px"></div>';
  const set = (id, prop, val) => { const e = document.getElementById(id); if (e) e[prop] = val; };
  return {
    stage: (t) => set('hd-fw-stage', 'textContent', t),
    sub:   (t) => set('hd-fw-sub', 'textContent', t || ''),
    bar:   (p) => { const b = document.getElementById('hd-fw-bar'); const x = document.getElementById('hd-fw-pct');
                    if (b) b.style.width = p + '%'; if (x) x.textContent = p > 0 ? (p + '%') : ''; },
    error: (msg) => {
      ov.innerHTML =
        '<div style="font-weight:700;font-size:17px;color:#ff6b6b">Update failed</div>' +
        '<div style="opacity:0.9;max-width:400px;line-height:1.45">' + spcEsc(msg) + '</div>' +
        '<button id="hd-fw-close" class="btn btn-secondary">Close</button>';
      const b = document.getElementById('hd-fw-close'); if (b) b.onclick = () => ov.remove();
    }
  };
}

function runFirmwareHandoff(file) {
  const ui = hdFwOverlay();
  const origin = location.origin;

  // 1) Ask the main app to reboot into Safe Boot (sets sb_flag + restarts).
  ui.stage('Restarting into the updater…');
  ui.sub('The device is rebooting into Safe Boot. Keep this page open.');
  fetch('/api/system/safeboot', { method: 'POST' }).catch(() => {});

  // 2) Poll for Safe Boot. Only Safe Boot serves /api/safeboot/info, so a 200
  //    there means the updater is up at the same origin and ready to receive.
  let waitTries = 0;
  const WAIT_MAX = 60;                 // ~3 s initial + 60 x 1.2 s ≈ up to ~75 s
  setTimeout(pollUpdater, 3000);
  function pollUpdater() {
    ui.stage('Waiting for the updater…');
    ui.sub('Safe Boot is starting (this takes ~10–20 s).');
    // A 401 here opens the login dialog (the updater has its own sessions) and is retried after login.
    fetch('/api/safeboot/info', { cache: 'no-store' })
      .then(r => { if (r && r.ok) { uploadToUpdater(); } else { throw 0; } })
      .catch(() => {
        if (++waitTries >= WAIT_MAX) {
          ui.error('The Safe Boot updater did not answer at ' + origin + ' in time. It may have joined a ' +
            'different IP address on the network. Open the Safe Boot page directly and upload the file there.');
        } else {
          setTimeout(pollUpdater, 1200);
        }
      });
  }

  // 3) Upload the held .bin straight to Safe Boot's /update (field name 'update').
  function uploadToUpdater() {
    ui.stage('Uploading firmware…');
    ui.sub(file.name);
    ui.bar(0);
    const fd = new FormData();
    fd.append('update', file);
    const xhr = new XMLHttpRequest();
    let uploadComplete = false;
    xhr.open('POST', '/update', true);
    if (hdAuth.token) xhr.setRequestHeader('X-Auth-Token', hdAuth.token);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) ui.bar(Math.round((e.loaded / e.total) * 100)); };
    xhr.upload.onload = () => {
      uploadComplete = true; ui.bar(100);
      ui.stage('Finishing…'); ui.sub('Image sent — the updater is writing it to flash.');
    };
    xhr.onload = () => {
      if (xhr.status === 200) { afterUpload(); return; }
      if (xhr.status === 401) { hdAuth.setToken(''); hdAuth.login().then(uploadToUpdater); return; }
      let reason = '';
      try { reason = (JSON.parse(xhr.responseText) || {}).error || ''; } catch (e) {}
      // 413 (or a non-JSON body) almost always means a reverse proxy in front of the device
      // rejected the upload before it reached the updater - raise its max body size.
      const proxyHint = (xhr.status === 413 || (xhr.status >= 400 && !reason))
        ? ' This looks like a reverse proxy blocking the upload — raise its upload size limit (nginx: client_max_body_size 16m; and proxy_read_timeout 300s).'
        : '';
      ui.error('The updater rejected the firmware (HTTP ' + (xhr.status || '?') + (reason ? ', ' + reason : '') + ').' +
        proxyHint + ' The old firmware is unchanged — the device will return to the app.');
    };
    xhr.onerror = () => {
      // Whole image already sent => the device is flashing+rebooting and dropped the socket: treat as success.
      if (uploadComplete) { afterUpload(); return; }
      ui.error('Network error during upload before the image finished sending. Move closer to the Wi-Fi ' +
        'access point and try again — the old firmware is unchanged.');
    };
    xhr.send(fd);
  }

  // 4) Safe Boot writes ota_0 and reboots into the new app. Wait for the app to
  //    answer /api/status again at the same origin, then reload into it.
  let flashing = false;
  function afterUpload() {
    if (flashing) return; flashing = true;
    ui.stage('Flashing & rebooting…');
    ui.sub('The updater is writing the firmware and restarting into the app. This takes ~15–25 s.');
    ui.bar(100);
    let tries = 0;
    setTimeout(waitForApp, 6000);
    function waitForApp() {
      // 401 also means the app is back (sessions do not survive a reboot) - reload and log in there.
      fetch('/api/status', { cache: 'no-store', hdNoAuthPrompt: true })
        .then(r => { if (r && (r.ok || r.status === 401)) { location.reload(); } else { throw 0; } })
        .catch(() => { if (++tries >= 50) { location.reload(); } else { setTimeout(waitForApp, 1500); } });
    }
  }
}

// ----------------------------------------------------------------------------
// Poll Status & Init
// ----------------------------------------------------------------------------
function pollStatus() {
  if (isDiagOperationRunning || isReadingEcuInfo || ecmStreamActive) return;
  fetch('/api/status')
    .then(response => response.json())
    .then(data => applyStatusTelemetry(data))
    .catch(() => {});
}

window.addEventListener('beforeunload', () => {
  if (currentActiveOperation === 'outputs') {
    cleanupModuleOutputs(false);
  }
});

window.addEventListener('DOMContentLoaded', () => {
  fetch('/api/uds/module/exit', { method: 'POST' }).catch(() => {});
  setTopScanModeActive('search');

  applyFwIdentity();

  initTelemetryWebSocket();
  pollStatus();
  setInterval(pollStatus, 5000);
  canLogFlagRefresh();    // sync the CAN traffic log checkbox per the saved NVS flag (default OFF)
  devTestFlagRefresh();   // sync the developer test checkbox per the saved NVS flag (default OFF)
});

