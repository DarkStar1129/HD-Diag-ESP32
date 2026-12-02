// web_src/js/06-output-tests.js - one part of the web UI script. build_web_ui.py joins web_src/js/*.js in name order
// into main.js (one shared global scope, same as a single file), so order matters.
// ----------------------------------------------------------------------------
// ECM (0x7E0) OUTPUT TESTS - database-driven (firmware: ecm_outputs.cpp, /api/ecm/outputs/*)
// Modes: 1 = PULSE (fixed duration), 2 = ON/OFF, 3 = ADJUST (5 steps, engine running).
// ----------------------------------------------------------------------------
let ecmOut = { open: false, busy: false, cat: null, st: null, base: '/api/ecm/outputs' };
function outIsBcm() { return ecmOut.base === '/api/bcm/outputs'; }
function outIsAbs() { return ecmOut.base === '/api/abs/outputs'; }
function outIsSpdo() { return ecmOut.base === '/api/spdo/outputs'; }
function outModuleKind() { return outIsBcm() ? 'bcm' : (outIsAbs() ? 'abs' : (outIsSpdo() ? 'spdo' : 'ecm')); }

function ecmOutModeText(o) {
  if (o.mode === 1) return `Pulse &middot; ${o.delay} s`;
  if (o.mode === 3) return 'Adjustable &middot; engine running';
  return 'ON / OFF';
}

function ecmOutRowHtml(o) {
  let btns = '';
  if (o.mode === 1) {
    btns = `<button type="button" class="btn-actuator" data-op="fire" onclick="ecmOutCmd('${o.key}','fire',0)"><span>Run (${o.delay}s)</span></button>
            <button type="button" class="btn btn-secondary btn-xs" onclick="ecmOutCmd('${o.key}','stop',0)"><span>Stop</span></button>`;
  } else if (o.mode === 3) {
    btns = `<button type="button" class="btn-actuator" data-op="arm" onclick="ecmOutCmd('${o.key}','arm',0)"><span>Activate</span></button>`;
    o.steps.forEach((v, i) => {
      btns += `<button type="button" class="btn btn-secondary btn-xs" id="ecmout-step-${o.key}-${i}" onclick="ecmOutCmd('${o.key}','set',${i})"><span>${v}</span></button>`;
    });
    btns += `<button type="button" class="btn btn-secondary btn-xs" onclick="ecmOutCmd('${o.key}','stop',0)"><span>Stop</span></button>`;
  } else {
    btns = `<button type="button" class="btn-actuator" data-op="on" onclick="ecmOutCmd('${o.key}','on',0)"><span>ON</span></button>
            <button type="button" class="btn btn-secondary btn-xs" onclick="ecmOutCmd('${o.key}','off',0)"><span>OFF</span></button>`;
  }
  return `
    <div class="actuator-row-card out-row" id="ecmout-row-${o.key}">
      <div class="out-head">
        <div class="actuator-title">${o.name}</div>
        <span class="ecm-state-pill state-green" id="ecmout-pill-${o.key}">ECU CONTROL</span>
      </div>
      <div class="actuator-meta-line">
        <span>${ecmOutModeText(o)}${o.engine_off ? ' &middot; engine off' : ''}</span>
        ${o.secure ? '<span>&middot;</span><span>security-protected</span>' : ''}
      </div>
      <div class="out-btns${o.mode === 3 ? ' out-btns-steps' : ''}">${btns}</div>
    </div>`;
}

function ecmOutBuild() {
  const cat = ecmOut.cat;
  const list = document.getElementById('ecmout-list');
  if (!cat || !list) return;
  list.innerHTML = cat.outputs.length
    ? cat.outputs.map(ecmOutRowHtml).join('')
    : '<div class="empty-state"><p class="empty-text">The database defines no output tests for this calibration.</p></div>';
}

function ecmOutApplyStatus(st) {
  if (!st) return;
  ecmOut.st = st;
  const set = (id, cls, txt) => { const element = document.getElementById(id); if (element) { element.className = 'ecm-state-pill ' + cls; element.textContent = txt; } };
  set('ecmout-batt', (st.batt > 1 && st.batt < 11.8) ? 'state-red' : 'state-green', `BATT: ${Number(st.batt || 0).toFixed(1)} V`);
  set('ecmout-rpm', st.running ? 'state-red' : 'state-green', st.running ? `ENGINE RUNNING ${Number(st.rpm || 0).toFixed(0)} rpm` : `ENGINE OFF ${Number(st.rpm || 0).toFixed(0)} rpm`);
  set('ecmout-session', st.session ? (st.unlocked ? 'state-orange' : 'state-orange') : 'state-green',
      st.session ? (st.unlocked ? 'EXT SESSION · UNLOCKED' : 'EXT SESSION') : 'DEFAULT SESSION');
  const msgElement = document.getElementById('ecmout-msg');
  if (msgElement && st.msg) msgElement.textContent = st.msg;
  if (!ecmOut.cat) return;
  ecmOut.cat.outputs.forEach(outputDef => {
    const outputState = st.outputs ? st.outputs[outputDef.key] : null;
    const stateCode = outputState ? outputState.s : 0;
    const txt = stateCode === 2 ? 'RUNNING' : (stateCode === 1 ? (outputDef.mode === 3 ? `ACTIVE · ${outputDef.steps[outputState.v]}` : 'ON') : 'ECU CONTROL');
    set(`ecmout-pill-${outputDef.key}`, stateCode ? 'state-orange' : 'state-green', txt);
    if (outputDef.mode === 3) {
      outputDef.steps.forEach((_, stepIndex) => {
        const stepButton = document.getElementById(`ecmout-step-${outputDef.key}-${stepIndex}`);
        if (stepButton) stepButton.classList.toggle('btn-primary', stateCode === 1 && outputState.v === stepIndex);
      });
    }
  });
}

function ecmOutRefresh() {
  return fetch(ecmOut.base + '/status', { cache: 'no-store' }).then(response => response.json()).then(ecmOutApplyStatus).catch(() => {});
}

function renderEcmOutputsView() {
  const container = document.getElementById('op-content-container');
  if (!container) return;
  const kind = outModuleKind();
  const isBcmOrAbs = kind !== 'ecm';
  const modId = kind === 'bcm' ? '0x7E2' : (kind === 'abs' ? '0x7E1' : (kind === 'spdo' ? '0x7F2' : '0x7E0'));
  const modName = kind === 'bcm' ? 'BCM' : (kind === 'abs' ? 'ABS' : (kind === 'spdo' ? 'SPDO' : 'ECM'));
  container.innerHTML = `
    <div class="results-card" id="ecm-outputs-card" data-module="${modId}">
      <div class="results-header-row ecm-telemetry-toolbar">
        <div><span class="results-title">${modName} OUTPUT TESTS</span></div>
        <div class="tool-wrap">
          <span class="ecm-state-pill state-green" id="ecmout-batt">BATT: -- V</span>
          <span class="ecm-state-pill state-green" id="ecmout-rpm">ENGINE --</span>
          <span class="ecm-state-pill state-green" id="ecmout-session">DEFAULT SESSION</span>
          <button type="button" class="btn btn-secondary btn-xs" onclick="ecmOutExit(true)"><span>Return All to ECU</span></button>
        </div>
      </div>
      ${isBcmOrAbs ? '' : `<div class="actuator-banner banner-ok neutral-banner">
        <label>
          <input type="checkbox" id="ecmout-neutral"> <span>Gearbox in neutral, bike secured on a stand &mdash; required to start a test</span>
        </label>
      </div>`}
      <div id="ecmout-msg" class="actuator-banner banner-ok">Loading output tests from ${modName}...</div>
      <div class="actuator-list-wrap" id="ecmout-list"></div>
    </div>`;

  initTelemetryWebSocket();
  ecmOut.open = true;
  fetch(ecmOut.base, { cache: 'no-store' })
    .then(response => response.json())
    .then(cat => { ecmOut.cat = cat; ecmOutBuild(); return ecmOutRefresh(); })
    .catch(() => { const msgElement = document.getElementById('ecmout-msg'); if (msgElement) msgElement.textContent = 'Could not load the output tests.'; });
}

function ecmOutBusy(busyState) {
  ecmOut.busy = busyState;
  document.querySelectorAll('#ecmout-list button').forEach(buttonElement => { buttonElement.disabled = busyState; });
}

async function ecmOutCmd(key, op, value, confirmSpeed) {
  if (ecmOut.busy) return;
  const neutralCheckbox = document.getElementById('ecmout-neutral');
  const neutral = (outIsBcm() || outIsAbs() || outIsSpdo() || (neutralCheckbox && neutralCheckbox.checked)) ? 1 : 0;
  if (!confirmSpeed && (outIsBcm() || outIsAbs()) && (op === 'on' || op === 'fire') && ecmOut.cat) {
    const outputDef = ecmOut.cat.outputs.find(outputEntry => outputEntry.key === key);
    if (outputDef && outputDef.warn && !(await hdConfirm(outputDef.warn, outputDef.name))) return;
  }
  ecmOutBusy(true);
  let retryWithSpeedConfirm = false;
  fetch(`${ecmOut.base}/cmd?key=${encodeURIComponent(key)}&op=${op}&value=${value}&neutral=${neutral}${confirmSpeed ? '&confirm_speed=1' : ''}`, { method: 'POST', cache: 'no-store' })
    .then(response => response.json())
    .then(async cmdResult => {
      const msgElement = document.getElementById('ecmout-msg');
      if (msgElement) { msgElement.textContent = cmdResult.msg || ''; msgElement.className = 'actuator-banner ' + (cmdResult.ok ? 'banner-ok' : 'banner-error'); }
      // Neither ABS nor ECM reported a wheel speed: nothing ran. Warn, and retry only if the operator confirms.
      if (cmdResult.speed_unknown) {
        retryWithSpeedConfirm = await hdConfirm(
          'The wheel speed could not be read - neither the ABS nor the ECM answered. Only continue if the motorcycle ' +
          'is stationary on a stand with both wheels still.', 'Wheel speed unknown');
      }
    })
    .catch(() => {
      const msgElement = document.getElementById('ecmout-msg');
      if (msgElement) { msgElement.textContent = 'No response from the ESP32'; msgElement.className = 'actuator-banner banner-error'; }
    })
    .then(() => {
      ecmOutBusy(false);
      if (retryWithSpeedConfirm) return ecmOutCmd(key, op, value, true);
      return ecmOutRefresh();
    });
}

function ecmOutExit(manual) {
  if (!ecmOut.open && !manual) return;
  ecmOut.open = false;
  fetch(ecmOut.base + '/exit' + (manual ? '?keep=1' : ''), { method: 'POST', keepalive: true })
    .then(() => { if (manual) { ecmOut.open = !!document.getElementById('ecm-outputs-card'); return ecmOutRefresh(); } })
    .catch(() => {});
  if (manual) {
    const msgElement = document.getElementById('ecmout-msg');
    if (msgElement) { msgElement.textContent = 'Control returned to ECU, default session restored'; msgElement.className = 'actuator-banner banner-ok'; }
  }
}

function renderSpecialFunctionsView() {
  const container = document.getElementById('op-content-container');
  if (!container) return;
  if (isBcmActiveModule()) { ecmSpc.base = '/api/bcm/special'; renderEcmSpecialView(); return; }
  if (isAbsActiveModule()) { ecmSpc.base = '/api/abs/special'; renderEcmSpecialView(); return; }
  if (isSpdoActiveModule()) { ecmSpc.base = '/api/spdo/special'; renderEcmSpecialView(); return; }
  if (isRadActiveModule()) { ecmSpc.base = '/api/rad/special'; renderEcmSpecialView(); return; }
  if (isLhcActiveModule()) { ecmSpc.base = '/api/lhc/special'; renderEcmSpecialView(); return; }
  if (isEcmActiveModule()) { ecmSpc.base = '/api/ecm/special'; renderEcmSpecialView(); return; }
  container.innerHTML = `
    <div class="results-card">
      <div class="results-header-row"><span class="results-title">Service &amp; Calibration Routines</span></div>
      <div class="dtc-item-card"><span>Key Fob Security PIN Setup</span><button class="btn btn-secondary">Configure</button></div>
      <div class="dtc-item-card"><span>ABS Brake Hydraulic Bleed</span><button class="btn btn-secondary">Start Bleed</button></div>
      <div class="dtc-item-card"><span>Speedometer Pulse Calibration</span><button class="btn btn-secondary">Calibrate</button></div>
    </div>
  `;
}

