// web_src/js/08-status-settings-security.js - one part of the web UI script. build_web_ui.py joins web_src/js/*.js in name order
// into main.js (one shared global scope, same as a single file), so order matters.
// ----------------------------------------------------------------------------
// ESP32 System Status Modal (Upper-Right Button near Settings)
// ----------------------------------------------------------------------------
function openStatusModal() {
  const modal = document.getElementById('modal-status');
  if (modal) modal.classList.add('show');
  refreshStatusModal();
}

function closeStatusModal() {
  const modal = document.getElementById('modal-status');
  if (modal) modal.classList.remove('show');
}

function applyStatusTelemetry(statusData) {
  if (!statusData) return;
  currentWifiMode = statusData.wifi_mode || 'STA';
  currentWifiRssi = statusData.rssi !== undefined ? statusData.rssi : -48;

  const bottomWifiModeText = document.getElementById('bottom-wifi-mode-text');
  const bottomWifiSignalText = document.getElementById('bottom-wifi-signal-text');
  if (bottomWifiModeText) bottomWifiModeText.textContent = currentWifiMode === 'STA' ? 'STA' : 'AP';
  if (bottomWifiSignalText) bottomWifiSignalText.textContent = currentWifiMode === 'STA' ? `${currentWifiRssi} dBm` : 'Open';

  const stIp = document.getElementById('st-ip');
  if (stIp && statusData.ip) stIp.textContent = statusData.ip;

  const stSsid = document.getElementById('st-ssid');
  if (stSsid && statusData.wifi_ssid) stSsid.textContent = statusData.wifi_ssid;

  const stWifiMode = document.getElementById('st-wifi-mode');
  if (stWifiMode) {
    const modeLabel = currentWifiMode === 'AP' ? 'Access Point (Open)' : `Station (STA) · ${currentWifiRssi} dBm`;
    stWifiMode.textContent = modeLabel;
  }

  const heapBytes = statusData.free_heap !== undefined ? statusData.free_heap : statusData.heap;
  const stHeap = document.getElementById('st-heap');
  if (stHeap && heapBytes !== undefined) {
    stHeap.textContent = `${(heapBytes / 1024).toFixed(1)} KB Free`;
  }

  const stCpu = document.getElementById('st-cpu');
  if (stCpu && statusData.cpu_mhz) stCpu.textContent = `${statusData.cpu_mhz} MHz`;

  const stUptime = document.getElementById('st-uptime');
  if (stUptime && statusData.uptime !== undefined) stUptime.textContent = statusData.uptime;

  const stMac = document.getElementById('st-mac');
  if (stMac && statusData.mac) stMac.textContent = `MAC: ${statusData.mac}`;

  const stFlash = document.getElementById('st-flash');
  if (stFlash && statusData.flash) {
    const flashKb = Math.round(statusData.flash / 1024);
    const flashMb = (statusData.flash / (1024 * 1024)).toFixed(0);
    stFlash.textContent = `${flashKb} KB (${flashMb} MB)`;
  }

  if (statusData.sketch_size && statusData.ota_slot_size) {
    const usedMb = (statusData.sketch_size / (1024 * 1024)).toFixed(2);
    const slotMb = (statusData.ota_slot_size / (1024 * 1024)).toFixed(2);
    const usagePercent = ((statusData.sketch_size / statusData.ota_slot_size) * 100).toFixed(1);
    const usageText = `${usagePercent}% (${usedMb} / ${slotMb} MB)`;
    const stAppPct = document.getElementById('st-app-pct');
    const stAppBadge = document.getElementById('st-app-badge');
    if (stAppPct) stAppPct.textContent = usageText;
    if (stAppBadge) stAppBadge.textContent = `App Flash: ${usageText}`;
  }

  const stCanBaud = document.getElementById('st-can-baud');
  if (stCanBaud) {
    const kbps = statusData.can_bitrate || 500;
    const busSt = statusData.bus_state || 'RUNNING';
    stCanBaud.textContent = `${kbps} kbps · ${busSt}`;
  }

  const stCanCounters = document.getElementById('st-can-counters');
  if (stCanCounters) {
    stCanCounters.innerHTML = `RX: <strong>${statusData.can_rx || 0}</strong> &middot; TX: <strong>${statusData.can_tx || 0}</strong> &middot; Err: <strong>${statusData.can_err || 0}</strong>`;
  }

  const stUdsCounters = document.getElementById('st-uds-counters');
  if (stUdsCounters) {
    stUdsCounters.textContent = `UDS Q/R: ${statusData.uds_queries || 0} / ${statusData.uds_replies || 0} · Filter: 0x7C0-0x7FF`;
  }

  const stNodeBadge = document.getElementById('st-node-badge');
  if (stNodeBadge && statusData.node_name) stNodeBadge.textContent = statusData.node_name;

  const stNvsSsid = document.getElementById('st-nvs-ssid');
  if (stNvsSsid && (statusData.nvs_ssid || statusData.wifi_ssid)) stNvsSsid.textContent = statusData.nvs_ssid || statusData.wifi_ssid;

  // CAN transceiver chip type & hardware pinout overview (Status modal)
  const isPlainChip = statusData.can_chip === 'plain';
  const stCanChip = document.getElementById('st-can-chip');
  if (stCanChip && statusData.can_chip) stCanChip.textContent = isPlainChip ? 'Plain (TX/RX only)' : 'TJA1043';

  const stCanTxRx = document.getElementById('st-can-tx-rx');
  if (stCanTxRx && statusData.can_tx_pin !== undefined && statusData.can_rx_pin !== undefined) {
    stCanTxRx.textContent = `GPIO ${statusData.can_tx_pin} / GPIO ${statusData.can_rx_pin}`;
  }

  const stTjaStbEnRow = document.getElementById('st-tja-stb-en-row');
  const stTjaStbEn = document.getElementById('st-tja-stb-en');
  if (stTjaStbEn && statusData.tja_stb_pin !== undefined && statusData.tja_en_pin !== undefined) {
    stTjaStbEn.textContent = `GPIO ${statusData.tja_stb_pin} / GPIO ${statusData.tja_en_pin}`;
  }
  // STB/EN control only exists on the TJA1043 - hide the row entirely in plain mode.
  if (stTjaStbEnRow) stTjaStbEnRow.style.display = isPlainChip ? 'none' : '';

  const stTjaErrLedRow = document.getElementById('st-tja-err-led-row');
  const stTjaErrLedLbl = document.getElementById('st-tja-err-led-lbl');
  const stTjaErrLed = document.getElementById('st-tja-err-led');
  if (statusData.can_chip) {
    if (isPlainChip) {
      // No ERR fault pin in plain mode - relabel the row to show only the activity LED pin.
      if (stTjaErrLedLbl) stTjaErrLedLbl.textContent = 'CAN Activity LED:';
      if (stTjaErrLed && statusData.tja_led_pin !== undefined) stTjaErrLed.textContent = `GPIO ${statusData.tja_led_pin}`;
    } else {
      if (stTjaErrLedLbl) stTjaErrLedLbl.textContent = 'TJA1043 ERR / LED:';
      if (stTjaErrLed && statusData.tja_err_pin !== undefined && statusData.tja_led_pin !== undefined) {
        stTjaErrLed.textContent = `GPIO ${statusData.tja_err_pin} / GPIO ${statusData.tja_led_pin}`;
      }
    }
  }
  if (stTjaErrLedRow) stTjaErrLedRow.style.display = '';

  if (statusData.fw_version && statusData.fw_build) {
    fwVersion = String(statusData.fw_version);
    fwBuild = String(statusData.fw_build);
    applyFwIdentity();
  }
}

function refreshStatusModal() {
  fetch('/api/status')
    .then(response => response.json())
    .then(data => applyStatusTelemetry(data))
    .catch(() => {});
}

// ----------------------------------------------------------------------------
// Themed Confirmation Dialog (in-app replacement for native browser
// confirm()/alert() popups, used before warning/acknowledge-gated functions
// such as ABS bleeding). Returns a Promise<boolean> resolved true/false.
// ----------------------------------------------------------------------------
let _hdConfirmResolve = null;
function hdConfirm(message, title, isHtml) {
  return new Promise((resolve) => {
    _hdConfirmResolve = resolve;
    const titleEl = document.getElementById('confirm-modal-title');
    const msgEl = document.getElementById('confirm-modal-message');
    if (titleEl) titleEl.textContent = title || 'Confirm';
    if (msgEl) {
      if (isHtml) {
        msgEl.innerHTML = message || '';
      } else {
        msgEl.textContent = message || '';
      }
    }
    const modal = document.getElementById('modal-confirm');
    if (modal) modal.classList.add('show');
  });
}
function hdConfirmResolve(result) {
  const modal = document.getElementById('modal-confirm');
  if (modal) modal.classList.remove('show');
  const resolver = _hdConfirmResolve;
  _hdConfirmResolve = null;
  if (resolver) resolver(result);
}

// Single-button acknowledge popup, used to report the result of a special-function operation. `ok` tints the
// title (green on success, red on failure). Returns a Promise resolved when the user presses OK / closes it.
let _hdAlertResolve = null;
function hdAlert(message, ok, title) {
  return new Promise((resolve) => {
    _hdAlertResolve = resolve;
    const titleEl = document.getElementById('alert-modal-title');
    const msgEl = document.getElementById('alert-modal-message');
    if (titleEl) { titleEl.textContent = title || (ok === false ? 'Operation failed' : 'Operation complete'); titleEl.style.color = ok === false ? 'var(--red, #ef4444)' : 'var(--green, #22c55e)'; }
    if (msgEl) msgEl.textContent = message || '';
    const modal = document.getElementById('modal-alert');
    if (modal) modal.classList.add('show');
  });
}
function hdAlertResolve() {
  const modal = document.getElementById('modal-alert');
  if (modal) modal.classList.remove('show');
  const resolver = _hdAlertResolve;
  _hdAlertResolve = null;
  if (resolver) resolver();
}

// Busy/waiting popup (no buttons, not dismissible) - shown while a confirmed action's UDS commands are
// actually running, between the "place FOB" / confirm popup and the result popup, so the operator sees the
// same kind of popup feedback the whole way through instead of an inline status line going quiet mid-flow.
// Always pair with hdWaitClose() once the operation's response comes back (success or failure).
function hdWait(message, title) {
  const titleEl = document.getElementById('wait-modal-title');
  const msgEl = document.getElementById('wait-modal-message');
  if (titleEl) titleEl.textContent = title || 'Please wait';
  if (msgEl) msgEl.textContent = message || 'Working...';
  const modal = document.getElementById('modal-wait');
  if (modal) modal.classList.add('show');
}
function hdWaitClose() {
  const modal = document.getElementById('modal-wait');
  if (modal) modal.classList.remove('show');
}

// ----------------------------------------------------------------------------
// Settings & Maintenance
// ----------------------------------------------------------------------------
function handleCanChipTypeChange() {
  const chipSelect = document.getElementById('cfg-can-chip');
  const tjaPinsSection = document.getElementById('cfg-tja-pins-section');
  if (!chipSelect || !tjaPinsSection) return;
  // STB/EN/ERR control lines only exist on the TJA1043 - hide them entirely for a plain transceiver.
  tjaPinsSection.style.display = (chipSelect.value === 'plain') ? 'none' : '';
}

function openSettingsModal() {
  document.getElementById('modal-settings').classList.add('show');
  fetch('/api/config')
    .then(response => response.json())
    .then(cfg => {
      const setVal = (id, value) => {
        const el = document.getElementById(id);
        if (el && value !== undefined && value !== null) el.value = value;
      };
      setVal('cfg-device-name', cfg.node_name);
      setVal('cfg-wifi-mode', cfg.wifi_mode);
      setVal('cfg-sta-ssid', cfg.wifi_ssid);
      setVal('cfg-ap-ssid', cfg.ap_ssid);
      setVal('cfg-can-bitrate', cfg.can_bitrate);
      setVal('cfg-can-chip', cfg.can_chip);
      setVal('cfg-can-tx-pin', cfg.can_tx_pin);
      setVal('cfg-can-rx-pin', cfg.can_rx_pin);
      setVal('cfg-tja-stb-pin', cfg.tja_stb_pin);
      setVal('cfg-tja-en-pin', cfg.tja_en_pin);
      setVal('cfg-tja-err-pin', cfg.tja_err_pin);
      // Passwords are intentionally never returned by the server (write-only fields) -
      // leave cfg-sta-pass / any AP password field exactly as the static HTML has it.
      handleCanChipTypeChange();
    })
    .catch(() => {});
  canLogFlagRefresh();    // sync the CAN traffic log checkbox
  devTestFlagRefresh();   // sync the developer test checkbox
}
function closeSettingsModal() {
  document.getElementById('modal-settings').classList.remove('show');
}

// (The RADIO 0x27 unlock is always performed now - the radio needs Security Access for writes, so the
// diagnostic enable/disable switch was removed. Keys come from the captured seed/key table in rad_special.cpp.)

// ---- CAN/UDS traffic log on serial console (persisted to NVS, default OFF) ----
// When off, the firmware does not print [UDS-TX]/[UDS-RX]/[ISOTP]/[UDS-SCAN] lines (they flood the console
// and can disturb timing). When on, they are printed. Saved to NVS.
function applyCanLogFlag(enabled) {
  const chk = document.getElementById('cfg-canlog-enabled');
  if (chk) chk.checked = !!enabled;
}
function canLogFlagRefresh() {
  fetch('/api/flags', { cache: 'no-store' }).then(r => r.json()).then(f => applyCanLogFlag(!!f.canlog_enabled)).catch(() => {});
}
function handleCanLogToggle() {
  const chk = document.getElementById('cfg-canlog-enabled');
  const en = chk && chk.checked ? '1' : '0';
  fetch('/api/settings/canlog?enabled=' + en, { method: 'POST', cache: 'no-store' })
    .then(r => r.json()).then(f => applyCanLogFlag(!!f.canlog_enabled)).catch(() => {});
}

// ---- Developer test mode (persisted to NVS, default OFF) ----
// When on, the ABS bleed brake-pressure prompts (apply/release the brake, pump cycle) also show a
// "Continue (debug)" button that skips the live pressure/pump check - see procRender(). Does not change
// what the firmware sends; it only lets the operator advance the on-screen step without a bike attached.
let hdDevTestEnabled = false;
function applyDevTestFlag(enabled) {
  hdDevTestEnabled = !!enabled;
  const chk = document.getElementById('cfg-devtest-enabled');
  if (chk) chk.checked = hdDevTestEnabled;
}
function devTestFlagRefresh() {
  fetch('/api/flags', { cache: 'no-store' }).then(r => r.json()).then(f => {
    applyDevTestFlag(!!f.devtest_enabled);
    applyUnitsFlag(!!f.units_mph);
  }).catch(() => {});
}
function handleDevTestToggle() {
  const chk = document.getElementById('cfg-devtest-enabled');
  const en = chk && chk.checked ? '1' : '0';
  fetch('/api/settings/devtest?enabled=' + en, { method: 'POST', cache: 'no-store' })
    .then(r => r.json()).then(f => applyDevTestFlag(!!f.devtest_enabled)).catch(() => {});
}

// ---- DTC reference lookup (offline, 1,695-code English database) ----
function dtcRefLookup() {
  const inEl = document.getElementById('dtc-ref-code');
  const outEl = document.getElementById('dtc-ref-result');
  if (!inEl || !outEl) return;
  const code = (inEl.value || '').trim().toUpperCase();
  if (!code) { outEl.textContent = '—'; return; }
  outEl.textContent = 'Looking up...';
  fetch('/api/dtc/lookup?code=' + encodeURIComponent(code), { cache: 'no-store' })
    .then(r => r.json())
    .then(j => { outEl.innerHTML = '<strong>' + spcEsc(j.code) + '</strong> &mdash; ' + spcEsc(j.desc || 'not found'); })
    .catch(() => { outEl.textContent = 'lookup failed'; });
}

// ---- Vehicle info: odometer (km + miles) + VIN, read-only ----
function vehicleInfoRead() {
  const odoEl = document.getElementById('veh-odo');
  const vinEl = document.getElementById('veh-vin');
  if (odoEl) odoEl.textContent = 'Odometer: reading...';
  if (vinEl) vinEl.textContent = 'VIN: reading...';
  return fetch('/api/vehicle/info', { cache: 'no-store' })
    .then(r => r.json())
    .then(j => {
      if (odoEl) odoEl.innerHTML = (j && j.km != null)
        ? (hdUnitsMph
            ? 'Odometer: <strong>' + Number(j.mi).toLocaleString() + ' mi</strong> (' + Number(j.km).toLocaleString() + ' km)'
            : 'Odometer: <strong>' + Number(j.km).toLocaleString() + ' km</strong> (' + Number(j.mi).toLocaleString() + ' mi)')
        : 'Odometer: <span class="spc-err">not available from speedometer (0x7F2)</span>';
      if (vinEl) vinEl.innerHTML = (j && j.vin) ? 'VIN: <strong>' + spcEsc(j.vin) + '</strong>' : 'VIN: <span class="spc-err">not read</span>';
    })
    .catch(() => { if (odoEl) odoEl.textContent = 'Odometer: read failed'; if (vinEl) vinEl.textContent = 'VIN: read failed'; });
}

// ---- Read current FOB assignment (BCM, read-only) ----
function fobBlocks(hex) {
  if (!hex) return '(none)';
  return hex.match(/.{1,4}/g).join('-');   // group into 2-byte blocks for readability
}
// Session-original FOB serials: captured on the FIRST successful read this session so "Restore original"
// can refill the input field with them (it does NOT write to the module - same as the other BCM menus).
let fobOrig = { f1: null, f2: null };

// Confirmed-read tag: shows whether two reads agreed over the flaky WiFi bridge.
function fobConfTag(ok) { return ok ? '' : ' <span class="spc-warn">(unconfirmed &mdash; read again)</span>'; }

// One shared read against /api/bcm/fob_status (now retries + confirms server-side). Returns the parsed JSON.
function fobFetchStatus() {
  return fetch('/api/bcm/fob_status', { cache: 'no-store' }).then(r => r.json()).catch(() => null);
}

// Reflects one /api/bcm/fob_status result into every FOB card currently in the DOM (the read-only "Key FOB
// status" card, and the "New FOB serial" input(s) of both assignment cards) - a single BCM read serves all
// three, instead of each card fetching the same serials over again. Also prefills the "New ... serial" input
// with the value just read (same as every other special-function Read), so Assign starts from the current
// serial instead of a blank field.
function fobApplyStatus(j) {
  if (fobOrig.f1 === null) fobOrig.f1 = j.fob1 || '';
  if (fobOrig.f2 === null) fobOrig.f2 = j.fob2 || '';
  const f1text = j.fob1 ? fobBlocks(j.fob1) : 'not assigned';
  const f2text = j.fob2 ? fobBlocks(j.fob2) : 'not assigned';
  const f1in = j.fob1 ? fobBlocks(j.fob1) : '';
  const f2in = j.fob2 ? fobBlocks(j.fob2) : '';

  const statusEl = document.getElementById('fob-read-result') || document.getElementById('veh-fob');
  if (statusEl) statusEl.innerHTML = 'FOB 1: <strong>' + spcEsc(f1text) + '</strong>' + fobConfTag(j.conf1) +
                                      '<br>FOB 2: <strong>' + spcEsc(f2text) + '</strong>' + fobConfTag(j.conf2);

  // "Original" - shown here (not as a separate popup) so it is visible the whole time the operator is
  // editing the "New ... serial" field below it.
  const cur1 = document.getElementById('fob1-cur'), in1 = document.getElementById('fob1-in');
  if (cur1) cur1.innerHTML = 'Original: <strong>' + spcEsc(f1text) + '</strong>' + fobConfTag(j.conf1);
  if (in1) in1.value = f1in;

  const c2a = document.getElementById('fob2a-cur'), i2a = document.getElementById('fob2a-in');
  const c2b = document.getElementById('fob2b-cur'), i2b = document.getElementById('fob2b-in');
  if (c2a) c2a.innerHTML = 'FOB 1 Original: <strong>' + spcEsc(f1text) + '</strong>' + fobConfTag(j.conf1);
  if (i2a) i2a.value = f1in;
  if (c2b) c2b.innerHTML = 'FOB 2 Original: <strong>' + spcEsc(f2text) + '</strong>' + fobConfTag(j.conf2);
  if (i2b) i2b.value = f2in;
}

function fobApplyError(msg) {
  const statusEl = document.getElementById('fob-read-result') || document.getElementById('veh-fob');
  if (statusEl) statusEl.innerHTML = 'FOB 1: <span class="spc-err">' + spcEsc(msg) + '</span><br>FOB 2: <span class="spc-err">' + spcEsc(msg) + '</span>';
  const cur1 = document.getElementById('fob1-cur');
  if (cur1) cur1.innerHTML = 'Original: <span class="spc-err">' + spcEsc(msg) + '</span>';
  const c2a = document.getElementById('fob2a-cur');
  if (c2a) c2a.innerHTML = 'FOB 1 Original: <span class="spc-err">' + spcEsc(msg) + '</span>';
  const c2b = document.getElementById('fob2b-cur');
  if (c2b) c2b.innerHTML = 'FOB 2 Original: <span class="spc-err">' + spcEsc(msg) + '</span>';
}

function fobSetReading() {
  const statusEl = document.getElementById('fob-read-result') || document.getElementById('veh-fob');
  if (statusEl) statusEl.innerHTML = 'FOB 1: <em>reading...</em><br>FOB 2: <em>reading...</em>';
  const cur1 = document.getElementById('fob1-cur');
  if (cur1) cur1.textContent = 'Original: reading...';
  const c2a = document.getElementById('fob2a-cur');
  if (c2a) c2a.textContent = 'FOB 1 Original: reading...';
  const c2b = document.getElementById('fob2b-cur');
  if (c2b) c2b.textContent = 'FOB 2 Original: reading...';
}

// One BCM read, reflected into whichever of the three FOB cards (status / assignment-1 / assignment-2) are
// present on the page. Used by the individual Read button on any of the three cards AND by "Read all" - so
// clicking Read on one card, or running Read all, never re-reads the same FOB serials from the BCM twice.
function fobReadAll() {
  fobSetReading();
  return fobFetchStatus().then(j => {
    if (!j || !j.ok) { fobApplyError('read failed'); return; }
    fobApplyStatus(j);
  });
}

function fobStatusRead() { return fobReadAll(); }

// Restrict a FOB-serial input to hex and auto-group it as XXXX-XXXX-... (2-byte blocks), max 12 bytes.
function fobSerialInput(el) {
  let v = el.value.toUpperCase().replace(/[^0-9A-F]/g, '');
  if (v.length > 24) v = v.slice(0, 24);
  const groups = v.match(/.{1,4}/g);
  el.value = groups ? groups.join('-') : v;
}

// Place-FOB prompt shared by both assignment cards: a single-button
// "Place FOB close to the Motorcycle." acknowledgement shown AFTER the assign confirmation and BEFORE any
// write (the FOB must stay near the antenna through activation, so this is where the operator holds it up).
function fobPlacePrompt(what) {
  return hdAlert(`Place FOB close to the Motorcycle. Hold ${what} against the fob antenna, then continue.`, true, 'Place FOB close to the Motorcycle');
}

// ---- Key FOB assignment (1 FOB) ----
function fob1Read() { return fobReadAll(); }
async function fob1Assign() {
  const inp = document.getElementById('fob1-in');
  const raw = (inp ? inp.value : '').replace(/[^0-9A-Fa-f]/g, '');
  if (!/^[0-9A-Fa-f]{24}$/.test(raw)) {
    spcMsg('FOB serial: enter 6 groups of 4 hex (12 bytes), as printed on the FOB', false); return;
  }
  const newSerial = fobBlocks(raw.toUpperCase());
  const origSerial = fobOrig.f1 ? fobBlocks(fobOrig.f1) : '(none)';
  if (!(await hdConfirm(`Do you really want to assign Key FOB with serial\nNew: ${newSerial}\nOld: ${origSerial}`, 'Assign key FOB'))) return;
  await fobPlacePrompt('the FOB');
  await fobWriteOne(raw, null, 'Programming the FOB... (writing serial, then activating it on the BCM)');
}

// ---- Key FOB assignment (2 FOBs) ----
// Run as two full, independent, step-by-step passes - confirm FOB 1 -> place FOB 1 -> wait/write FOB 1 ->
// result, THEN confirm FOB 2 -> place FOB 2 -> wait/write FOB 2 -> result - same shape as the single-FOB
// card above (PASS 1 complete end-to-end before PASS 2 starts). If FOB 1's pass fails, FOB 2's pass is not
// attempted (a failed later pass never undoes an earlier one, but there's no reason to continue onto FOB 2
// after FOB 1 just failed).
function fob2Read() { return fobReadAll(); }
async function fob2Assign() {
  const r1 = (document.getElementById('fob2a-in') || {}).value || '';
  const r2 = (document.getElementById('fob2b-in') || {}).value || '';
  const h1 = r1.replace(/[^0-9A-Fa-f]/g, ''), h2 = r2.replace(/[^0-9A-Fa-f]/g, '');
  const bad = s => !/^[0-9A-Fa-f]{24}$/.test(s);
  if (bad(h1) || bad(h2)) { spcMsg('Both FOB serials: enter 6 groups of 4 hex (12 bytes) each', false); return; }

  const new1 = fobBlocks(h1.toUpperCase()), orig1 = fobOrig.f1 ? fobBlocks(fobOrig.f1) : '(none)';
  if (!(await hdConfirm(`Do you really want to assign Key FOB with serial\nNew: ${new1}\nOld: ${orig1}`, 'Assign key FOB 1 of 2'))) return;
  await fobPlacePrompt('the first FOB');
  const result1 = await fobWriteOne(h1, null, 'Programming FOB 1 of 2... (writing serial, then activating it on the BCM)');
  if (!result1 || !result1.ok) return;   // its own failure popup was already shown by fobWriteOne

  const new2 = fobBlocks(h2.toUpperCase()), orig2 = fobOrig.f2 ? fobBlocks(fobOrig.f2) : '(none)';
  if (!(await hdConfirm(`Do you really want to assign Key FOB with serial\nNew: ${new2}\nOld: ${orig2}`, 'Assign key FOB 2 of 2'))) return;
  await fobPlacePrompt('the second FOB');
  await fobWriteOne(null, h2, 'Programming FOB 2 of 2... (writing serial, then activating it on the BCM)');
}

// One FOB-slot write pass: shows the "Please wait" popup while the firmware runs the unlock/write/activate
// UDS sequence (/api/bcm/fob_write accepts s1 and/or s2, each run as its own independent pass - see the
// firmware comment there), closes it on response, reports the result the same way every other special
// function does (status line + acknowledge popup), and reflects the confirmed read-back into every FOB
// card on the page (fob_write's response has the same shape as fob_status, so one fobApplyStatus() call
// keeps the status card and the OTHER assignment card in sync too, not just the one that triggered it).
// Returns the parsed response ({ok:false} on a link error) so callers can stop a multi-FOB sequence on failure.
async function fobWriteOne(s1, s2, waitMessage) {
  hdWait(waitMessage || 'Working... (talking to the BCM)', 'Please wait');
  let body = '';
  if (s1) body += 's1=' + encodeURIComponent(s1);
  if (s2) body += (body ? '&' : '') + 's2=' + encodeURIComponent(s2);
  let j;
  try {
    const resp = await fetch('/api/bcm/fob_write', { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body });
    j = await resp.json();
  } catch (e) { j = null; }
  hdWaitClose();
  if (!j) { spcMsg('assignment failed (link error)', false); await hdAlert('No response from the ESP32', false); return { ok: false }; }
  spcMsg(j.msg || (j.ok ? 'FOB assigned' : 'assignment failed'), j.ok);
  await hdAlert(j.msg || (j.ok ? 'FOB assigned' : 'assignment failed'), j.ok);
  fobApplyStatus(j);
  return j;
}

// Restore original: refill the input field(s) with the serial read at the start of this session. No write.
function fobRestore(which) {
  if (which === 1) {
    const inp = document.getElementById('fob1-in');
    if (inp) inp.value = fobOrig.f1 ? fobBlocks(fobOrig.f1) : '';
    spcMsg(fobOrig.f1 === null ? 'Read the current FOB first.' : 'Restored original FOB 1 serial into the field.', fobOrig.f1 !== null);
  } else {
    const i1 = document.getElementById('fob2a-in'), i2 = document.getElementById('fob2b-in');
    if (i1) i1.value = fobOrig.f1 ? fobBlocks(fobOrig.f1) : '';
    if (i2) i2.value = fobOrig.f2 ? fobBlocks(fobOrig.f2) : '';
    spcMsg((fobOrig.f1 === null && fobOrig.f2 === null) ? 'Read the current FOBs first.' : 'Restored original FOB serials into the fields.', !(fobOrig.f1 === null && fobOrig.f2 === null));
  }
}

// ---- Read current anti-theft PIN (BCM, unlocks then reads DID 0141) ----
function pinRead() {
  const el = document.getElementById('veh-pin');
  if (el) el.textContent = 'PIN: reading...';
  fetch('/api/bcm/pin_read', { cache: 'no-store' })
    .then(r => r.json())
    .then(j => {
      if (!el) return;
      if (!j || !j.ok) { el.innerHTML = 'PIN: <span class="spc-err">read failed</span>'; return; }
      if (!j.unlocked) { el.innerHTML = 'PIN: <span class="spc-err">BCM unlock rejected</span> (verify key/log)'; return; }
      el.innerHTML = 'PIN: <strong>' + spcEsc(j.pin || '(empty)') + '</strong>';
    })
    .catch(() => { if (el) el.textContent = 'PIN: read failed'; });
}

// (The seed/key pair store editor was removed - keys are now computed per module in firmware, <module>_algo.cpp.)
function handleSaveSettings(e) {
  e.preventDefault();
  const nodeName = (document.getElementById('cfg-device-name') || {}).value || 'HD Diag ESP32';
  const wifiMode = (document.getElementById('cfg-wifi-mode') || {}).value || 'STA';
  const staSsid = (document.getElementById('cfg-sta-ssid') || {}).value || '';   // empty = no STA network
  // Password fields are write-only (the server never sends them back): blank means "keep the current one".
  const staPass = (document.getElementById('cfg-sta-pass') || {}).value || '';
  const apPass = (document.getElementById('cfg-ap-pass') || {}).value || '';
  const apPassUseDefault = !!(document.getElementById('cfg-ap-pass-default') || {}).checked;
  const adminPass = (document.getElementById('cfg-admin-pass') || {}).value || '';
  for (const [label, v] of [['AP password', apPass], ['Admin password', adminPass]]) {
    if (v && (v.length < 8 || v.length > 63)) { alert(label + ' must be 8-63 characters.'); return false; }
  }
  const apSsid = (document.getElementById('cfg-ap-ssid') || {}).value || 'HD-Diag-ESP32';
  const bitrate = (document.getElementById('cfg-can-bitrate') || {}).value || '500000';
  const canChip = (document.getElementById('cfg-can-chip') || {}).value || 'tja1043';
  const canTxPin = (document.getElementById('cfg-can-tx-pin') || {}).value;
  const canRxPin = (document.getElementById('cfg-can-rx-pin') || {}).value;
  const tjaStbPin = (document.getElementById('cfg-tja-stb-pin') || {}).value;
  const tjaEnPin = (document.getElementById('cfg-tja-en-pin') || {}).value;
  const tjaErrPin = (document.getElementById('cfg-tja-err-pin') || {}).value;

  let body = `node_name=${encodeURIComponent(nodeName)}&wifi_mode=${encodeURIComponent(wifiMode)}&wifi_ssid=${encodeURIComponent(staSsid)}&ap_ssid=${encodeURIComponent(apSsid)}&can_bitrate=${encodeURIComponent(bitrate)}&can_chip=${encodeURIComponent(canChip)}`;
  if (staPass) body += `&wifi_pass=${encodeURIComponent(staPass)}`;
  if (apPassUseDefault) body += '&ap_pass=';              // empty = WPA2 with the device password
  else if (apPass) body += `&ap_pass=${encodeURIComponent(apPass)}`;
  if (adminPass) body += `&admin_pass=${encodeURIComponent(adminPass)}`;
  if (canTxPin !== '' && canTxPin !== undefined) body += `&can_tx_pin=${encodeURIComponent(canTxPin)}`;
  if (canRxPin !== '' && canRxPin !== undefined) body += `&can_rx_pin=${encodeURIComponent(canRxPin)}`;
  if (tjaStbPin !== '' && tjaStbPin !== undefined) body += `&tja_stb_pin=${encodeURIComponent(tjaStbPin)}`;
  if (tjaEnPin !== '' && tjaEnPin !== undefined) body += `&tja_en_pin=${encodeURIComponent(tjaEnPin)}`;
  if (tjaErrPin !== '' && tjaErrPin !== undefined) body += `&tja_err_pin=${encodeURIComponent(tjaErrPin)}`;

  closeSettingsModal();
  fetch('/api/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: body
  }).catch(() => {});
  showRebootOverlay('Saving settings and rebooting the ESP32…');
  return false;
}

// Full-screen "rebooting" overlay (like OpenWrt LuCI): show a message, count down ~10 s while the device
// restarts, then refresh. opts.note adds a hint line; opts.pollPath is the URL polled to detect the device is
// back (default /api/status). opts.poll:false just reloads after the countdown (used for Safe Boot, which
// comes up as a SEPARATE recovery Wi-Fi network and does not serve /api/status).
function showRebootOverlay(message, opts) {
  opts = opts || {};
  const pollPath = opts.pollPath || '/api/status';
  let ov = document.getElementById('reboot-overlay');
  if (!ov) { ov = document.createElement('div'); ov.id = 'reboot-overlay'; document.body.appendChild(ov); }
  ov.setAttribute('style', 'position:fixed;inset:0;z-index:99999;display:flex;flex-direction:column;' +
    'align-items:center;justify-content:center;gap:16px;text-align:center;padding:24px;' +
    'background:rgba(8,10,14,0.92);color:#e8edf2;font-size:15px;backdrop-filter:blur(2px)');
  ov.innerHTML = '<div style="width:46px;height:46px;border:4px solid rgba(255,255,255,0.18);' +
    'border-top-color:#ff8a00;border-radius:50%;animation:hd-spin 0.9s linear infinite"></div>' +
    '<div style="font-weight:700;font-size:17px">' + spcEsc(message) + '</div>' +
    '<div id="reboot-countdown" style="opacity:0.85">Refreshing in 10 s…</div>' +
    (opts.note ? '<div style="opacity:0.8;font-size:12px;max-width:340px">' + spcEsc(opts.note) + '</div>' : '') +
    '<div style="opacity:0.6;font-size:12px">The page refreshes automatically.</div>';
  if (!document.getElementById('hd-spin-kf')) {
    const st = document.createElement('style'); st.id = 'hd-spin-kf';
    st.textContent = '@keyframes hd-spin{to{transform:rotate(360deg)}}'; document.head.appendChild(st);
  }
  let left = 10;
  const cd = () => { const el = document.getElementById('reboot-countdown'); if (el) el.textContent = left > 0 ? ('Refreshing in ' + left + ' s…') : 'Waiting for the device…'; };
  cd();
  const tick = setInterval(() => {
    left--; cd();
    if (left <= 0) { clearInterval(tick); if (opts.poll === false) { location.reload(); } else { waitForDevice(0); } }
  }, 1000);
  // After the countdown, poll until the device answers, then reload (or reload anyway after a cap).
  function waitForDevice(tries) {
    fetch(pollPath, { cache: 'no-store' })
      .then(r => { if (r && r.ok) { location.reload(); } else { throw 0; } })
      .catch(() => { if (tries >= 20) { location.reload(); } else { setTimeout(() => waitForDevice(tries + 1), 1500); } });
  }
}

function triggerReboot() {
  fetch('/api/system/reboot', { method: 'POST' }).catch(() => {});
  showRebootOverlay('Rebooting the ESP32…');
}
function triggerSafeBootMode() {
  fetch('/api/system/safeboot', { method: 'POST' }).catch(() => {});
  // Safe Boot restarts into a separate recovery Wi-Fi network and does not serve /api/status, so don't poll -
  // just refresh after the countdown; the page then loads the Safe Boot recovery UI (once connected to it).
  showRebootOverlay('Restarting into Safe Boot…', {
    poll: false,
    note: 'Safe Boot starts a separate recovery Wi-Fi network. If the page does not load, connect to the Safe Boot network, then it will open the recovery page.'
  });
}
function triggerFactoryReset() {
  fetch('/api/system/factory_reset', { method: 'POST' }).catch(() => {});
  showRebootOverlay('Factory reset — restarting the ESP32…');
}

