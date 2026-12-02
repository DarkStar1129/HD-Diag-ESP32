// web_src/js/02-main-screen-navigation.js - one part of the web UI script. build_web_ui.py joins web_src/js/*.js in name order
// into main.js (one shared global scope, same as a single file), so order matters.
// ----------------------------------------------------------------------------
// Main Screen: Search (0x7DF), Scan DTC (Detect + Read DTC on all), & Display All
// ----------------------------------------------------------------------------
function setTopScanModeActive(mode) {
  const searchButton = document.getElementById('btn-mode-search');
  const scanDtcButton = document.getElementById('btn-mode-scan-dtc');
  const allButton = document.getElementById('btn-mode-all');
  if (searchButton) searchButton.classList.toggle('active', mode === 'search');
  if (scanDtcButton) scanDtcButton.classList.toggle('active', mode === 'scan_dtc');
  if (allButton) allButton.classList.toggle('active', mode === 'all');
  // DTC lookup card belongs with Scan DTC only - hide it for Search / Display All (and any other mode).
  const dtcCard = document.getElementById('dtc-ref-card');
  if (dtcCard) dtcCard.style.display = (mode === 'scan_dtc') ? 'block' : 'none';
}

// LHC (0x7E3) and RHC (0x7E5) have no DTC table - Scan DTC skips them and
// their module-list card never shows a DTC badge; the Diagnostic Trouble Codes button (Read + Clear) is
// hidden from their dashboard too.
const MODULES_WITHOUT_DTC = ['0X7E3', '0X7E5'];
function moduleSupportsDtc(idHex) { return MODULES_WITHOUT_DTC.indexOf(String(idHex || '').toUpperCase()) === -1; }
// RHC (0x7E5) additionally has no special functions of its own. SCM (0x7D0) has neither special
// functions nor output tests - no actuator/output tests, no special functions - unlike ECM/ABS/BCM
// which support both.
const MODULES_WITHOUT_SPECIAL = ['0X7E5', '0X7D0'];
function moduleSupportsSpecial(idHex) { return MODULES_WITHOUT_SPECIAL.indexOf(String(idHex || '').toUpperCase()) === -1; }
// RAD (0x7F1) likewise: special functions yes, no output tests, no live data.
const MODULES_WITHOUT_OUTPUTS = ['0X7D0', '0X7F1', '0X7E3', '0X7E5'];
function moduleSupportsOutputs(idHex) { return MODULES_WITHOUT_OUTPUTS.indexOf(String(idHex || '').toUpperCase()) === -1; }
// RAD (0x7F1) has no live input data (no DS/0x0200 stream), so hide Read Module Inputs for it.
const MODULES_WITHOUT_INPUTS = ['0X7F1'];
function moduleSupportsInputs(idHex) { return MODULES_WITHOUT_INPUTS.indexOf(String(idHex || '').toUpperCase()) === -1; }

function buildDtcBadgeHtml(stateOrCount) {
  if (stateOrCount === undefined || stateOrCount === null) return '';
  if (stateOrCount === 'scanning') {
    return '<span class="dtc-count-badge scanning-dtc">Scanning...</span>';
  }
  const dtcCount = Number(stateOrCount);
  if (isNaN(dtcCount) || dtcCount < 0) return '';
  if (dtcCount === 0) {
    return '<span class="dtc-count-badge clean-dtc">0 DTC</span>';
  }
  return `<span class="dtc-count-badge has-dtc">${dtcCount} DTC${dtcCount > 1 ? 's' : ''}</span>`;
}

function updateModuleCardDtcBadge(idHex) {
  const wrap = document.getElementById(`mod-dtc-badge-${idHex}`);
  if (wrap) {
    wrap.innerHTML = buildDtcBadgeHtml(moduleDtcCounts[idHex]);
  }
}

function executeSearchModules() {
  scanAllDtcRunId++;
  setTopScanModeActive('search');
  
  const listEl = document.getElementById('modules-list');
  const emptyEl = document.getElementById('modules-empty-state');
  if (listEl) {
    listEl.innerHTML = '';
    listEl.classList.add('hidden');
  }
  if (emptyEl) {
    emptyEl.classList.remove('hidden');
    emptyEl.innerHTML = `
      <div class="scan-spinner"></div>
      <p class="empty-text">Scanning the CAN bus via broadcast (0x7DF)… Waiting up to 2 seconds for ECU responses.</p>
    `;
  }

  isDiagOperationRunning = true;
  fetch('/api/uds/module/exit', { method: 'POST' }).catch(() => {});

  const searchBtnLabel = document.getElementById('search-btn-label');
  if (searchBtnLabel) searchBtnLabel.textContent = 'Searching...';

  fetch('/api/uds/search_modules', { method: 'POST' })
    .then(response => response.json())
    .then(data => {
      isDiagOperationRunning = false;
      if (searchBtnLabel) searchBtnLabel.textContent = 'Search';
      if (data && data.ok && data.modules && data.modules.length > 0) {
        renderModulesList(orderModulesCanonical(data.modules));
      } else {
        renderNoModulesFound();
      }
    })
    .catch(() => {
      isDiagOperationRunning = false;
      if (searchBtnLabel) searchBtnLabel.textContent = 'Search';
      renderNoModulesFound();
    });
}

// Single-Button Operation: Detect all responding modules (0x7DF) & scan DTCs (0x19) for each
async function executeScanAllDtc() {
  const myRunId = ++scanAllDtcRunId;
  setTopScanModeActive('scan_dtc');

  const listEl = document.getElementById('modules-list');
  const emptyEl = document.getElementById('modules-empty-state');
  if (listEl) {
    listEl.innerHTML = '';
    listEl.classList.add('hidden');
  }
  if (emptyEl) {
    emptyEl.classList.remove('hidden');
    emptyEl.innerHTML = `
      <div class="scan-spinner"></div>
      <p class="empty-text">Detecting responding HD ECUs (0x7DF broadcast) and scanning DTCs across all active modules…</p>
    `;
  }

  isDiagOperationRunning = true;
  fetch('/api/uds/module/exit', { method: 'POST' }).catch(() => {});

  const scanDtcLabel = document.getElementById('scan-dtc-btn-label');
  if (scanDtcLabel) scanDtcLabel.textContent = 'Scanning...';

  try {
    const searchResp = await fetch('/api/uds/search_modules', { method: 'POST' });
    const searchData = await searchResp.json();
    if (myRunId !== scanAllDtcRunId) return;

    if (!searchData || !searchData.ok || !searchData.modules || searchData.modules.length === 0) {
      isDiagOperationRunning = false;
      if (scanDtcLabel) scanDtcLabel.textContent = 'Scan DTC';
      renderNoModulesFound();
      return;
    }

    const detectedModules = orderModulesCanonical(searchData.modules);
    detectedModules.forEach(moduleEntry => {
      const moduleHex = moduleEntry.idHex || moduleEntry.id_hex || ('0x' + Number(moduleEntry.id).toString(16).toUpperCase());
      if (moduleSupportsDtc(moduleHex)) moduleDtcCounts[moduleHex] = 'scanning';
      else delete moduleDtcCounts[moduleHex];
    });

    renderModulesList(detectedModules);

    // Sequentially scan DTCs on every responding module that actually has a DTC table, and update its badge
    for (let moduleIndex = 0; moduleIndex < detectedModules.length; moduleIndex++) {
      if (myRunId !== scanAllDtcRunId) return;
      const currentModule = detectedModules[moduleIndex];
      const moduleHex = currentModule.idHex || currentModule.id_hex || ('0x' + Number(currentModule.id).toString(16).toUpperCase());
      if (!moduleSupportsDtc(moduleHex)) continue;
      try {
        const dtcResp = await fetch(`/api/uds/read_dtc?id=${encodeURIComponent(moduleHex)}`, { method: 'POST' });
        const dtcData = await dtcResp.json();
        if (myRunId !== scanAllDtcRunId) return;
        if (dtcData && dtcData.ok) {
          const dtcCount = Array.isArray(dtcData.dtcs) ? dtcData.dtcs.length : (dtcData.count || 0);
          moduleDtcCounts[moduleHex] = dtcCount;
        } else {
          moduleDtcCounts[moduleHex] = 0;
        }
      } catch (readDtcError) {
        moduleDtcCounts[moduleHex] = 0;
      }
      updateModuleCardDtcBadge(moduleHex);
      if (moduleIndex < detectedModules.length - 1) {
        await sleepMs(60);
      }
    }
  } catch (err) {
    if (myRunId === scanAllDtcRunId) {
      renderNoModulesFound();
    }
  } finally {
    if (myRunId === scanAllDtcRunId) {
      isDiagOperationRunning = false;
      if (scanDtcLabel) scanDtcLabel.textContent = 'Scan DTC';
    }
  }
}

function renderNoModulesFound() {
  const listEl = document.getElementById('modules-list');
  const emptyEl = document.getElementById('modules-empty-state');
  if (listEl) {
    listEl.innerHTML = '';
    listEl.classList.add('hidden');
  }
  if (emptyEl) {
    emptyEl.classList.remove('hidden');
    emptyEl.innerHTML = `
      <div class="empty-icon-pulse">
        <svg class="icon icon-lg text-rose" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>
      </div>
      <p class="empty-text"><strong style="color:#f43f5e;">No ECU modules responded.</strong> Broadcast scan (0x7DF) completed with 0 responses. Check CAN bus cable and verify motorcycle ignition is set to ON.</p>
    `;
  }
}

// On Display All: Directly display all physical HD ECU request addresses (0x7E0..0x7E7, 0x7F0..0x7F2)
function executeDisplayAllModules() {
  scanAllDtcRunId++;
  isDiagOperationRunning = false;
  const scanDtcLabel = document.getElementById('scan-dtc-btn-label');
  if (scanDtcLabel) scanDtcLabel.textContent = 'Scan DTC';
  const searchBtnLabel = document.getElementById('search-btn-label');
  if (searchBtnLabel) searchBtnLabel.textContent = 'Search';

  setTopScanModeActive('all');
  fetch('/api/uds/module/exit', { method: 'POST' }).catch(() => {});

  renderModulesList(ALL_HD_MODULES);
}

function renderModulesList(modules) {
  inputsResetCache();      // a new module search invalidates every earlier read
  const listEl = document.getElementById('modules-list');
  const emptyEl = document.getElementById('modules-empty-state');
  if (!listEl) return;

  listEl.innerHTML = '';
  if (!modules || modules.length === 0) {
    if (emptyEl) emptyEl.classList.remove('hidden');
    listEl.classList.add('hidden');
    return;
  }

  if (emptyEl) emptyEl.classList.add('hidden');
  listEl.classList.remove('hidden');

  // Render in the order the caller passed in - callers are responsible for ordering
  // (ALL_HD_MODULES / orderModulesCanonical already put modules in the canonical
  // ECM, ABS, BCM, SCM, SPDO, RAD, LHC, RHC, EHCU sequence), not CAN id order.
  modules.forEach(mod => {
    const card = document.createElement('article');
    card.className = 'module-card';
    const hex = mod.idHex || mod.id_hex || ('0x' + Number(mod.id).toString(16).toUpperCase());
    const acronym = mod.acronym || hex;
    const desc = mod.descText || mod.description || mod.name || hex;

    if (mod.dtc_count !== undefined && moduleDtcCounts[hex] === undefined && moduleSupportsDtc(hex)) {
      moduleDtcCounts[hex] = mod.dtc_count;
    }

    const badgeHtml = moduleSupportsDtc(hex) ? buildDtcBadgeHtml(moduleDtcCounts[hex]) : '';

    card.onclick = () => enterEcuModule(hex, acronym, desc);

    card.innerHTML = `
      <div class="card-left">
        <span class="card-name-line" style="font-size:13.5px;font-weight:700;color:#fff;">${desc}</span>
      </div>
      <div class="card-right" style="display:flex;align-items:center;gap:8px;margin-left:auto;">
        <span id="mod-dtc-badge-${hex}">${badgeHtml}</span>
        <svg class="icon icon-chevron icon-sm" viewBox="0 0 24 24"><polyline points="9 18 15 12 9 6"/></svg>
      </div>
    `;
    listEl.appendChild(card);
  });
}

// ----------------------------------------------------------------------------
// Navigation Level 1 -> Level 2: Enter Module Dashboard
// Upper field: only 3 letters abbreviation (or address if unknown). No 3E 00!
// Background Tester Present keepalive is handled autonomously by ESP32 FreeRTOS Core 0
// ----------------------------------------------------------------------------
function enterEcuModule(idHex, acronym, fullName) {
  scanAllDtcRunId++;
  inputsResetCache();
  currentActiveModule = {
    idHex: idHex,
    acronym: acronym || idHex,
    name: fullName || (acronym ? (acronym + ' Module') : idHex)
  };

  moduleSelectPromise = fetch('/api/uds/module/select', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: `id=${encodeURIComponent(idHex)}&name=${encodeURIComponent(currentActiveModule.acronym)}`
  }).then(() => sleepMs(60)).catch(() => {});

  document.getElementById('view-modules').classList.add('hidden');
  document.getElementById('view-operation').classList.add('hidden');
  document.getElementById('view-dashboard').classList.remove('hidden');

  const nameEl = document.getElementById('active-mod-name');
  if (nameEl) {
    nameEl.textContent = currentActiveModule.acronym;
  }
  const descEl = document.getElementById('active-mod-desc');
  if (descEl) {
    // currentActiveModule.name carries the "ACRONYM (Full Name)" form (e.g. "ECM (Engine Control Module)")
    // used elsewhere (module list card, the "System" row in Read ECU Information). The acronym is already
    // the big title right above this line, so here - on every module - show just the plain full name: no
    // repeated acronym, no parentheses.
    const fullName = currentActiveModule.name || '';
    const bracketMatch = fullName.match(/^[A-Z0-9]+\s*\(([^)]+)\)\s*$/);
    descEl.textContent = bracketMatch ? bracketMatch[1] : fullName;
  }

  // LHC/RHC have no DTC table - hide those dashboard buttons; RHC also has no
  // special functions of its own; SCM has neither output tests nor special functions (see notes above
  // MODULES_WITHOUT_SPECIAL / MODULES_WITHOUT_OUTPUTS).
  const hasDtc = moduleSupportsDtc(idHex);
  const hasSpecial = moduleSupportsSpecial(idHex);
  const hasOutputs = moduleSupportsOutputs(idHex);
  const hasInputs = moduleSupportsInputs(idHex);
  const readDtcBtn = document.getElementById('op-btn-read-dtc');
  const specialBtn = document.getElementById('op-btn-special');
  const outputsBtn = document.getElementById('op-btn-outputs');
  const inputsBtn = document.getElementById('op-btn-inputs');
  if (readDtcBtn) readDtcBtn.classList.toggle('hidden', !hasDtc);
  if (specialBtn) specialBtn.classList.toggle('hidden', !hasSpecial);
  if (outputsBtn) outputsBtn.classList.toggle('hidden', !hasOutputs);
  if (inputsBtn) inputsBtn.classList.toggle('hidden', !hasInputs);
}

// Exit Module -> Return to Main Screen (Stops keepalive in C++ backend)
function exitEcuModule() {
  stopEcmLiveStream0200();
  if (currentActiveOperation === 'outputs') {
    cleanupModuleOutputs();
  }
  ecuInfoRunId++;
  isReadingEcuInfo = false;
  isDiagOperationRunning = false;
  fetch('/api/uds/module/exit', { method: 'POST' }).catch(() => {});
  inputsResetCache();
  currentActiveModule = null;

  document.getElementById('view-dashboard').classList.add('hidden');
  document.getElementById('view-operation').classList.add('hidden');
  document.getElementById('view-modules').classList.remove('hidden');
}

// ----------------------------------------------------------------------------
// Navigation Level 2 -> Level 3: Dedicated Operation Sub-Page
// Upper field: only operation name. No 3E 00, no second small line!
// ----------------------------------------------------------------------------
function navigateToOperation(op) {
  if (op === 'inputs') inputsResetCache();     // never show a previous read when the page opens
  stopEcmLiveStream0200();
  if (currentActiveOperation === 'outputs' && op !== 'outputs') {
    cleanupModuleOutputs();
  }
  if (currentActiveOperation === 'special' && op !== 'special') ecmSpcExit(false);
  currentActiveOperation = op;
  ecuInfoRunId++;
  isReadingEcuInfo = false;

  document.getElementById('view-dashboard').classList.add('hidden');
  document.getElementById('view-operation').classList.remove('hidden');

  const titleEl = document.getElementById('op-page-title');
  const backBtnText = document.getElementById('op-back-btn-text');
  if (backBtnText && currentActiveModule) {
    backBtnText.textContent = currentActiveModule.acronym;
  }

  const container = document.getElementById('op-content-container');
  if (container) container.innerHTML = '<div class="results-card"><p class="text-dim">Loading operation...</p></div>';

  if (op === 'ecu_info') {
    if (titleEl) titleEl.textContent = 'Read ECU Information';
    executeReadEcuInfo();
  } else if (op === 'read_dtc') {
    if (titleEl) titleEl.textContent = 'Diagnostic Trouble Codes';
    executeReadDtc();
  } else if (op === 'inputs') {
    if (titleEl) titleEl.textContent = 'Read Module Inputs';
    renderModuleInputsView();
  } else if (op === 'outputs') {
    if (titleEl) titleEl.textContent = 'Set Module Outputs';
    renderModuleOutputsView();
  } else if (op === 'special') {
    if (titleEl) titleEl.textContent = 'Special Functions';
    renderSpecialFunctionsView();
  }
}

function exitOperationToDashboard() {
  stopEcmLiveStream0200();
  if (currentActiveOperation === 'outputs') {
    cleanupModuleOutputs();
  }
  if (currentActiveOperation === 'special') ecmSpcExit(false);
  currentActiveOperation = null;
  ecuInfoRunId++;
  isReadingEcuInfo = false;
  isDiagOperationRunning = false;
  document.getElementById('view-operation').classList.add('hidden');
  document.getElementById('view-dashboard').classList.remove('hidden');
}

