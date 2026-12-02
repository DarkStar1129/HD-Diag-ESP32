// web_src/js/07-special-functions.js - one part of the web UI script. build_web_ui.py joins web_src/js/*.js in name order
// into main.js (one shared global scope, same as a single file), so order matters.
// ----------------------------------------------------------------------------
// ECM special functions (database driven, /api/ecm/special/*)
// ----------------------------------------------------------------------------
const ecmSpc = { open: false, ended: false, cat: null, busy: false, poll: null, cur: {}, base: '/api/ecm/special' };
// Display label for the BCM Boost function. Defined only in the firmware (BCM_BOOST_LABEL in
// bcm_security.h) and sent in the BCM special-function catalog as "boost_label".
function boostLabel() { return (ecmSpc.cat && ecmSpc.cat.boost_label) || ''; }

function spcEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

function spcMsg(text, ok) {
  const msgElement = document.getElementById('ecmspc-msg');
  if (msgElement) { msgElement.textContent = text || ''; msgElement.className = 'actuator-banner ' + (ok === false ? 'banner-error' : 'banner-ok'); }
}

function spcIsBcm() { return ecmSpc.base === '/api/bcm/special'; }
function spcIsAbs() { return ecmSpc.base === '/api/abs/special'; }
function spcIsSpdo() { return ecmSpc.base === '/api/spdo/special'; }
function spcIsRad() { return ecmSpc.base === '/api/rad/special'; }
function spcIsLhc() { return ecmSpc.base === '/api/lhc/special'; }
function spcIsEcm() { return ecmSpc.base === '/api/ecm/special'; }
function spcModuleName() { return spcIsBcm() ? 'BCM' : (spcIsAbs() ? 'ABS' : (spcIsSpdo() ? 'SPDO' : (spcIsRad() ? 'RAD' : (spcIsLhc() ? 'LHC' : 'ECM')))); }

function renderEcmSpecialView() {
  const container = document.getElementById('op-content-container');
  if (!container) return;
  const modName = spcModuleName();
  const modId = spcIsBcm() ? '0x7E2' : (spcIsAbs() ? '0x7E1' : (spcIsSpdo() ? '0x7F2' : (spcIsRad() ? '0x7F1' : (spcIsLhc() ? '0x7E3' : '0x7E0'))));
  container.innerHTML = `
    <div class="results-card" id="ecm-special-card" data-module="${modId}">
      <div class="results-header-row ecm-telemetry-toolbar">
        <div><span class="results-title">${modName} SPECIAL FUNCTIONS</span></div>
        <div class="tool-wrap">
          <span class="ecm-state-pill state-green" id="ecmspc-cal">CAL --</span>
        </div>
      </div>
      <div id="ecmspc-msg" class="actuator-banner banner-ok">Loading special functions from the ${modName}...</div>
      <div class="actuator-list-wrap" id="ecmspc-list"></div>
    </div>`;
  ecmSpc.open = true;
  ecmSpc.ended = false;
  ecmSpcEnter();
}

// Fetches the special-function catalogue. Each operation opens and closes its own extended session on the
// module side (atomic), so there is no persistent session to start or stop here - just load the list.
function ecmSpcEnter() {
  const modName = spcModuleName();
  ecmSpc.cur = {};
  spcMsg(`Loading special functions from the ${modName}...`, true);
  fetch(ecmSpc.base, { cache: 'no-store' })
    .then(response => response.json())
    .then(cat => { ecmSpc.cat = cat; ecmSpcBuild(); })
    .catch(() => spcMsg(`Could not load the ${modName} special functions.`, false));
}

// Per-module guided procedures (type 9), injected client-side so each module's catalog stays untouched.
// Each entry drives the shared /api/proc/* engine (proc_tables.h). ABS already ships its own from firmware.
const PROC_FUNCTIONS = {
  // quiet:true = tested & trusted procedures - no "runs a live procedure / compare against your diagnostic tool" banner,
  // no start-confirmation popup and no completion popup; the on-screen steps and the inline status line remain.
  '/api/abs/special': [
    { key: 'abs_complete', proc: 'abs_complete', name: 'ABS: complete installation', type: 9, delay: 0, quiet: true,
      desc: 'Clears the ABS service-required flag after a replacement and bleed. Run the bleed first.' }
  ],
  // TPS reset, Clear adaptations and VIN write now have their own custom cards (Run / Read+Write with their
  // own Run button, like BCM boost/FOB), injected directly into the ECM special-function list below - no
  // guided-procedure buttons here.
  '/api/ecm/special': [],
  // "spdo_pair" / "spdo_pair_vin" used to be guided procedures here. Both are now folded into the two
  // standalone cards below (Identity blocks Read/Save/Write/Load, and VIN write) - no guided-procedure
  // buttons needed for SPDO any more.
  '/api/spdo/special': [],
  // BCM key-FOB assignment now has its own PIN-style cards (read current + editable hex field + write),
  // injected directly into the BCM special-function list below - no guided-procedure buttons here.
  '/api/bcm/special': []
  // LHC: the Cruise / Push-to-Talk function is a single config option (read/apply/restore) served by the
  // /api/lhc/special catalog itself (type 6), not a guided procedure - so no PROC_FUNCTIONS entry here.
};
function injectProcFunctions(cat) {
  const extra = PROC_FUNCTIONS[ecmSpc.base];
  if (!extra || !cat) return;
  cat.functions = cat.functions || [];
  extra.forEach(e => { if (!cat.functions.some(f => f.key === e.key)) cat.functions.push(e); });
}

function ecmSpcBuild() {
  const cat = ecmSpc.cat;
  if (!cat) return;
  injectProcFunctions(cat);
  const calEl = document.getElementById('ecmspc-cal');
  if (calEl) calEl.textContent = ((spcIsBcm() || spcIsSpdo() || spcIsRad()) ? 'P/N ' : (spcIsAbs() ? '' : 'CAL ')) + (cat.cal || (spcIsAbs() ? 'all calibrations' : '--'));
  const list = document.getElementById('ecmspc-list');
  if (!list) return;
  if (!cat.functions || !cat.functions.length) {
    list.innerHTML = '<div class="actuator-banner banner-error">The database defines no special functions for this calibration.</div>';
    spcMsg('No special functions for calibration ' + (cat.cal || '?'), false);
    return;
  }
  spcMsg('Special functions ready (profile ' + cat.profile_name + '). Tap a function to open it — it reads its current state only then.', true);
  let rawHtml = '';     // custom cards shown BEFORE the database-driven function list
  let rawHtmlEnd = '';  // custom cards shown AFTER it (e.g. a module's VIN write card)
  if (spcIsBcm()) {
    rawHtml = `
      <div class="actuator-row-card spc-fn" id="spc-boost">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('boost',99)"><span><strong>${boostLabel()}</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-boost-body" style="display:none">
          <div class="spc-state" id="spc-boost-status">Current: not read</div>
          <div class="spc-fields"><label>New value<input type="text" class="input-dark" id="spc-boost-val" placeholder="-----" maxlength="5" inputmode="numeric" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" oninput="pinValueInput(this)"></label></div>
          <div class="spc-btns">
            <button class="btn btn-secondary btn-xs" onclick="ecmSpcReadBoost()"><span>Read</span></button>
            <button class="btn btn-primary btn-xs" onclick="ecmSpcApplyBoost()"><span>Apply</span></button>
            <button class="btn btn-secondary btn-xs" onclick="ecmSpcRestoreBoost()"><span>Restore original</span></button>
          </div>
        </div>
      </div>
      <div class="actuator-row-card spc-fn" id="spc-fobread">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('fobread',98)"><span><strong>Key FOB status</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-fobread-body" style="display:none">
          <div class="spc-state" id="fob-read-result">Reading...</div>
          <div class="spc-btns"><button class="btn btn-secondary btn-xs" onclick="fobStatusRead()"><span>Read</span></button></div>
        </div>
      </div>
      <div class="actuator-row-card spc-fn" id="spc-fob1">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('fob1',96)"><span><strong>Key FOB assignment (1 FOB)</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-fob1-body" style="display:none">
          <div class="spc-state" id="fob1-cur">Current: not read</div>
          <div class="spc-fields"><label>New FOB serial<input type="text" class="input-dark" id="fob1-in" placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX" maxlength="29" inputmode="latin" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false" oninput="fobSerialInput(this)"></label></div>
          <div class="spc-btns">
            <button class="btn btn-secondary btn-xs" onclick="fob1Read()"><span>Read</span></button>
            <button class="btn btn-primary btn-xs" onclick="fob1Assign()"><span>Assign</span></button>
            <button class="btn btn-secondary btn-xs" onclick="fobRestore(1)"><span>Restore original</span></button>
          </div>
        </div>
      </div>
      <div class="actuator-row-card spc-fn" id="spc-fob2">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('fob2',95)"><span><strong>Key FOB assignment (2 FOBs)</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-fob2-body" style="display:none">
          <div class="spc-state" id="fob2a-cur">FOB 1 current: not read</div>
          <div class="spc-fields"><label>New FOB 1 serial<input type="text" class="input-dark" id="fob2a-in" placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX" maxlength="29" inputmode="latin" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false" oninput="fobSerialInput(this)"></label></div>
          <div class="spc-state" id="fob2b-cur">FOB 2 current: not read</div>
          <div class="spc-fields"><label>New FOB 2 serial<input type="text" class="input-dark" id="fob2b-in" placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX" maxlength="29" inputmode="latin" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false" oninput="fobSerialInput(this)"></label></div>
          <div class="spc-btns">
            <button class="btn btn-secondary btn-xs" onclick="fob2Read()"><span>Read</span></button>
            <button class="btn btn-primary btn-xs" onclick="fob2Assign()"><span>Assign</span></button>
            <button class="btn btn-secondary btn-xs" onclick="fobRestore(2)"><span>Restore original</span></button>
          </div>
        </div>
      </div>`;
    // No VIN write card for BCM - the BCM has no VIN DID, unlike ECM/ABS/SPDO/Radio (confirmed, so the card
    // that used to appear here was dropped rather than left to fail against a DID the module doesn't have).
  } else if (spcIsAbs()) {
    // ABS otherwise has only the two guided bleed procedures (nothing with a readable current value) - add
    // the VIN card the same way ECM's was added, same DID the Read ECU Information screen uses (0xF1EF).
    // Shown AFTER the bleed procedures (rawHtmlEnd), same placement as the other modules' VIN cards.
    rawHtmlEnd = `
      <div class="actuator-row-card spc-fn" id="spc-abs-vin">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('abs-vin',89)"><span><strong>VIN write (ABS)</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-abs-vin-body" style="display:none">
          <div class="spc-state" id="abs-vin-cur">Current VIN: not read</div>
          <div class="spc-fields"><label>New VIN (17 characters)<input type="text" class="input-dark" id="abs-vin-in" placeholder="17-character VIN" maxlength="17" inputmode="latin" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false"></label></div>
          <div class="spc-btns">
            <button class="btn btn-secondary btn-xs" onclick="vinCardRead('abs-vin')"><span>Read</span></button>
            <button class="btn btn-primary btn-xs" onclick="vinCardWrite('abs-vin')"><span>Write</span></button>
          </div>
          <div class="spc-hint">Used after an ABS module swap to restore the original VIN.</div>
        </div>
      </div>`;
  } else if (spcIsSpdo()) {
    rawHtml = `
      <div class="actuator-row-card spc-fn" id="spc-vehinfo">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('vehinfo',97)"><span><strong>Odometer &amp; VIN</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-vehinfo-body" style="display:none">
          <div class="spc-state" id="veh-odo">Odometer: reading...</div>
          <div class="spc-state" id="veh-vin">VIN: &mdash;</div>
          <div class="spc-btns"><button class="btn btn-secondary btn-xs" onclick="vehicleInfoRead()"><span>Read</span></button></div>
        </div>
      </div>`;
    // Both SPDO pairing methods consolidated into these two cards, shown AFTER the database-driven function
    // list (rawHtmlEnd), same placement as the other modules' VIN cards: "Identity blocks" now reads, saves,
    // loads and writes the 0157/0158 blocks from the one card (replacing the old "Speedometer pairing
    // (config)" guided procedure, which made the operator type the blocks in by hand); "VIN write" is the
    // same one-shot Read/Write action the other modules use (replacing "Speedometer pairing (VIN)").
    rawHtmlEnd = `
      <div class="actuator-row-card spc-fn" id="spc-spdo-idblocks">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('spdo-idblocks',91)"><span><strong>Identity blocks (0157/0158)</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-spdo-idblocks-body" style="display:none">
          <div class="spc-state" id="spdo-id-157">Block 1 (DID 0157): not read</div>
          <div class="spc-fields"><label>Block 1 (DID 0157, 24 hex digits)<input type="text" class="input-dark" id="spdo-id-157-in" placeholder="24 hex digits" maxlength="24" inputmode="latin" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false"></label></div>
          <div class="spc-state" id="spdo-id-158">Block 2 (DID 0158): not read</div>
          <div class="spc-fields"><label>Block 2 (DID 0158, 24 hex digits)<input type="text" class="input-dark" id="spdo-id-158-in" placeholder="24 hex digits" maxlength="24" inputmode="latin" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false"></label></div>
          <input type="file" id="spdo-id-file" accept=".txt" style="display:none" onchange="spdoIdLoadFile(this)">
          <div class="spc-btns">
            <button class="btn btn-secondary btn-xs" onclick="spdoIdRead()"><span>Read</span></button>
            <button class="btn btn-primary btn-xs" id="spdo-id-save" onclick="spdoIdSave()" disabled><span>Save</span></button>
            <button class="btn btn-secondary btn-xs" onclick="document.getElementById('spdo-id-file').click()"><span>Load</span></button>
            <button class="btn btn-primary btn-xs" onclick="spdoIdWrite()"><span>Write</span></button>
          </div>
          <div class="spc-hint">Read and Save from the OLD cluster before swapping it out; on the replacement, either Read (to check what's there) or Load the saved file, then Write - all from this one card, no external diagnostic tool needed.</div>
        </div>
      </div>
      <div class="actuator-row-card spc-fn" id="spc-spdo-vin">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('spdo-vin',90)"><span><strong>VIN write (Speedometer)</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-spdo-vin-body" style="display:none">
          <div class="spc-state" id="spdo-vin-cur">Current VIN: not read</div>
          <div class="spc-fields"><label>New VIN (17 characters)<input type="text" class="input-dark" id="spdo-vin-in" placeholder="17-character VIN" maxlength="17" inputmode="latin" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false"></label></div>
          <div class="spc-btns">
            <button class="btn btn-secondary btn-xs" onclick="vinCardRead('spdo-vin')"><span>Read</span></button>
            <button class="btn btn-primary btn-xs" onclick="vinCardWrite('spdo-vin')"><span>Write</span></button>
          </div>
          <div class="spc-hint">Alternative to the identity-block pairing above - writes the 17-char VIN directly (same DID the Read ECU Information screen uses, F1EF or F190 depending on calibration).</div>
        </div>
      </div>`;
  } else if (spcIsRad()) {
    // VIN write shown AFTER the database-driven function list, same placement as the other modules' VIN cards.
    rawHtmlEnd = `
      <div class="actuator-row-card spc-fn" id="spc-rad-vin">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('rad-vin',88)"><span><strong>VIN write (Radio)</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-rad-vin-body" style="display:none">
          <div class="spc-state" id="rad-vin-cur">Current VIN: not read</div>
          <div class="spc-fields"><label>New VIN (17 characters)<input type="text" class="input-dark" id="rad-vin-in" placeholder="17-character VIN" maxlength="17" inputmode="latin" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false"></label></div>
          <div class="spc-btns">
            <button class="btn btn-secondary btn-xs" onclick="vinCardRead('rad-vin')"><span>Read</span></button>
            <button class="btn btn-primary btn-xs" onclick="vinCardWrite('rad-vin')"><span>Write</span></button>
          </div>
          <div class="spc-hint">Used after a radio module swap to restore the original VIN. The write still needs the radio's captured seed/key (rad_special.cpp) to unlock - an unrecognised seed is reported so it can be captured.</div>
        </div>
      </div>`;
  } else if (spcIsEcm()) {
    // TPS reset, Clear adaptations and VIN write: one-shot UDS exchanges with nothing for the operator to do
    // mid-sequence, so plain Run / Read+Write actions here instead of the multi-step guided-procedure popup.
    // Shown AFTER the database-driven function list (rawHtmlEnd), not before it.
    rawHtmlEnd = `
      <div class="actuator-row-card spc-fn" id="spc-ecm-tps">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('ecm-tps',93)"><span><strong>TPS reset / throttle relearn</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-ecm-tps-body" style="display:none">
          <div class="spc-hint">Resets the throttle-position adaptation and relearns idle. Engine off, ignition on.</div>
          <div class="spc-btns"><button class="btn btn-primary btn-xs" onclick="ecmTpsResetRun()"><span>Run</span></button></div>
        </div>
      </div>
      <div class="actuator-row-card spc-fn" id="spc-ecm-relearn">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('ecm-relearn',92)"><span><strong>Clear adaptations + relearn</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-ecm-relearn-body" style="display:none">
          <div class="spc-hint">Clears stored adaptations so they relearn on the next start. Engine off, ignition on.</div>
          <div class="spc-btns"><button class="btn btn-primary btn-xs" onclick="ecmClearAdaptRun()"><span>Run</span></button></div>
        </div>
      </div>
      <div class="actuator-row-card spc-fn" id="spc-ecm-vin">
        <button type="button" class="spc-head" onclick="ecmSpcToggle('ecm-vin',94)"><span><strong>VIN write (ECM)</strong></span><span class="spc-caret">&#9656;</span></button>
        <div class="actuator-controls" id="spc-ecm-vin-body" style="display:none">
          <div class="spc-state" id="ecm-vin-cur">Current VIN: not read</div>
          <div class="spc-fields"><label>New VIN (17 characters)<input type="text" class="input-dark" id="ecm-vin-in" placeholder="17-character VIN" maxlength="17" inputmode="latin" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false"></label></div>
          <div class="spc-btns">
            <button class="btn btn-secondary btn-xs" onclick="vinCardRead('ecm-vin')"><span>Read</span></button>
            <button class="btn btn-primary btn-xs" onclick="vinCardWrite('ecm-vin')"><span>Write</span></button>
          </div>
          <div class="spc-hint">Used after an ECM swap to restore the original VIN.</div>
        </div>
      </div>`;
  }
  // ABS has only guided procedures (nothing with a readable current value), so no Read all / Save all there.
  // LHC has a single function (Cruise / Push-to-Talk side) - not worth a bulk read/save bar either.
  const allBar = (spcIsAbs() || spcIsLhc()) ? '' : `
    <div class="spc-btns" id="spc-allbar" style="margin:0 0 8px">
      <button class="btn btn-secondary btn-xs" id="spc-readall" onclick="spcReadAll()"><span>Read all</span></button>
      <button class="btn btn-secondary btn-xs" id="spc-saveall" onclick="spcSaveAll()" disabled><span>Save all</span></button>
    </div>`;
  spcReadAllDone = false;
  list.innerHTML = allBar + rawHtml + cat.functions.map(funcDef => {
    const id = 'spc-' + funcDef.key;
    let body = '';
    if (funcDef.type === 8) {
      body = `<div class="spc-state" id="${id}-val">not read</div>
        <div class="spc-btns"><button class="btn btn-secondary btn-xs" onclick="ecmSpcTpmsConfigRead('${funcDef.key}')"><span>Read status</span></button></div>`;
    } else if (funcDef.type === 7) {
      body = `${funcDef.warn ? `<div class="spc-hint spc-warn">${spcEsc(funcDef.warn)}</div>` : ''}
        <div class="spc-state" id="${id}-val">not read</div>
        <div class="spc-fields">
          <label>Front sensor ID<input type="text" class="input-dark" id="${id}-front" placeholder="AA-BB-CC-DD" maxlength="11"></label>
          <label>Rear sensor ID<input type="text" class="input-dark" id="${id}-rear" placeholder="AA-BB-CC-DD" maxlength="11"></label>
        </div>
        <div class="spc-btns">
          <button class="btn btn-secondary btn-xs" onclick="ecmSpcTpmsSensorRead('${funcDef.key}')"><span>Read</span></button>
          <button class="btn btn-primary btn-xs" onclick="ecmSpcTpmsSensorWriteConfirm('${funcDef.key}')"><span>Assign</span></button>
        </div>
        <div class="spc-hint">Sensor ID is printed on the TPMS sensor body, as 4 hex byte pairs (e.g. AA-BB-CC-DD).</div>`;
    } else if (funcDef.type === 2) {
      body = `<div class="spc-state" id="${id}-val">state: not read</div>
        <div class="spc-btns">
        <button class="btn btn-secondary btn-xs" onclick="ecmSpcRead('${funcDef.key}')"><span>Read</span></button>
        <button class="btn btn-primary btn-xs" onclick="ecmSpcRun('${funcDef.key}',1)"><span>Enable</span></button>
        <button class="btn btn-primary btn-xs" onclick="ecmSpcRun('${funcDef.key}',0)"><span>Disable</span></button>
        <button class="btn btn-secondary btn-xs" onclick="ecmSpcRestore('${funcDef.key}')"><span>Restore original</span></button></div>`;
    } else if (funcDef.type === 6) {
      body = `${funcDef.warn ? `<div class="spc-hint spc-warn">${spcEsc(funcDef.warn)}</div>` : ''}
        <div class="spc-state" id="${id}-val">Current: not read</div>
        <div class="spc-fields"><label>New value<select class="input-dark" id="${id}-sel">${(funcDef.opts || []).map((t, i) => `<option value="${i}">${spcEsc(t)}</option>`).join('')}</select></label></div>
        <div class="spc-btns">
        <button class="btn btn-secondary btn-xs" onclick="ecmSpcRead('${funcDef.key}')"><span>Read</span></button>
        <button class="btn btn-primary btn-xs" onclick="ecmSpcApply('${funcDef.key}')"><span>Apply</span></button>
        <button class="btn btn-secondary btn-xs" onclick="ecmSpcRestore('${funcDef.key}')"><span>Restore original</span></button></div>`;
    } else if (funcDef.type === 1) {
      body = `<div class="spc-state" id="${id}-val">idle: not read</div>
        <div class="spc-hint" id="${id}-live"></div>
        <div class="spc-fields"><label>Idle speed (rpm)
          <div class="spc-stepper">
            <button type="button" class="btn btn-secondary spc-step-btn" onclick="ecmSpcIdleStep('${funcDef.key}',-1)" aria-label="decrease">&minus;</button>
            <input type="number" inputmode="numeric" class="input-dark" id="${id}-in" min="${funcDef.min}" max="${funcDef.max}" step="${funcDef.step}" value="952" onchange="ecmSpcIdleSnapField('${funcDef.key}')">
            <button type="button" class="btn btn-secondary spc-step-btn" onclick="ecmSpcIdleStep('${funcDef.key}',1)" aria-label="increase">+</button>
          </div></label></div>
        <div class="spc-btns">
        <button class="btn btn-secondary btn-xs" onclick="ecmSpcRead('${funcDef.key}')"><span>Read</span></button>
        <button class="btn btn-primary btn-xs" onclick="ecmSpcSetIdle('${funcDef.key}')"><span>Set idle speed</span></button></div>
        <div class="spc-hint">Range ${funcDef.min}&ndash;${funcDef.max} rpm in ${funcDef.step} rpm steps; a typed value is rounded to the nearest step before writing. Engine must be running and at operating temperature.</div>`;
    } else if (funcDef.type === 3) {
      body = `<div class="spc-btns"><button class="btn btn-primary btn-xs" onclick="ecmSpcRunConfirm('${funcDef.key}','Reset air-fuel values? Learned fuel trims are cleared and relearned while riding.')"><span>Run (${funcDef.delay} s)</span></button></div>`;
    } else if (funcDef.type === 4) {
      body = `<div class="spc-hint">Engine off, ignition on. After the sequence, attempt a normal start once.</div>
        <div class="spc-btns"><button class="btn btn-primary btn-xs" onclick="ecmSpcRunConfirm('${funcDef.key}','Start the security module pairing (password learn)?')"><span>Start pairing</span></button></div>`;
    } else if (funcDef.type === 9) {
      const procId = funcDef.proc || funcDef.key;
      body = `<div class="spc-hint">Each step appears in a pop-up with on-screen instructions. Keep the bike on a stand, engine off, ignition on.</div>
        <div class="spc-btns"><button class="btn btn-primary btn-xs" id="proc-start-${funcDef.key}" onclick="procStart('${procId}','${funcDef.key}')"><span>Start</span></button></div>`;
    } else if (funcDef.type === 5) {
      body = `<div class="spc-state" id="${id}-val">calibration value: not read</div>
        <div class="spc-fields">
          <label>Speedometer<input type="number" inputmode="numeric" class="input-dark" id="${id}-sp" min="30" max="130" oninput="ecmSpcSpeedoCalc('${funcDef.key}')"></label>
          <label>GPS<input type="number" inputmode="numeric" class="input-dark" id="${id}-gps" min="30" max="130" oninput="ecmSpcSpeedoCalc('${funcDef.key}')"></label>
          <label>New value<input type="number" inputmode="numeric" class="input-dark" id="${id}-in" min="${funcDef.min}" max="${funcDef.max}"></label>
        </div>
        <div class="spc-btns">
          <button class="btn btn-secondary btn-xs" onclick="ecmSpcRead('${funcDef.key}')"><span>Read</span></button>
          <button class="btn btn-primary btn-xs" onclick="ecmSpcRun('${funcDef.key}',document.getElementById('${id}-in').value)"><span>Write</span></button>
        </div>
        <div class="spc-hint">Suggested value = current &times; GPS &divide; speedometer (an estimate &mdash; the database has no formula). Range ${funcDef.min}&ndash;${funcDef.max}. Check the speedometer against GPS afterwards.</div>`;
    } else {
      body = '<div class="spc-hint">Not supported yet.</div>';
    }
    return `<div class="actuator-row-card spc-fn" id="${id}">
      <button type="button" class="spc-head" onclick="ecmSpcToggle('${funcDef.key}',${funcDef.type})"><span><strong>${spcEsc(funcDef.name)}</strong></span><span class="spc-caret">&#9656;</span></button>
      <div class="actuator-controls" id="${id}-body" style="display:none">
        <div class="spc-hint">${spcEsc(funcDef.desc)}</div>${funcDef.note ? `<div class="spc-hint">${spcEsc(funcDef.note)}</div>` : ''}
        ${body}</div></div>`;
  }).join('') + rawHtmlEnd;
}

// Collapsed-by-default special functions: entering a module no longer reads every value (too slow on a
// long list). Each function is a button; opening it reads only that function's current state, once.
function ecmSpcToggle(key, type) {
  const card = document.getElementById('spc-' + key);
  const body = document.getElementById('spc-' + key + '-body');
  if (!card || !body) return;
  const isHidden = getComputedStyle(body).display === 'none';
  body.style.display = isHidden ? 'block' : 'none';
  card.classList.toggle('spc-open', isHidden);
  if (isHidden && !card.dataset.read) { card.dataset.read = '1'; ecmSpcAutoRead(key, type); }
}

// Read the current state for the just-opened function (readable types only; actions/procedures don't read).
function ecmSpcAutoRead(key, type) {
  if (type === 99) { ecmSpcReadBoost(); return; }        // BCM Anti-theft PIN card
  if (type === 98) { fobStatusRead(); return; }          // BCM key-FOB status card
  if (type === 96) { fob1Read(); return; }               // BCM key-FOB assignment (1 FOB)
  if (type === 95) { fob2Read(); return; }               // BCM key-FOB assignment (2 FOBs)
  if (type === 97) { vehicleInfoRead(); return; }        // SPDO odometer & VIN card
  if (type === 94) { vinCardRead('ecm-vin'); return; }   // ECM VIN write card
  if (type === 91) { spdoIdRead(); return; }             // SPDO identity blocks (0157/0158)
  if (type === 90) { vinCardRead('spdo-vin'); return; }  // SPDO VIN write card
  if (type === 89) { vinCardRead('abs-vin'); return; }   // ABS VIN write card
  if (type === 88) { vinCardRead('rad-vin'); return; }   // RAD VIN write card
  if (type === 8) { ecmSpcTpmsConfigRead(key); return; } // TPMS status
  if (type === 7) { ecmSpcTpmsSensorRead(key); return; } // TPMS sensor IDs
  if (type === 1 || type === 2 || type === 5 || type === 6) ecmSpcRead(key, true); // idle / on-off / speedo-cal / option
  // types 3, 4, 9 are one-shot actions / guided procedures - nothing to pre-read
}

function ecmSpcTpmsConfigRead(key) {
  ecmSpcPost('tpms11', '').then(result => {
    if (!result) return;
    spcMsg(result.msg, result.ok);        // inline status line only - no popup on Read (result goes in the value line)
    const statusValueEl = document.getElementById('spc-' + key + '-val');
    if (!statusValueEl) return;
    statusValueEl.innerHTML = result.ok
      ? `<span class="spc-ok">OK</span> &mdash; raw status byte: 0x${(result.byte || 0).toString(16).toUpperCase().padStart(2, '0')}`
      : `<span class="spc-err">Error</span> &mdash; ${spcEsc(result.msg || 'read failed')}`;
  });
}

function ecmSpcTpmsSensorRead(key) {
  ecmSpcPost('tpms12/read', '').then(result => {
    if (!result) return;
    spcMsg(result.msg, result.ok);        // inline status line only - no popup on Read (result goes in the value line)
    const statusValueEl = document.getElementById('spc-' + key + '-val');
    if (!statusValueEl) return;
    if (result.ok) {
      statusValueEl.innerHTML = `<span class="spc-ok">OK</span> &mdash; front: ${spcEsc(result.front)}, rear: ${spcEsc(result.rear)}`;
      const frontInputEl = document.getElementById(id2(key, 'front')); if (frontInputEl && !frontInputEl.value) frontInputEl.value = result.front;
      const rearInputEl = document.getElementById(id2(key, 'rear')); if (rearInputEl && !rearInputEl.value) rearInputEl.value = result.rear;
    } else {
      statusValueEl.innerHTML = `<span class="spc-err">Error</span> &mdash; ${spcEsc(result.msg || 'read failed')}`;
    }
  });
}

function id2(key, suffix) { return 'spc-' + key + '-' + suffix; }

async function ecmSpcTpmsSensorWriteConfirm(key) {
  if (!(await hdConfirm('Do you really want to assign Front and Rear Sensor ID?', 'Assign Sensor ID'))) return;
  const front = (document.getElementById(id2(key, 'front')) || {}).value || '';
  const rear = (document.getElementById(id2(key, 'rear')) || {}).value || '';
  ecmSpcPost('tpms12/write', '', undefined, `&front=${encodeURIComponent(front)}&rear=${encodeURIComponent(rear)}&confirm=1`).then(result => {
    if (!result) return;
    spcMsg(result.msg, result.ok);
    hdAlert(result.msg, result.ok);
    const statusValueEl = document.getElementById('spc-' + key + '-val');
    if (statusValueEl) statusValueEl.innerHTML = result.ok ? '<span class="spc-ok">OK</span> &mdash; written' : `<span class="spc-err">Error</span> &mdash; ${spcEsc(result.msg || 'write failed')}`;
  });
}

// PIN read/change (BCM DID 0141, shown under the "Anti-theft PIN" card label - boostLabel()). The PIN is
// 5 digits, EACH DIGIT 1-9 (0 is never a valid PIN digit, so it is stripped live here, rejected with
// "Input number is out of range, valid range is 1 - 9"). Read shows the current PIN as
// the session's "Original" (pinOrig, captured once, same pattern as fobOrig below) so Apply's confirmation
// and the final success message can show "PIN <old> Change to <new>".
let pinOrig = null;
function pinValueInput(el) {
  const before = el.value;
  const hadInvalid = /[^1-9]/.test(before);   // a 0, or any non-digit, was present before stripping
  let v = before.replace(/[^1-9]/g, '');
  if (v.length > 5) v = v.slice(0, 5);
  el.value = v;
  if (hadInvalid) {
    // The invalid character (0 is never a valid PIN digit) was silently dropped above - tell the operator
    // why, instead of leaving them wondering why nothing appeared.
    spcMsg('Input number is out of range, valid range is 1 - 9', false);
  }
}

function ecmSpcBoostShow(result) {
  const statusEl = document.getElementById('spc-boost-status');
  const valueEl = document.getElementById('spc-boost-val');
  if (!statusEl) return;
  if (result.ok) {
    if (pinOrig === null) pinOrig = result.value || '';   // session-original, captured once (like fobOrig)
    statusEl.textContent = `Current (Original): ${result.value || '--'}`;
    // Same as every other special-function Read: prefill "New value" with what was just read, so it's
    // obvious what's there and the operator can edit from it instead of starting blank.
    if (valueEl) valueEl.value = result.value || '';
  } else {
    statusEl.innerHTML = `Current (Original): <span class="spc-err">${spcEsc(result.msg || 'read failed')}</span>`;
    if (valueEl) valueEl.value = '';
  }
}

function ecmSpcReadBoost() {
  // No popup on Read: the value (or the error) is shown in the Current line by ecmSpcBoostShow.
  const statusEl = document.getElementById('spc-boost-status');
  const valueEl = document.getElementById('spc-boost-val');
  if (statusEl) statusEl.textContent = 'Current (Original): reading...';
  if (valueEl) valueEl.value = '';
  ecmSpcPost('boost', '').then(result => { if (!result) return; spcMsg(result.msg, result.ok); ecmSpcBoostShow(result); });
}

async function ecmSpcApplyBoost() {
  const valueEl = document.getElementById('spc-boost-val');
  const digits = valueEl ? valueEl.value.trim() : '';
  // Each digit must be 1-9 (never 0) - caught here before anything reaches the bus.
  if (digits.length !== 5 || /0/.test(digits) || !/^[1-9]{5}$/.test(digits)) {
    spcMsg('Input number is out of range, valid range is 1 - 9', false); return;
  }
  const oldPin = pinOrig !== null ? pinOrig : '(not read yet)';
  if (!(await hdConfirm(`${boostLabel()} ${oldPin} Change to ${digits}?`, 'Type PIN'))) return;
  hdWait(`Writing the new PIN to the BCM (${boostLabel()})...`, 'Please wait');
  const result = await ecmSpcPost('boost/apply', '', undefined, `&value=${encodeURIComponent(digits)}`);
  hdWaitClose();
  if (!result) return;
  spcMsg(result.msg, result.ok);
  await hdAlert(result.ok ? `${boostLabel()} was Change to ${digits}` : result.msg, result.ok);
  ecmSpcBoostShow(result);
}

async function ecmSpcRestoreBoost() {
  if (!(await hdConfirm(`Write the original ${boostLabel()} value (saved before the first change in this session) back?`, 'Restore Original Value'))) return;
  hdWait(`Restoring the original ${boostLabel()} value...`, 'Please wait');
  const result = await ecmSpcPost('boost/restore', '');
  hdWaitClose();
  if (!result) return;
  spcMsg(result.msg, result.ok);
  await hdAlert(result.msg, result.ok);
  ecmSpcBoostShow(result);
}

function ecmSpcBusy(busyState) {
  ecmSpc.busy = busyState;
  document.querySelectorAll('#ecmspc-list button').forEach(buttonElement => { buttonElement.disabled = busyState; });
}

function ecmSpcPost(path, key, value, extra) {
  if (ecmSpc.busy) return Promise.resolve(null);
  ecmSpcBusy(true);
  spcMsg(`Working... (talking to the ${spcModuleName()})`, true);
  let url = `${ecmSpc.base}/${path}?key=${encodeURIComponent(key)}`;
  if (value !== undefined && value !== null) url += `&value=${encodeURIComponent(value)}`;
  if (extra) url += extra;
  return fetch(url, { method: 'POST', cache: 'no-store' })
    .then(response => response.json())
    .catch(() => { spcMsg('No response from the ESP32', false); return null; })
    .then(result => { ecmSpcBusy(false); return result; });
}

function ecmSpcShow(key, result) {
  // Every call here comes from an explicit read (auto-read-on-open, the per-function Read button, or the
  // refresh-read right after a successful Apply/Restore) - never from passive/background polling - so the
  // "New value" selector or input is always re-synced to what was actually just read, even if the user had
  // already changed it or read it before. 'touched' is still set afterwards so other code (e.g. ecmSpcApply)
  // can tell the field has a real value, but it no longer gates whether a fresh read is applied here.
  const element = document.getElementById('spc-' + key + '-val');
  if (!element || !result || !result.ok) return;
  ecmSpc.cur[key] = result;
  if (result.text !== undefined) {
    element.textContent = 'Current: ' + result.text + (result.changed ? '  (changed in this session)' : '');
    const selectElement = document.getElementById('spc-' + key + '-sel');
    if (selectElement) { selectElement.value = String(result.option); selectElement.dataset.touched = '1'; }
  } else if (result.enabled !== undefined) element.textContent = 'state: ' + (result.enabled ? 'ENABLED' : 'disabled');
  else if (result.idle !== undefined) {
    // Idle speed itself goes in the exported ".spc-state" line; the live engine rpm/coolant temp alongside it
    // are context for setting the idle speed (is the engine running yet, is it warmed up), not a saved value
    // of this function - they get their own non-exported line (see spcCardValues(), which only reads .spc-state).
    element.textContent = `idle: ${result.idle} rpm`;
    const liveElement = document.getElementById('spc-' + key + '-live');
    if (liveElement) liveElement.textContent = `Live: engine ${result.rpm} rpm, coolant ${result.temp} °C`;
    const inputElement = document.getElementById('spc-' + key + '-in');
    if (inputElement) { inputElement.value = result.idle; inputElement.dataset.touched = '1'; }
  } else if (result.value !== undefined) {
    element.textContent = 'calibration value: ' + result.value;
    const inputElement = document.getElementById('spc-' + key + '-in');
    if (inputElement) { inputElement.value = result.value; inputElement.dataset.touched = '1'; }
  }
}

// Report an operation result: inline banner + an acknowledge popup. `silent` skips the popup, used for the
// follow-up refresh-read after a run/restore so the user only gets one popup per action they took.
function ecmSpcReport(result, silent) {
  spcMsg(result.msg, result.ok);
  if (!silent) hdAlert(result.msg, result.ok);
}

// ----------------------------------------------------------------------------
// Auto read-all on entry: when the special-functions page opens, read every function that has a current
// value and fill it in, so the user sees the live state without clicking Read on each. While it runs, all
// controls are disabled, each pending function shows a "reading" spinner in its value line, and a read error
// is shown there (in red) instead of a popup. Runs sequentially - each read opens and closes its own session.
// ----------------------------------------------------------------------------
let ecmSpcAutoReading = false;
const SPC_READABLE_TYPES = [1, 2, 5, 6, 7, 8];   // function types that have a current value to read

function spcStateEl(rowKey) {
  return document.getElementById('spc-' + rowKey + '-val') || document.getElementById('spc-' + rowKey + '-status');
}
function spcSetReading(rowKey) {
  const el = spcStateEl(rowKey);
  if (el) { el.className = 'spc-state'; el.innerHTML = '<span class="spc-reading">reading</span>'; }
}
function spcSetError(rowKey, msg) {
  const el = spcStateEl(rowKey);
  if (el) { el.className = 'spc-state'; el.innerHTML = `<span class="spc-err">${spcEsc(msg || 'read failed')}</span>`; }
}
function ecmSpcSetListDisabled(disabled) {
  document.querySelectorAll('#ecmspc-list button, #ecmspc-list input, #ecmspc-list select').forEach(el => { el.disabled = disabled; });
}
// Fetch without the global busy toggle or banner/popup - used only by the auto-read loop.
function ecmSpcPostSilent(path, key, extra) {
  let url = `${ecmSpc.base}/${path}?key=${encodeURIComponent(key || '')}`;
  if (extra) url += extra;
  return fetch(url, { method: 'POST', cache: 'no-store' }).then(response => response.json()).catch(() => null);
}

async function ecmSpcReadOneAuto(funcDef) {
  const key = funcDef.key;
  let result;
  if (funcDef.type === 8) result = await ecmSpcPostSilent('tpms11', '');
  else if (funcDef.type === 7) result = await ecmSpcPostSilent('tpms12/read', '');
  else result = await ecmSpcPostSilent('read', key);
  if (!result) { spcSetError(key, 'no response from the ESP32'); return; }
  if (!result.ok) { spcSetError(key, result.msg); return; }
  if (funcDef.type === 8) {
    const el = spcStateEl(key);
    if (el) el.innerHTML = `<span class="spc-ok">OK</span> &mdash; raw status byte: 0x${(result.byte || 0).toString(16).toUpperCase().padStart(2, '0')}`;
  } else if (funcDef.type === 7) {
    const el = spcStateEl(key);
    if (el) el.innerHTML = `<span class="spc-ok">OK</span> &mdash; front: ${spcEsc(result.front)}, rear: ${spcEsc(result.rear)}`;
    const frontInputEl = document.getElementById(id2(key, 'front')); if (frontInputEl && !frontInputEl.value) frontInputEl.value = result.front;
    const rearInputEl = document.getElementById(id2(key, 'rear')); if (rearInputEl && !rearInputEl.value) rearInputEl.value = result.rear;
  } else {
    ecmSpcShow(key, result);
  }
}

async function ecmSpcReadBoostAuto() {
  const result = await ecmSpcPostSilent('boost', '');
  if (!result) { spcSetError('boost', 'no response from the ESP32'); return; }
  if (!result.ok) { spcSetError('boost', result.msg); return; }
  ecmSpcBoostShow(result);
}

async function ecmSpcReadAll() {
  const fns = (ecmSpc.cat && ecmSpc.cat.functions) || [];
  const readable = fns.filter(f => SPC_READABLE_TYPES.indexOf(f.type) !== -1);
  const hasBoost = spcIsBcm() && document.getElementById('spc-boost');
  const total = readable.length + (hasBoost ? 1 : 0);
  if (total === 0) return;

  ecmSpcAutoReading = true;
  ecmSpcSetListDisabled(true);
  readable.forEach(f => spcSetReading(f.key));
  if (hasBoost) spcSetReading('boost');

  let done = 0;
  for (const f of readable) {
    if (!ecmSpc.open) { ecmSpcAutoReading = false; return; }   // user left the page - stop
    spcMsg(`Reading current values... (${++done}/${total})`, true);
    await ecmSpcReadOneAuto(f);
  }
  if (hasBoost && ecmSpc.open) {
    spcMsg(`Reading current values... (${++done}/${total})`, true);
    await ecmSpcReadBoostAuto();
  }

  ecmSpcAutoReading = false;
  if (!ecmSpc.open) return;
  ecmSpcSetListDisabled(false);
  spcMsg('Current values loaded. Read, change or restore any function.', true);
}

// ----------------------------------------------------------------------------
// "Read all" / "Save all" (every special-functions menu). Read all opens every card and reads every current
// value (catalog types + Boost via ecmSpcReadAll, plus the custom BCM/SPDO cards). Save all - enabled only
// after a successful Read all - downloads a .txt with the module's ECU identification header followed by each
// function's name and its current value. The ECU header is read from the bike once per session and cached.
// ----------------------------------------------------------------------------
let spcReadAllDone = false;
let spcEcuInfoCache = {};

function spcModIdHex() { return spcIsBcm() ? '0x7E2' : (spcIsAbs() ? '0x7E1' : (spcIsSpdo() ? '0x7F2' : (spcIsRad() ? '0x7F1' : '0x7E0'))); }

async function spcReadAll() {
  const list = document.getElementById('ecmspc-list');
  if (!list) return;
  const readBtn = document.getElementById('spc-readall'), saveBtn = document.getElementById('spc-saveall');
  spcReadAllDone = false;
  if (saveBtn) saveBtn.disabled = true;
  if (readBtn) readBtn.disabled = true;
  // open every card so values are visible as they fill
  list.querySelectorAll('.spc-fn').forEach(card => {
    const body = card.querySelector('.actuator-controls');
    if (body) body.style.display = 'block';
    card.classList.add('spc-open');
    card.dataset.read = '1';
  });
  // 1) catalog readable types + Boost (own spinners + inline errors, no popups)
  await ecmSpcReadAll();
  if (!ecmSpc.open) return;
  // 2) custom cards that are not part of the module catalog
  if (spcIsBcm()) {
    // One BCM read serves the FOB-status card and both assignment cards (fobReadAll), instead of reading
    // the same serials three separate times during Read all.
    if (document.getElementById('spc-fob1') || document.getElementById('spc-fob2') || document.getElementById('spc-fobread')) {
      spcMsg('Reading key FOB assignment...', true);
      await fobReadAll();
    }
  } else if (spcIsSpdo()) {
    if (document.getElementById('spc-vehinfo')) { spcMsg('Reading odometer & VIN...', true); await vehicleInfoRead(); }
    if (document.getElementById('spc-spdo-vin')) { spcMsg('Reading VIN...', true); await vinCardRead('spdo-vin'); }
    if (document.getElementById('spc-spdo-idblocks')) { spcMsg('Reading identity blocks...', true); await spdoIdRead(); }
  } else if (spcIsRad()) {
    if (document.getElementById('spc-rad-vin')) { spcMsg('Reading VIN...', true); await vinCardRead('rad-vin'); }
  } else if (spcIsEcm()) {
    if (document.getElementById('spc-ecm-vin')) { spcMsg('Reading VIN...', true); await vinCardRead('ecm-vin'); }
  }
  spcReadAllDone = true;
  if (readBtn) readBtn.disabled = false;
  if (saveBtn) saveBtn.disabled = false;
  spcMsg('All current values read. You can now Save all to a text file.', true);
}

// Read the module's ECU identification (same source as the "Read ECU information" button). Returns {items:[{label,value}]}.
async function spcFetchEcuInfo(modId) {
  const out = { items: [] };
  try {
    const planResp = await fetch('/api/ecu/info/plan?id=' + encodeURIComponent(modId), { method: 'POST', cache: 'no-store' });
    let plan = (planResp.status !== 404) ? await planResp.json() : null;
    if (plan && plan.ok && plan.items) {
      for (let i = 0; i < plan.items.length; i++) {
        let value = 'N/A';
        for (let a = 0; a < 2; a++) {
          try { const r = await fetch('/api/ecu/info/item?id=' + encodeURIComponent(modId) + '&i=' + i, { method: 'POST', cache: 'no-store' }); const d = await r.json(); if (d && d.ok) { value = d.value || 'N/A'; break; } } catch (e) { /* retry */ }
          await sleepMs(80);
        }
        out.items.push({ label: plan.items[i], value });
      }
      return out;
    }
  } catch (e) { /* fall back */ }
  const rows = [['VIN', '0xF1EF'], ['Parts Number', '0xF1EA'], ['Calibration ID', '0xF1ED'], ['Homologation ID', '0xF1EE']];
  for (const row of rows) { const d = await fetchSingleDidWithRetry(modId, row[1]); out.items.push({ label: row[0], value: (d && d.value) || 'N/A' }); }
  return out;
}

// Align the value column: pad the label with dots to a fixed width so every "Current: ..." lines up. A label
// at/over the column just gets two spaces (rare long names like "Power lock switch (saddle bags / trunk)").
const SPC_LABEL_COL = 42;
function spcPadLabel(s) {
  s = String(s);
  if (s.length >= SPC_LABEL_COL) return s + '  ';
  return s + ' ' + '.'.repeat(SPC_LABEL_COL - s.length - 1) + ' ';
}
// Transient / placeholder state text that should never be saved.
const SPC_SKIP_STATE = /^(reading(\.{0,3}|…)?|not read|not assigned|—|–|-|\(none\))$/i;
// Pull the real value line(s) out of a card: turn <br> into separate lines, drop tags, collapse whitespace,
// and drop spinner/placeholder tokens (e.g. a leftover "reading").
function spcCardValues(card) {
  const out = [];
  card.querySelectorAll('.spc-state').forEach(s => {
    const txt = spcAsciiSafe(s.innerHTML.replace(/<br\s*\/?>/gi, '\n').replace(/<[^>]+>/g, '')
      .replace(/&amp;/g, '&').replace(/&mdash;/g, '-').replace(/&middot;/g, '-').replace(/&rarr;/g, '->'));
    txt.split('\n').forEach(line => {
      line = line.trim().replace(/\s+/g, ' ');
      if (line && !SPC_SKIP_STATE.test(line)) out.push(line);
    });
  });
  return out;
}
// Append "label .... value" for a short single value, or a title line + indented values for long/multi.
// A one-shot action (TPS reset, Clear adaptations, a guided procedure, ...) has nothing to read - it is left
// out of the file entirely rather than printed with a placeholder, since there is no value to save.
function spcEmitKV(lines, title, parts) {
  if (parts.length === 0) return;
  if (parts.length === 1 && title.length < SPC_LABEL_COL) { lines.push(spcPadLabel(title) + parts[0]); return; }
  lines.push(title + ':');
  parts.forEach(p => lines.push('    ' + p));
}
// Replace characters that some plain-text viewers render as boxes/question marks with ASCII equivalents.
function spcAsciiSafe(s) { return String(s).replace(/[‒-―−]/g, '-').replace(/°/g, 'deg').replace(/[‘’]/g, "'").replace(/[“”]/g, '"'); }
function spcStamp() { const d = new Date(), p = n => String(n).padStart(2, '0'); return d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + '-' + p(d.getHours()) + p(d.getMinutes()); }
function spcDownloadText(name, text) {
  const blob = new Blob([text], { type: 'text/plain' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a'); a.href = url; a.download = name; document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(url); a.remove(); }, 500);
}

async function spcSaveAll() {
  if (!spcReadAllDone) { spcMsg('Read all values first (press Read all).', false); return; }
  const modName = spcModuleName(), modId = spcModIdHex();
  const saveBtn = document.getElementById('spc-saveall'), lbl = saveBtn && saveBtn.querySelector('span');
  if (saveBtn) saveBtn.disabled = true;
  if (lbl) lbl.textContent = 'Saving...';
  let ecu = spcEcuInfoCache[modId];
  if (!ecu) { spcMsg('Reading ECU information for the file header...', true); ecu = await spcFetchEcuInfo(modId); spcEcuInfoCache[modId] = ecu; }

  const lines = [];
  lines.push('HD diagnostic tool - ' + modName + ' special functions');
  lines.push('Module       : ' + modName + ' (' + modId + ')');
  lines.push('Saved        : ' + new Date().toLocaleString());
  lines.push('');
  lines.push('== ECU identification ==');
  if (ecu && ecu.items && ecu.items.length) ecu.items.forEach(it => lines.push(spcPadLabel(it.label) + spcAsciiSafe(it.value)));
  else lines.push('(ECU identification not available)');
  lines.push('');
  lines.push('== Special functions - current values ==');
  document.querySelectorAll('#ecmspc-list .spc-fn').forEach(card => {
    const head = card.querySelector('.spc-head strong');
    const title = head ? head.textContent.trim() : '(function)';
    const id = card.id || '';
    // The Key FOB assignment cards are programming tools - their "current" just repeats Key FOB status, so
    // don't dump the serials again here (consolidate: the serials live under "Key FOB status" only).
    if (id === 'spc-fob1' || id === 'spc-fob2') { lines.push(spcPadLabel(title) + '(programming tool)'); return; }
    spcEmitKV(lines, title, spcCardValues(card));
  });
  const text = lines.join('\r\n') + '\r\n';
  const fname = 'hd-' + modName.toLowerCase() + '-special-' + spcStamp() + '.txt';
  spcDownloadText(fname, text);
  if (saveBtn) saveBtn.disabled = false;
  if (lbl) lbl.textContent = 'Save all';
  spcMsg('Saved ' + fname, true);
}

function ecmSpcRead(key) {
  // Read never pops up (per operator request): the value or the error goes into the "Current:" line.
  ecmSpcPost('read', key).then(result => {
    if (!result) return;
    spcMsg(result.msg, result.ok);
    if (result.ok) {
      // An explicit Read click always syncs the "New value" selector to what was actually read, even if the
      // user had already changed it - clearing 'touched' first lets ecmSpcShow() re-apply result.option.
      const selectElement = document.getElementById('spc-' + key + '-sel');
      if (selectElement) selectElement.dataset.touched = '';
      const inputElement = document.getElementById('spc-' + key + '-in');
      if (inputElement) inputElement.dataset.touched = '';
      ecmSpcShow(key, result);
    }
    else { const el = document.getElementById('spc-' + key + '-val'); if (el) el.innerHTML = `<span class="spc-err">${spcEsc(result.msg || 'read failed')}</span>`; }
  });
}

function ecmSpcRun(key, value) {
  ecmSpcPost('run', key, value).then(result => {
    if (!result) return;
    ecmSpcReport(result);
    if (result.ok) {
      const funcDef = (ecmSpc.cat.functions || []).find(funcEntry => funcEntry.key === key);
      if (funcDef && (funcDef.type === 2 || funcDef.type === 1 || funcDef.type === 5)) ecmSpcRead(key, true);
      if (funcDef && funcDef.type === 3) ecmSpcWatch();
    }
  });
}

async function ecmSpcApply(key) {
  const funcDef = (ecmSpc.cat.functions || []).find(funcEntry => funcEntry.key === key);
  const selectElement = document.getElementById('spc-' + key + '-sel');
  if (!funcDef || !selectElement) return;
  const label = (funcDef.opts || [])[parseInt(selectElement.value, 10)] || '';
  const confirmMsg = `Set to: ${label}${funcDef.warn ? '\n\n' + funcDef.warn : ''}\n\nWrite this value to the ${spcModuleName()}?`;
  if (!(await hdConfirm(confirmMsg, funcDef.name))) return;
  ecmSpcPost('run', key, selectElement.value, funcDef.warn ? '&confirm=1' : '').then(result => {
    if (!result) return;
    ecmSpcReport(result);
    if (result.ok) { selectElement.dataset.touched = ''; ecmSpcShow(key, result); }
  });
}

async function ecmSpcRunConfirm(key, text) {
  if (!(await hdConfirm(text, 'Confirm'))) return;
  ecmSpcPost('run', key, 1, '&confirm=1').then(result => {
    if (!result) return;
    const funcDef = (ecmSpc.cat.functions || []).find(funcEntry => funcEntry.key === key);
    // For a timed watch (type 3) the real result comes when the watch finishes, so don't popup now.
    ecmSpcReport(result, result.ok && funcDef && funcDef.type === 3);
    if (result.ok && funcDef && funcDef.type === 3) ecmSpcWatch();
  });
}

// ---- ECM standalone actions (TPS reset, Clear adaptations, VIN write) - plain Run / Read+Write, each with
// its own confirmation popup, same as every other one-shot action here. ----
async function ecmTpsResetRun() {
  if (!(await hdConfirm('Reset the throttle-position (TPS) adaptation and relearn idle?\n\nEngine off, ignition on.', 'TPS reset / throttle relearn'))) return;
  ecmSpcPost('tps_reset', '').then(result => { if (!result) return; ecmSpcReport(result); });
}

async function ecmClearAdaptRun() {
  if (!(await hdConfirm('Clear ECM diagnostic info and adaptations, then relearn on next start?', 'Clear adaptations + relearn'))) return;
  ecmSpcPost('relearn', '').then(result => { if (!result) return; ecmSpcReport(result); });
}

// Generic VIN read/write for every module's VIN card (ECM, ABS, SPDO, RAD - all route through
// /api/<module>/special/vin/{read,write} via ecmSpcPost(), which already targets the open module's base
// path). `prefix` is the card's DOM-id prefix ('ecm-vin', 'abs-vin', 'spdo-vin', 'rad-vin').
function vinCardRead(prefix) {
  // Read never pops up (per operator request, same as every other Read here): the VIN or the error goes
  // into the "Current VIN:" line.
  return ecmSpcPost('vin/read', '').then(result => {
    if (!result) return;
    spcMsg(result.msg, result.ok);
    const el = document.getElementById(prefix + '-cur');
    if (result.ok) {
      if (el) el.textContent = 'Current VIN: ' + (result.vin || '');
      // Always re-sync to what was just read, same as every other special-function Read (explicit reads
      // should never leave a stale value sitting in the field from before).
      const inputEl = document.getElementById(prefix + '-in');
      if (inputEl) inputEl.value = result.vin || '';
    } else if (el) el.innerHTML = `<span class="spc-err">${spcEsc(result.msg || 'read failed')}</span>`;
  });
}

async function vinCardWrite(prefix) {
  const inputEl = document.getElementById(prefix + '-in');
  const vin = ((inputEl && inputEl.value) || '').trim().toUpperCase();
  if (vin.length !== 17) { hdAlert('Enter exactly 17 characters for the VIN.', false); return; }
  if (!(await hdConfirm('Write this VIN to the ' + spcModuleName() + '?\n\n' + vin, 'VIN write (' + spcModuleName() + ')'))) return;
  ecmSpcPost('vin/write', '', undefined, `&vin=${encodeURIComponent(vin)}`).then(result => {
    if (!result) return;
    ecmSpcReport(result);
    if (result.ok) {
      const el = document.getElementById(prefix + '-cur');
      if (el) el.textContent = 'Current VIN: ' + (result.vin || vin);
      if (inputEl) inputEl.dataset.touched = '1';
    }
  });
}

// ---- SPDO identity blocks (DID 0157/0158) - read, client-side save/load, and write, so a replacement
// cluster can be paired from this one card without an external diagnostic tool or the old guided wizard. ----
let spdoIdBlocksLast = null;
function spdoIdRead() {
  const el157 = document.getElementById('spdo-id-157');
  const el158 = document.getElementById('spdo-id-158');
  const in157 = document.getElementById('spdo-id-157-in');
  const in158 = document.getElementById('spdo-id-158-in');
  const saveBtn = document.getElementById('spdo-id-save');
  if (el157) el157.textContent = 'Block 1 (DID 0157): reading...';
  if (el158) el158.textContent = 'Block 2 (DID 0158): reading...';
  return ecmSpcPost('idblocks', '').then(result => {
    if (!result) return;
    spcMsg(result.msg, result.ok);
    // Each block is reported on its own merits (full 12 bytes = 24 hex chars, or a shorter/partial read, or no
    // reply at all) - the firmware's overall "ok" only means BOTH came back complete, so showing just that one
    // flag here would hide which block (if either) actually failed.
    const blk157 = result.blk157 || '', blk158 = result.blk158 || '';
    const full157 = blk157.length === 24, full158 = blk158.length === 24;
    if (el157) el157.innerHTML = !blk157 ? `<span class="spc-err">Block 1 (DID 0157): ${spcEsc(result.msg || 'read failed')}</span>`
      : full157 ? 'Block 1 (DID 0157): <strong>' + spcEsc(blk157) + '</strong>'
      : `Block 1 (DID 0157): <span class="spc-err">incomplete - ${blk157.length / 2} of 12 bytes: ${spcEsc(blk157)}</span>`;
    if (el158) el158.innerHTML = !blk158 ? `<span class="spc-err">Block 2 (DID 0158): ${spcEsc(result.msg || 'read failed')}</span>`
      : full158 ? 'Block 2 (DID 0158): <strong>' + spcEsc(blk158) + '</strong>'
      : `Block 2 (DID 0158): <span class="spc-err">incomplete - ${blk158.length / 2} of 12 bytes: ${spcEsc(blk158)}</span>`;
    if (saveBtn) saveBtn.disabled = !(full157 && full158);
    // Prefill the editable fields with whatever was actually read, complete or not, same as the VIN cards
    // prefill their field - makes it obvious what's there and lets a short read still be corrected by hand.
    if (in157 && blk157) in157.value = blk157;
    if (in158 && blk158) in158.value = blk158;
    spdoIdBlocksLast = (full157 && full158) ? { blk157, blk158 } : null;
  });
}
// Save/Load share one plain-text format so a file written by Save can be read back by Load unchanged.
function spdoIdFileText(blk157, blk158) {
  return 'SPDO identity blocks (for speedometer pairing)\r\nDID 0157: ' + (blk157 || '') + '\r\nDID 0158: ' + (blk158 || '') + '\r\n';
}
function spdoIdSave() {
  if (!spdoIdBlocksLast) return;
  const text = spdoIdFileText(spdoIdBlocksLast.blk157, spdoIdBlocksLast.blk158);
  const blob = new Blob([text], { type: 'text/plain' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url; link.download = 'spdo_identity_blocks.txt';
  document.body.appendChild(link); link.click(); document.body.removeChild(link);
  URL.revokeObjectURL(url);
}
function spdoIdLoadFile(fileInput) {
  const file = fileInput && fileInput.files && fileInput.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    const text = String(reader.result || '');
    const match157 = text.match(/DID\s*0157:\s*([0-9A-Fa-f]{24})/);
    const match158 = text.match(/DID\s*0158:\s*([0-9A-Fa-f]{24})/);
    if (!match157 || !match158) { hdAlert('That file is not in the expected format (expects the lines this card\'s Save button writes).', false); fileInput.value = ''; return; }
    const in157 = document.getElementById('spdo-id-157-in');
    const in158 = document.getElementById('spdo-id-158-in');
    if (in157) in157.value = match157[1].toUpperCase();
    if (in158) in158.value = match158[1].toUpperCase();
    spcMsg('Identity blocks loaded from ' + file.name + ' - check the fields, then Write.', true);
    fileInput.value = '';
  };
  reader.onerror = () => { hdAlert('Could not read that file.', false); fileInput.value = ''; };
  reader.readAsText(file);
}
async function spdoIdWrite() {
  const in157 = document.getElementById('spdo-id-157-in');
  const in158 = document.getElementById('spdo-id-158-in');
  const blk157 = ((in157 && in157.value) || '').trim().toUpperCase();
  const blk158 = ((in158 && in158.value) || '').trim().toUpperCase();
  if (!/^[0-9A-F]{24}$/.test(blk157) || !/^[0-9A-F]{24}$/.test(blk158)) { hdAlert('Enter 24 hex digits for both identity blocks (Read, Load, or paste them in first).', false); return; }
  if (!(await hdConfirm('Write these identity blocks to the ' + spcModuleName() + '?\n\nDID 0157: ' + blk157 + '\nDID 0158: ' + blk158, 'Identity blocks write (Speedometer)'))) return;
  ecmSpcPost('idblocks/write', '', undefined, `&blk157=${encodeURIComponent(blk157)}&blk158=${encodeURIComponent(blk158)}`).then(result => {
    if (!result) return;
    ecmSpcReport(result);
  });
}

// ---- Generic interactive guided-procedure runner (type 9, /api/proc/*) ----
// Shared by every module (ABS bleed, TPS reset, speedo pairing, FOB assignment, ...). The firmware
// returns a JSON status: prompt, whether it's a yes/no question or an operator input, live telemetry,
// and done/aborted. Only one procedure runs at a time; procActiveKey tracks which card is showing it.
let procActiveKey = null;
let procBusy = false;

function procPostRaw(path, qs) {
  if (procBusy) return Promise.resolve(null);
  procBusy = true;
  return fetch('/api/proc/' + path + (qs ? ('?' + qs) : ''), { method: 'POST', cache: 'no-store' })
    .then(r => r.json()).catch(() => null)
    .then(res => { procBusy = false; return res; });
}

function procEl(suffix) { return procActiveKey ? document.getElementById('proc-' + suffix + '-' + procActiveKey) : null; }

// ---- Popup-driven guided procedure (ABS bleed etc.) ------------------------
// Every info/question/result step is shown in the #modal-proc popup with the right buttons. All technical
// detail (commands, IDs, CAN addresses) stays on the USB serial console - the popup is mechanic-only.
let procTitle = 'Procedure';
let procStartKey = null;
let procLast = null;   // last step result, so an in-modal "Keep going" can restore the current step

function procModalResetStartBtn() {
  if (procStartKey) {
    const b = document.getElementById('proc-start-' + procStartKey);
    if (b) { b.disabled = false; const s = b.querySelector('span'); if (s) s.textContent = 'Start'; }
  }
  procStartKey = null; procActiveKey = null;
}

function procModalBusy(on) {
  const sp = document.getElementById('proc-modal-spinner');
  const btns = document.getElementById('proc-modal-btns');
  if (sp) sp.style.display = on ? 'flex' : 'none';
  if (btns) { btns.style.display = on ? 'none' : ''; }
}

// ---- Live master-cylinder pressure readout + press/release gate ------------
// While a popup waits, poll /api/proc/live a few times a second, show the pressure, and (when the step is
// flagged) keep "Continue" locked until the brake is actually pressed (>2000 kPa) or released (<1000 kPa).
const PROC_GATE_PRESS_KPA = 2000;      // master-cylinder pressure above this = brake applied
const PROC_GATE_RELEASE_KPA = 1000;    // below this = brake released
const PROC_GATE_CONFIRM_READS = 4;     // consecutive 500 ms reads needed before auto-advancing (~2 s)
// ABS pump bleed cycle (pumpwait) — TEST build: the module runs its own multi-pulse routine. We only cap the
// step for safety; the technician ends it by hand once the pump goes quiet. Everything is shown on screen.
const PROC_PUMP_MAX_MS = 180000;       // 3-minute safety cap (auto-ends the step if not ended manually)
const PROC_PUMP_OSC_KPA = 700;         // pressure swing over the recent window that counts as "pumping"
const PROC_PUMP_TARGET_PULSES = 3;     // ABS runs 3 pump pulses; Continue unlocks once all 3 are seen
let procLiveTimer = null, procGate = null, procGateCount = 0;
let procPumpStart = 0, procPumpSeenOn = false, procPumpLastOn = 0, procPressRing = [];
let procPumpPulses = 0, procPumpPrevOn = false;

function procFmtMMSS(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
}

function procStopLive() {
  if (procLiveTimer) { clearInterval(procLiveTimer); procLiveTimer = null; }
  procGate = null; procGateCount = 0;
}

function procBusyMessage(fromPrompt) {
  const p = (fromPrompt || '').toLowerCase();
  if (p.indexOf('pump') >= 0)           return 'Starting the ABS pump…';
  if (p.indexOf('apply and hold') >= 0) return 'Bleeding the circuit — cycling the ABS valves. Keep holding the brake.';
  if (p.indexOf('firmness') >= 0)       return 'Reading brake pressure…';
  return 'Working…';
}

// Advance the procedure, showing an operation message (and the last pressure) while the tool works.
function procAdvance(answer, busyMsg) {
  procStopLive();
  const msgEl = document.getElementById('proc-modal-message');
  const telemEl = document.getElementById('proc-modal-telem');
  if (msgEl && busyMsg) msgEl.textContent = busyMsg;
  if (telemEl) telemEl.style.display = '';   // keep the last pressure visible under the operation message
  procModalBusy(true);
  procPostRaw('step', 'answer=' + answer).then(procRender);
}

function procLiveTick() {
  fetch('/api/proc/live', { cache: 'no-store' }).then(r => r.json()).then(d => {
    const telemEl = document.getElementById('proc-modal-telem');
    const kpa = (d && d.ok && typeof d.mc_kpa === 'number') ? d.mc_kpa : -1;
    const have = kpa >= 0;
    let line = have ? ('Brake pressure: ' + Math.round(kpa) + ' kPa') : 'Brake pressure: reading…';

    // ABS pump bleed cycle (TEST): monitor live and show everything on screen. End by hand; 3-min safety cap.
    if (procGate === 'pumpwait') {
      const now = Date.now();
      const pumpOn = !!(d && d.pump);
      if (procPumpPrevOn && !pumpOn) procPumpPulses++;   // counted one pump pulse (RUNNING -> idle)
      procPumpPrevOn = pumpOn;
      if (pumpOn) { procPumpSeenOn = true; procPumpLastOn = now; }
      procPressRing.push(have ? kpa : (procPressRing.length ? procPressRing[procPressRing.length - 1] : 0));
      if (procPressRing.length > 8) procPressRing.shift();
      const spread = procPressRing.length >= 2 ? (Math.max.apply(null, procPressRing) - Math.min.apply(null, procPressRing)) : 0;
      const pumping = spread > PROC_PUMP_OSC_KPA;
      const elapsed = now - procPumpStart;
      // Done when all 3 pulses are seen, OR (fallback) the pump has been idle longer than any inter-pulse pause.
      const complete = (procPumpPulses >= PROC_PUMP_TARGET_PULSES) || (procPumpSeenOn && (now - procPumpLastOn) > 25000);
      let pumpState;
      if (pumpOn) pumpState = 'RUNNING (pulse ' + Math.min(procPumpPulses + 1, PROC_PUMP_TARGET_PULSES) + ' of ' + PROC_PUMP_TARGET_PULSES + ')';
      else if (procPumpSeenOn) pumpState = 'idle — ' + procPumpPulses + ' of ' + PROC_PUMP_TARGET_PULSES + ' pulses';
      else pumpState = 'not reported';
      const statusLine = pumping
        ? '<span style="color:#22c55e;font-weight:600">✓ Pumping OK</span>'
        : '<span style="color:#ff9d2e;font-weight:600">⚠ Please keep pumping</span>';
      const doneLine = complete
        ? '<span style="color:#22c55e;font-weight:600">✓ Pump cycle complete — press Continue.</span>'
        : '<span style="opacity:0.75">Waiting for the ABS pump to finish its ' + PROC_PUMP_TARGET_PULSES + ' pulses…</span>';
      if (telemEl) {
        // Status centred right under the popup message, then a gap, then 3 detail lines.
        telemEl.innerHTML =
          '<div style="text-align:center">' + statusLine + '</div>' +
          '<div style="text-align:center;margin-top:2px">' + doneLine + '</div>' +
          '<div style="margin-top:14px">⏱ Elapsed time ' + procFmtMMSS(elapsed) + '</div>' +
          '<div>Brake pressure: ' + (have ? (Math.round(kpa) + ' kPa') : 'reading…') + '</div>' +
          '<div>ABS pump: ' + spcEsc(pumpState) + '</div>';
        telemEl.style.display = '';
      }
      const pbtn = document.getElementById('proc-pump-continue');   // enable by id (ref would be cleared by procStopLive)
      if (pbtn) { pbtn.disabled = !complete; pbtn.style.opacity = complete ? '1' : '0.5'; }
      if (elapsed > PROC_PUMP_MAX_MS) procAdvance(1, 'Stopping the ABS pump…');   // safety cap only
      return;
    }

    if (procGate === 'press' || procGate === 'release') {
      let sat = false, hint = '';
      if (procGate === 'press')   { sat = have && kpa > PROC_GATE_PRESS_KPA;   hint = sat ? 'holding…' : ('press the brake — needs over ' + PROC_GATE_PRESS_KPA + ' kPa'); }
      if (procGate === 'release') { sat = have && kpa < PROC_GATE_RELEASE_KPA; hint = sat ? 'released…' : ('release the brake — needs under ' + PROC_GATE_RELEASE_KPA + ' kPa'); }
      procGateCount = sat ? (procGateCount + 1) : 0;
      const pct = Math.min(100, Math.round(procGateCount / PROC_GATE_CONFIRM_READS * 100));
      if (telemEl) {
        telemEl.innerHTML = spcEsc(line + (have ? ('  —  ' + hint) : '')) +
          '<div style="margin-top:7px;height:9px;border-radius:5px;background:rgba(255,255,255,0.12);overflow:hidden">' +
          '<div style="height:100%;width:' + pct + '%;background:#ff8a00;transition:width 0.15s"></div></div>';
        telemEl.style.display = '';
      }
      if (procGateCount >= PROC_GATE_CONFIRM_READS) procAdvance(1, procBusyMessage(procLast && procLast.prompt));
      return;
    }
    if (telemEl) { telemEl.textContent = line; telemEl.style.display = ''; }
  }).catch(() => {});
}

function procStartLive(gate) {
  procStopLive();
  procGate = (gate === 'press' || gate === 'release' || gate === 'pumpwait') ? gate : null;
  procGateCount = 0;
  if (procGate === 'pumpwait') { procPumpStart = Date.now(); procPumpLastOn = Date.now(); procPumpSeenOn = false; procPressRing = []; procPumpPulses = 0; procPumpPrevOn = false; }
  procLiveTick();
  procLiveTimer = setInterval(procLiveTick, 500);
}

function procRender(result) {
  const modal = document.getElementById('modal-proc');
  const titleEl = document.getElementById('proc-modal-title');
  const msgEl = document.getElementById('proc-modal-message');
  const telemEl = document.getElementById('proc-modal-telem');
  const inputEl = document.getElementById('proc-modal-input');
  const btns = document.getElementById('proc-modal-btns');
  if (!modal || !btns) return;
  if (!result) { procModalBusy(false); return; }
  procStopLive();
  procModalBusy(false);
  procLast = result;
  const done = result.done || result.aborted;

  if (titleEl) { titleEl.textContent = procTitle; titleEl.style.color = done ? (result.aborted ? 'var(--red,#ef4444)' : 'var(--green,#22c55e)') : ''; }
  if (msgEl) msgEl.textContent = result.prompt || '';
  if (telemEl) { telemEl.textContent = ''; telemEl.style.display = 'none'; }   // the live poll fills this while waiting

  const isInput = (!done && result.kind === 'input');
  if (inputEl) { inputEl.style.display = isInput ? '' : 'none'; if (isInput) { inputEl.value = ''; inputEl.placeholder = result.field || ''; setTimeout(() => inputEl.focus(), 60); } }

  const addBtn = (label, cls, fn) => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'btn ' + cls + ' flex-1';
    b.textContent = label; b.onclick = fn; btns.appendChild(b); return b;
  };
  btns.innerHTML = '';
  if (done) {
    addBtn('OK', 'btn-primary', () => { modal.classList.remove('show'); procModalResetStartBtn(); });
    return;
  }
  if (isInput) {
    addBtn('Cancel', 'btn-secondary', procAbort);
    addBtn('Submit', 'btn-primary', procSubmitInput);
  } else if (result.gate === 'pumpwait') {
    // Live monitor; Continue unlocks after the 3rd pump pulse (or the 3-min safety cap auto-advances).
    addBtn('Cancel', 'btn-danger', procAbort);
    const pbtn = addBtn('Continue', 'btn-primary', () => procAdvance(1, 'Stopping the ABS pump…'));
    pbtn.id = 'proc-pump-continue'; pbtn.disabled = true; pbtn.style.opacity = '0.5';
    // Developer test mode: skip the pump-cycle wait (Settings > Developer test).
    if (hdDevTestEnabled) addBtn('Continue (debug)', 'btn-secondary', () => procAdvance(1, 'Stopping the ABS pump…'));
  } else if (result.gate === 'press' || result.gate === 'release') {
    // No Continue — the step auto-advances once the brake is confirmed pressed/released.
    addBtn('Cancel', 'btn-danger', procAbort);
    // Developer test mode: skip the live brake-pressure check (Settings > Developer test).
    if (hdDevTestEnabled) addBtn('Continue (debug)', 'btn-secondary', () => procAdvance(1, procBusyMessage(result.prompt)));
  } else if (result.question) {
    addBtn('No', 'btn-secondary', () => procStep(0));
    addBtn('Yes', 'btn-primary', () => procStep(1));
  } else {
    addBtn('Cancel', 'btn-danger', procAbort);
    addBtn('Continue', 'btn-primary', () => procStep(1));
  }
  // Live pressure feed only where it's needed: the press/release gates and the pump-wait monitor.
  if (result.gate === 'press' || result.gate === 'release' || result.gate === 'pumpwait') procStartLive(result.gate);
}

// ABS bleed confirm: everything the operator needs before starting (bike-on-stand, the common safety
// checklist, and the "do a manual bleed first" reminder) in ONE popup, instead of three separate ones.
function absBleedConfirmText(procId) {
  const circuit = (procId || '').indexOf('rear') !== -1 ? 'rear' : 'front';
  return 'This runs a live ABS bleed on the ' + circuit + ' circuit.\n\n' +
    'Before you start:\n' +
    '• The bike must be on a stand, wheels off the ground, engine off, ignition on.\n' +
    '• A proper ABS brake bleed is required any time a hydraulic brake connection is loosened or ' +
    'replaced (master cylinders, ABS module, calipers, hydraulic brake switch, or any brake line).\n' +
    '• The battery must be fully charged, and the ignition must stay on for the whole procedure.\n' +
    '• Do not repeat any step without a 30 second cool-down.\n\n' +
    'Perform a manual hydraulic brake bleed on the ' + circuit + ' hydraulic system first, if you have not already.';
}

// Start-confirmation text for any guided procedure: the ABS bleed circuits get their full safety checklist
// (absBleedConfirmText); every other guided procedure (TPS reset, VIN write, speedo pairing, FOB assignment,
// ...) gets its own catalog description plus the generic on-stand/engine-off/ignition-on reminder, instead of
// the ABS-bleed text being shown for every procedure regardless of what it actually does.
function procConfirmText(procId, funcDef) {
  if ((procId || '').indexOf('abs_bleed') !== -1) return absBleedConfirmText(procId);
  const desc = (funcDef && funcDef.desc) ? funcDef.desc : 'Run this guided procedure?';
  return desc + '\n\nKeep the bike on a stand, engine off, ignition on.';
}

async function procStart(procId, key) {
  const funcDef = ((ecmSpc.cat && ecmSpc.cat.functions) || []).find(f => f.key === key);
  procTitle = funcDef ? funcDef.name : 'Procedure';
  if (!(await hdConfirm(procConfirmText(procId, funcDef), 'Start ' + procTitle))) return;
  procActiveKey = key; procStartKey = key;
  const startBtn = document.getElementById('proc-start-' + key);
  if (startBtn) { startBtn.disabled = true; const s = startBtn.querySelector('span'); if (s) s.textContent = 'Running…'; }
  const modal = document.getElementById('modal-proc');
  const msgEl = document.getElementById('proc-modal-message');
  if (msgEl) msgEl.textContent = 'Starting…';
  if (modal) modal.classList.add('show');
  procModalBusy(true);
  procPostRaw('start', 'id=' + encodeURIComponent(procId)).then(result => {
    if (!result) { if (modal) modal.classList.remove('show'); procModalResetStartBtn(); return; }
    procRender(result);
  });
}

function procStep(answer) { procStopLive(); procModalBusy(true); procPostRaw('step', 'answer=' + answer).then(procRender); }

function procSubmitInput() {
  const inputEl = document.getElementById('proc-modal-input');
  const v = inputEl ? (inputEl.value || '').trim().replace(/[\s-]/g, '') : '';
  if (!v) { if (inputEl) inputEl.focus(); return; }
  procStopLive();
  procModalBusy(true);
  procPostRaw('step', 'answer=1&input=' + encodeURIComponent(v)).then(procRender);
}

// Stop confirmation shown INSIDE the proc popup (avoids stacking a second modal behind it).
function procAbort() {
  procStopLive();
  const btns = document.getElementById('proc-modal-btns');
  const msgEl = document.getElementById('proc-modal-message');
  const telemEl = document.getElementById('proc-modal-telem');
  const inputEl = document.getElementById('proc-modal-input');
  if (!btns) return;
  if (telemEl) telemEl.style.display = 'none';
  if (inputEl) inputEl.style.display = 'none';
  if (msgEl) msgEl.textContent = 'Stop this procedure now? The ABS will be returned to normal operation.';
  btns.innerHTML = '';
  const add = (l, c, f) => { const b = document.createElement('button'); b.type = 'button'; b.className = 'btn ' + c + ' flex-1'; b.textContent = l; b.onclick = f; btns.appendChild(b); };
  add('Keep going', 'btn-secondary', () => procRender(procLast));
  add('Stop now', 'btn-danger', () => { procModalBusy(true); procPostRaw('abort', '').then(procRender); });
}

async function ecmSpcRestore(key) {
  if (!(await hdConfirm('Write the original value (saved before the first change in this session) back?', 'Restore Original Value'))) return;
  ecmSpcPost('restore', key).then(result => {
    if (!result) return;
    ecmSpcReport(result);
    if (result.ok) ecmSpcRead(key, true);
  });
}

function ecmSpcWatch() {
  if (ecmSpc.poll) clearInterval(ecmSpc.poll);
  ecmSpc.poll = setInterval(() => {
    fetch('/api/ecm/special/status', { cache: 'no-store' }).then(response => response.json()).then(statusResult => {
      spcMsg(statusResult.msg, true);
      if (!statusResult.busy) { clearInterval(ecmSpc.poll); ecmSpc.poll = null; hdAlert(statusResult.msg, true); }   // popup the final result when the timed function finishes
    }).catch(() => { clearInterval(ecmSpc.poll); ecmSpc.poll = null; });
  }, 1000);
}

function ecmSpcSpeedoCalc(key) {
  const getFieldValue = fieldId => parseFloat((document.getElementById('spc-' + key + '-' + fieldId) || {}).value);
  const speedoValue = getFieldValue('sp'), gpsValue = getFieldValue('gps');
  const currentCalibration = ecmSpc.cur[key] && ecmSpc.cur[key].value;
  const inputElement = document.getElementById('spc-' + key + '-in');
  if (inputElement && currentCalibration && speedoValue > 0 && gpsValue > 0) inputElement.value = Math.round(currentCalibration * gpsValue / speedoValue);
}

// Idle speed: snap a value to the nearest valid step (min + N*step, clamped), matching the firmware's own
// rounding so the confirmation shows exactly what will be written. The +/- buttons move by one step.
function ecmSpcIdleSnap(key, rawValue) {
  const funcDef = (ecmSpc.cat.functions || []).find(f => f.key === key);
  if (!funcDef) return Math.round(rawValue);
  const min = funcDef.min, max = funcDef.max, step = funcDef.step || 1;
  let v = min + Math.round((rawValue - min) / step) * step;
  if (v < min) v = min;
  if (v > max) v = max;
  return v;
}
function ecmSpcIdleSnapField(key) {
  const input = document.getElementById('spc-' + key + '-in');
  if (!input || input.value === '') return;
  input.value = ecmSpcIdleSnap(key, parseFloat(input.value));
}
function ecmSpcIdleStep(key, direction) {
  const funcDef = (ecmSpc.cat.functions || []).find(f => f.key === key);
  const input = document.getElementById('spc-' + key + '-in');
  if (!funcDef || !input) return;
  const base = input.value === '' ? funcDef.min : parseFloat(input.value);
  input.value = ecmSpcIdleSnap(key, ecmSpcIdleSnap(key, base) + direction * (funcDef.step || 1));
}
async function ecmSpcSetIdle(key) {
  const input = document.getElementById('spc-' + key + '-in');
  if (!input || input.value === '') { spcMsg('Enter an idle speed first', false); return; }
  const snapped = ecmSpcIdleSnap(key, parseFloat(input.value));
  input.value = snapped;   // show the adjusted value in the field too
  if (!(await hdConfirm(`Write idle speed ${snapped} rpm to the ECM?`, 'Set idle speed'))) return;
  ecmSpcRun(key, snapped);
}

function ecmSpcExit(manual) {
  if (!ecmSpc.open && !manual) return;
  if (!manual) { ecmSpc.open = false; ecmSpc.ended = false; }
  if (ecmSpc.poll) { clearInterval(ecmSpc.poll); ecmSpc.poll = null; }
  fetch(ecmSpc.base + '/exit', { method: 'POST', keepalive: true }).catch(() => {});
  if (manual) spcMsg(`Session ended - default session restored on the ${spcModuleName()}.`, true);
}

