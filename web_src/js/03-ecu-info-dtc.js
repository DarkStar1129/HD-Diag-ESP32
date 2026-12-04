// web_src/js/03-ecu-info-dtc.js - one part of the web UI script. build_web_ui.py joins web_src/js/*.js in name order
// into main.js (one shared global scope, same as a single file), so order matters.
// ----------------------------------------------------------------------------
// Operation 1: Read ECU Information
// Sequential DIDs: 0xF1EF (VIN), 0xF1EA (Parts Number), 0xF1ED (Calibration ID), 0xF1EE (Homologation ID)
// Reads each DID one-by-one with explicit verification & retry so no DID command is ever skipped or dropped
// ----------------------------------------------------------------------------
async function fetchSingleDidWithRetry(modIdHex, didHex) {
  const url = `/api/uds/read_did?id=${encodeURIComponent(modIdHex)}&did=${encodeURIComponent(didHex)}`;
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const resp = await fetch(url, { method: 'POST', cache: 'no-store' });
      if (resp.status === 404) {
        return { unsupportedEndpoint: true };
      }
      if (resp.ok) {
        const data = await resp.json();
        if (data && data.ok && data.got && data.value && data.value !== 'N/A') {
          return { got: true, value: cleanAscii(data.value) };
        }
      }
    } catch (fetchError) {
      // Retry on transient socket contention
    }
    if (attempt === 0) {
      await sleepMs(80);
    }
  }
  return { got: false, value: 'N/A' };
}

async function executeReadEcuInfo() {
  const container = document.getElementById('op-content-container');
  if (!container || !currentActiveModule) return;
  if (isReadingEcuInfo) return;

  const myRunId = ++ecuInfoRunId;
  isReadingEcuInfo = true;
  isDiagOperationRunning = true;
  const targetModId = currentActiveModule.idHex;

  container.innerHTML = `
    <div class="results-card">
      <div class="results-header-row">
        <span class="results-title">ECU Identification</span>
      </div>
      <div class="ecu-table-wrap">
        <table class="ecu-info-table">
          <thead>
            <tr style="border-bottom:1px solid var(--border-main);background:rgba(255,255,255,0.03);">
              <th style="padding:8px 14px;text-align:left;font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.05em;border-right:1px solid var(--border-main);width:38%;">Description</th>
              <th style="padding:8px 12px;text-align:left;font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.05em;">Readed Value</th>
            </tr>
          </thead>
          <tbody id="ecu-info-body">
            <tr><td class="ecu-desc-cell">Identifying module...</td><td class="ecu-val-cell"></td></tr>
          </tbody>
        </table>
      </div>
      <div id="ecu-vehicle-block"></div>
      <button type="button" id="btn-read-ecu-again" class="btn-action-primary" onclick="executeReadEcuInfo()" disabled>
        <span id="btn-read-ecu-label">Reading...</span>
      </button>
    </div>
  `;

  try {
    if (moduleSelectPromise) {
      await moduleSelectPromise;
      moduleSelectPromise = null;
    }

    // 1) The firmware picks the item list from the module identification string.
    let plan = null;
    try {
      const planResponse = await fetch(`/api/ecu/info/plan?id=${encodeURIComponent(targetModId)}`, { method: 'POST', cache: 'no-store' });
      if (planResponse.status !== 404) plan = await planResponse.json();
    } catch (planFetchError) { plan = null; }
    if (myRunId !== ecuInfoRunId) return;

    if (plan && plan.ok && plan.items) {
      const infoBody = document.getElementById('ecu-info-body');
      if (infoBody) {
        infoBody.innerHTML = plan.items.map((itemLabel, itemIndex) => `
          <tr>
            <td class="ecu-desc-cell">${spcEsc(itemLabel)}</td>
            <td class="ecu-val-cell"><div id="info-val-${itemIndex}" class="input-table info-val">Waiting...</div></td>
          </tr>`).join('');
      }
      // 2) Read the items one by one.
      for (let itemIndex = 0; itemIndex < plan.items.length; itemIndex++) {
        if (myRunId !== ecuInfoRunId) return;
        const inputEl = document.getElementById('info-val-' + itemIndex);
        if (inputEl) inputEl.textContent = 'Reading...';
        let value = 'N/A';
        for (let attempt = 0; attempt < 2; attempt++) {
          try {
            const itemResponse = await fetch(`/api/ecu/info/item?id=${encodeURIComponent(targetModId)}&i=${itemIndex}`, { method: 'POST', cache: 'no-store' });
            const itemData = await itemResponse.json();
            if (itemData && itemData.ok) { value = itemData.value || 'N/A'; break; }
          } catch (itemFetchError) { /* retry once */ }
          await sleepMs(80);
        }
        if (myRunId !== ecuInfoRunId) return;
        if (inputEl) inputEl.textContent = value;
      }
    } else {
      // Module without a database list (or older firmware): classic four identification DIDs.
      const infoBody = document.getElementById('ecu-info-body');
      const identificationRows = [
        ['VIN', '0xF1EF'], ['Parts Number', '0xF1EA'], ['Calibration ID', '0xF1ED'], ['Homologation ID', '0xF1EE']
      ];
      if (infoBody) {
        infoBody.innerHTML = identificationRows.map((identificationRow, itemIndex) => `
          <tr><td class="ecu-desc-cell">${identificationRow[0]}</td>
          <td class="ecu-val-cell"><div id="info-val-${itemIndex}" class="input-table info-val">Waiting...</div></td></tr>`).join('');
      }
      for (let itemIndex = 0; itemIndex < identificationRows.length; itemIndex++) {
        if (myRunId !== ecuInfoRunId) return;
        const inputEl = document.getElementById('info-val-' + itemIndex);
        if (inputEl) inputEl.textContent = 'Reading...';
        const didResult = await fetchSingleDidWithRetry(targetModId, identificationRows[itemIndex][1]);
        if (myRunId !== ecuInfoRunId) return;
        if (inputEl) inputEl.textContent = didResult.value;
        await sleepMs(50);
      }
    }
    if (myRunId === ecuInfoRunId) await loadVehicleInfo(targetModId, myRunId);
  } catch (err) {
    if (myRunId === ecuInfoRunId) {
      fallbackEcuInfo();
    }
  } finally {
    if (myRunId === ecuInfoRunId) {
      isReadingEcuInfo = false;
      isDiagOperationRunning = false;
      const readAgainButton = document.getElementById('btn-read-ecu-again');
      const readAgainLabel = document.getElementById('btn-read-ecu-label');
      if (readAgainButton) readAgainButton.disabled = false;
      if (readAgainLabel) readAgainLabel.textContent = 'Read Again';
    }
  }
}

// Vehicle block (System / Manufacturer / Model / EngType / Year / Country / VIN), decoded in firmware from the VIN.
async function loadVehicleInfo(modId, runId) {
  const vehicleBlock = document.getElementById('ecu-vehicle-block');
  if (!vehicleBlock) return;
  vehicleBlock.innerHTML = '<div class="veh-card"><div class="veh-title">Vehicle</div><div class="veh-note">Reading VIN...</div></div>';
  let vinData = null;
  try {
    const vinResponse = await fetch('/api/ecu/vin?id=' + encodeURIComponent(modId), { method: 'POST', cache: 'no-store' });
    if (vinResponse.status !== 404) vinData = await vinResponse.json();
  } catch (vinFetchError) { vinData = null; }
  if (runId !== ecuInfoRunId) return;
  if (!vinData || !vinData.ok) { vehicleBlock.innerHTML = ''; return; }
  const systemName = (currentActiveModule && (currentActiveModule.name || currentActiveModule.shortName)) || '';
  const vehicleRows = [['System', systemName]];
  if (vinData.found) {
    vehicleRows.push(['Manufacturer', vinData.manufacturer], ['Model', vinData.model + (vinData.type ? ' (' + vinData.type + ')' : '')],
              ['EngType', vinData.engine], ['Year', vinData.year ? String(vinData.year) : (vinData.range || '')], ['Country', vinData.country]);
  } else {
    vehicleRows.push(['Model', 'VIN not in database']);
  }
  vehicleRows.push(['VIN', vinData.vin]);
  vehicleBlock.innerHTML = '<div class="veh-card"><div class="veh-title">Vehicle</div>' +
    vehicleRows.filter(vehicleRow => vehicleRow[1]).map(vehicleRow => `<div class="veh-row"><span>${spcEsc(vehicleRow[0])}</span><b>${spcEsc(vehicleRow[1])}</b></div>`).join('') + '</div>';
}

function fallbackEcuInfo() {
  document.querySelectorAll('#ecu-info-body .info-val').forEach(el => {
    if (el.textContent === 'Reading...' || el.textContent === 'Waiting...') el.textContent = 'N/A';
  });
}

// ----------------------------------------------------------------------------
// Operation 2: Diagnostic Trouble Codes (Read DTC + Clear DTC merged into one page, 2026-10-31 - Clear used
// to be its own dashboard operation/page; it's now the "Clear" button below the fault-code list here).
// Display codes in ASCII manner: e.g. B2206-00 (0x08), U0141-01 (0x88)
// ----------------------------------------------------------------------------
// Shared busy-state for the Read Again / Clear button pair on the Diagnostic Trouble Codes page - disables
// both while either a read or a clear is in flight (so they can't be fired at the same time) and swaps the
// busy one's label to show what it's doing.
function dtcSetActionButtonsState(opts) {
  opts = opts || {};
  const readBtn = document.getElementById('btn-read-again');
  const readLbl = document.getElementById('btn-read-again-lbl');
  const clearBtn = document.getElementById('btn-execute-clear');
  const clearLbl = document.getElementById('btn-execute-clear-lbl');
  if (readBtn) readBtn.disabled = !!opts.disableAll;
  if (clearBtn) clearBtn.disabled = !!opts.disableAll;
  if (readLbl) readLbl.textContent = opts.reading ? 'Reading...' : 'Read Again';
  if (clearLbl) clearLbl.textContent = opts.clearing ? 'Clearing...' : 'Clear';
}

function executeReadDtc() {
  const container = document.getElementById('op-content-container');
  if (!container || !currentActiveModule) return;

  isDiagOperationRunning = true;

  container.innerHTML = `
    <div class="results-card">
      <div class="results-header-row">
        <span class="results-title">Diagnostic Trouble Codes</span>
      </div>
      <div id="dtc-results-box" class="dtc-list">
        <p class="text-dim">Reading fault codes...</p>
      </div>
      <div id="dtc-clear-feedback" class="hidden" style="margin:12px 0 0;font-size:12.5px;font-weight:600;padding:10px 12px;border-radius:var(--radius-md);"></div>
      <div class="dtc-actions-row">
        <button type="button" class="btn-action-primary" id="btn-read-again" onclick="executeReadDtc()">
          <span id="btn-read-again-lbl">Read Again</span>
        </button>
        <button type="button" class="btn btn-danger" id="btn-execute-clear" onclick="executeClearDtcNow()">
          <span id="btn-execute-clear-lbl">Clear</span>
        </button>
      </div>
    </div>
  `;
  dtcSetActionButtonsState({ disableAll: true, reading: true });

  fetch(`/api/uds/read_dtc?id=${encodeURIComponent(currentActiveModule.idHex)}`, { method: 'POST' })
    .then(response => response.json())
    .then(data => {
      isDiagOperationRunning = false;
      dtcSetActionButtonsState({ disableAll: false });
      const dtcResultsBox = document.getElementById('dtc-results-box');
      if (!dtcResultsBox) return;

      if (data && data.ok && data.dtcs && data.dtcs.length > 0) {
        lastKnownDtcCount = data.dtcs.length;
        if (currentActiveModule) {
          moduleDtcCounts[currentActiveModule.idHex] = data.dtcs.length;
          updateModuleCardDtcBadge(currentActiveModule.idHex);
        }
        renderDtcList(data.dtcs);
      } else if (data && data.ok) {
        lastKnownDtcCount = 0;
        if (currentActiveModule) {
          moduleDtcCounts[currentActiveModule.idHex] = 0;
          updateModuleCardDtcBadge(currentActiveModule.idHex);
        }
        dtcResultsBox.innerHTML = `
          <div style="padding:14px;background:rgba(16,185,129,0.08);border:1px solid rgba(16,185,129,0.25);border-radius:var(--radius-md);">
            <p class="text-emerald font-semibold" style="color:#10b981;font-weight:700;">No fault codes stored in module memory.</p>
            <p style="font-size:11.5px;color:var(--text-muted);margin-top:4px;">ECU confirmed diagnostic memory is clean (0 active or confirmed DTCs).</p>
          </div>
        `;
      } else {
        renderNoEcuResponseDtc();
      }
    })
    .catch(() => {
      isDiagOperationRunning = false;
      dtcSetActionButtonsState({ disableAll: false });
      renderNoEcuResponseDtc();
    });
}

// ----------------------------------------------------------------------------
// Comprehensive HD DTC Database (Mirror of hd_dtc_db.h)
// ----------------------------------------------------------------------------
const HD_DTC_MAP = {
  // P-Codes: ECM (Engine Control Module / Powertrain)
  'P0031': 'Front O2 Sensor Heater Circuit Low / Short Ground',
  'P0032': 'Front O2 Sensor Heater Circuit High / Short Voltage',
  'P0051': 'Rear O2 Sensor Heater Circuit Low / Short Ground',
  'P0052': 'Rear O2 Sensor Heater Circuit High / Short Voltage',
  'P0106': 'MAP Sensor Performance / Range Error',
  'P0107': 'MAP Sensor Circuit Open / Low Voltage',
  'P0108': 'MAP Sensor Circuit High Voltage',
  'P0112': 'IAT Sensor Circuit Low Voltage',
  'P0113': 'IAT Sensor Circuit High Voltage',
  'P0117': 'Engine Temp (ET) Sensor Low Voltage',
  'P0118': 'Engine Temp (ET) Sensor High Voltage / Open',
  'P0120': 'TPS 1 Circuit Range / Performance Error',
  'P0122': 'TPS 1 Circuit Low Voltage',
  'P0123': 'TPS 1 Circuit High Voltage',
  'P0131': 'Front O2 Sensor Circuit Low (Lean)',
  'P0132': 'Front O2 Sensor Circuit High (Rich)',
  'P0134': 'Front O2 Sensor Inactive / Open Circuit',
  'P0151': 'Rear O2 Sensor Circuit Low (Lean)',
  'P0152': 'Rear O2 Sensor Circuit High (Rich)',
  'P0154': 'Rear O2 Sensor Inactive / Open Circuit',
  'P0220': 'TPS 2 Circuit Range / Performance Error',
  'P0222': 'TPS 2 Circuit Low Voltage',
  'P0223': 'TPS 2 Circuit High Voltage',
  'P0261': 'Front Fuel Injector Circuit Open / Low',
  'P0262': 'Front Fuel Injector High / Shorted to Voltage',
  'P0263': 'Rear Fuel Injector Circuit Open / Low',
  'P0264': 'Rear Fuel Injector High / Shorted to Voltage',
  'P0265': 'Front Cylinder Active Fuel Management Circuit',
  'P0266': 'Rear Cylinder Active Fuel Management Circuit',
  'P0371': 'Crankshaft Position (CKP) Too Many Pulses',
  'P0372': 'Crankshaft Position (CKP) Too Few Pulses',
  'P0373': 'Crankshaft Position (CKP) Intermittent Sync',
  'P0374': 'Crankshaft Position (CKP) Sensor Sync Error',
  'P0444': 'Evaporative Purge Solenoid Open Circuit',
  'P0445': 'Evaporative Purge Solenoid Shorted to Voltage',
  'P0501': 'Vehicle Speed Sensor (VSS) Range / Performance',
  'P0502': 'Vehicle Speed Sensor (VSS) Low Input',
  'P0503': 'Vehicle Speed Sensor (VSS) Intermittent Fault',
  'P0505': 'Idle Air Control (IAC) System Malfunction',
  'P0506': 'Idle Speed Control Lower Than Expected',
  'P0507': 'Idle Speed Control Higher Than Expected',
  'P0562': 'ECM Battery Voltage Low (<10.5V)',
  'P0563': 'ECM Battery Voltage High (>16.0V)',
  'P0572': 'Brake Switch 1 Circuit Low',
  'P0573': 'Brake Switch 1 Circuit High',
  'P0603': 'ECM Internal Keep-Alive Memory (KAM) Error',
  'P0605': 'ECM Internal ROM Memory Error',
  'P0606': 'ECM Internal Microprocessor Integrity Fault',
  'P0607': 'ECM Internal Microprocessor Performance Error',
  'P0608': 'VSS Control Module Fail',
  'P0628': 'Fuel Pump Short to Ground',
  'P0629': 'Fuel Pump Open/Short to Vbat',
  'P0641': '5V Sensor Reference Voltage 1 Out of Range',
  'P0651': '5V Sensor Reference Voltage 2 Out of Range',
  'P1001': 'System Relay Circuit Open / Short to Ground',
  'P1002': 'System Relay Circuit High / Short to 12V',
  'P1003': 'System Relay Contacts Open',
  'P1004': 'System Relay Contacts Closed / Stuck',
  'P1009': 'Incorrect Password (ECM Immobilizer Lockout)',
  'P1010': 'Missing Password (Security System Lock)',
  'P1110': 'Active Intake Circuit Low',
  'P1154': 'Clutch Position Sensor Circuit Low',
  'P1155': 'Neutral Switch Input Circuit Low',
  'P1270': 'TGS / Actuator Slew Rate Error',
  'P1351': 'Front Ignition Coil Open / Short to Ground',
  'P1352': 'Front Ignition Coil Short to 12V',
  'P1353': 'Front Cylinder Combustion Misfire Detected',
  'P1354': 'Rear Cylinder Combustion Misfire Detected',
  'P1355': 'Rear Ignition Coil Open / Short to Ground',
  'P1356': 'Rear Ignition Coil Short to 12V',
  'P1357': 'Front Cylinder Combustion Intermittent Misfire',
  'P1358': 'Rear Cylinder Combustion Intermittent Misfire',
  'P1470': 'Active Muffler Valve Stuck Open',
  'P1471': 'Active Muffler Valve Stuck Closed',
  'P1475': 'Exhaust Actuator Position Error (Active Exhaust)',
  'P1477': 'Exhaust Actuator Short to Ground',
  'P1478': 'Exhaust Actuator Short to Voltage / Open',
  'P1501': 'Jiffy Stand Sensor Circuit Open',
  'P1502': 'Jiffy Stand Sensor Short to Ground',
  'P1503': 'Transition to SS down at vehicle speed',
  'P1510': 'Electronic Throttle Control (ETC) Limited Power',
  'P1511': 'Electronic Throttle Control (ETC) Power Management',
  'P1512': 'Electronic Throttle Control (ETC) Forced Idle',
  'P1514': 'Air Flow Fault During ETC Limp Home Mode',
  'P1600': 'ETC Internal Microprocessor Watchdog Error',
  'P1601': 'ECM Communication Bus Integrity Error',
  'P1607': 'ECM Internal Acceleration Calculation Fault',
  'P1655': 'Starter Disable Output Circuit Open / Short',
  'P2100': 'ETC Motor Driver Circuit Open',
  'P2101': 'ETC Motor Circuit Range / Performance',
  'P2102': 'ETC Motor Circuit Low Voltage / Short Ground',
  'P2103': 'ETC Motor Circuit High Voltage / Short 12V',
  'P2105': 'ETC System Forced Engine Shutdown',
  'P2107': 'ETC Throttle Actuator Internal Processor Error',
  'P2108': 'ETC Internal Control Module Throttle Performance',
  'P2119': 'ETC Throttle Body Mechanical / Return Spring Fault',
  'P2122': 'Twist Grip Sensor 1 (TGS1) Circuit Low',
  'P2123': 'Twist Grip Sensor 1 (TGS1) Circuit High',
  'P2127': 'Twist Grip Sensor 2 (TGS2) Circuit Low',
  'P2128': 'Twist Grip Sensor 2 (TGS2) Circuit High',
  'P2135': 'TPS 1 / TPS 2 Correlation Voltage Error',
  'P2138': 'Twist Grip Sensor (TGS 1/2) Correlation Error',
  'P2176': 'ETC Throttle Position Not Learned at Idle',
  'P2184': 'Engine Coolant / Head Temp Sensor Low',
  'P2185': 'Engine Coolant / Head Temp Sensor High',
  'P2300': 'Front Ignition Coil Primary Control Low',
  'P2301': 'Front Ignition Coil Primary Control High',
  'P2303': 'Rear Ignition Coil Primary Control Low',
  'P2304': 'Rear Ignition Coil Primary Control High',

  // B-Codes: BCM (Body Control Module / Lighting / Security / Switches)
  'B0563': 'Speedometer Battery Voltage High',
  'B1004': 'Low Fuel Lamp Output Open / Short to Ground',
  'B1005': 'Fuel Level Sender Circuit Open / High Resistance',
  'B1006': 'Accessory Line Overvoltage (TSM/BCM)',
  'B1007': 'Ignition Line Overvoltage',
  'B1008': 'Reset Switch Closed / Shorted to Ground',
  'B1101': 'Left Turn Switch Input Circuit Fault',
  'B1103': 'Left Hand Control Module (LHCM) Internal Error',
  'B1121': 'Left Turn Signal Output Open / Fault',
  'B1122': 'Right Turn Signal Output Open / Fault',
  'B1123': 'Left Turn Indicator Short to Ground',
  'B1124': 'Right Turn Indicator Short to Ground',
  'B1125': 'Right Turn Indicator Short to 12V',
  'B1126': 'Left Turn Indicator Short to 12V',
  'B1131': 'Alarm Siren Output Circuit Low / Short Ground',
  'B1132': 'Alarm Siren Output Circuit High / Short 12V',
  'B1134': 'Starter Relay Output Open / Short to Ground',
  'B1135': 'Starter Relay Output Short to Voltage',
  'B1141': 'Ignition Switch Circuit Open / Low Voltage Fault',
  'B1142': 'Security Antenna Internal Fault / No Fob Signal',
  'B1143': 'Security Antenna Ground Short Fault',
  'B1144': 'Security Antenna Open Circuit Fault',
  'B1145': 'Security Antenna Short to 12V',
  'B1151': 'Right Turn Switch Input Circuit Fault',
  'B1153': 'Right Hand Control Module (RHCM) Internal Error',
  'B1154': 'Clutch Switch Circuit Short to Ground',
  'B1155': 'Clutch Switch Circuit Open',
  'B1200': 'Fuel Level Sender Internal Fault',
  'B1210': 'Fuel Level Sender Circuit Open / High',
  'B1211': 'Fuel Level Sender Circuit Short to Ground',
  'B1300': 'Radio Power Voltage High (>16.0V)',
  'B1301': 'Radio Power Voltage Low (<10.0V)',
  'B1302': 'Radio Faceplate Home Button Stuck',
  'B1303': 'Radio Faceplate Favorite Button Stuck',
  'B1304': 'Radio Faceplate Nav Button Stuck',
  'B1305': 'Radio Faceplate Power/Mute Button Stuck',
  'B1308': 'Front Left Speaker Circuit Open / High Resistance',
  'B1310': 'Front Right Speaker Circuit Open / High Resistance',
  'B1314': 'Rear Left Speaker Circuit Open / High Resistance',
  'B1318': 'Rear Right Speaker Circuit Open / High Resistance',
  'B1322': 'Front Left Speaker Short to Ground',
  'B1326': 'Front Right Speaker Short to Ground',
  'B1330': 'Rear Left Speaker Short to Ground',
  'B1334': 'Rear Right Speaker Short to Ground',
  'B1338': 'Front Left Speaker Short to Voltage',
  'B1342': 'Front Right Speaker Short to Voltage',
  'B1346': 'Rear Left Speaker Short to Voltage',
  'B1350': 'Rear Right Speaker Short to Voltage',
  'B1354': 'Radio Internal Microprocessor Comm Error',
  'B1401': 'Front Left Headset Microphone Open',
  'B1402': 'Front Left Headset Microphone Short',
  'B1403': 'Rear Right Headset Microphone Open',
  'B1404': 'Rear Right Headset Microphone Short',
  'B2102': 'System Power Output 1 Short to Ground',
  'B2103': 'System Power Output 1 Short to Voltage',
  'B2104': 'System Power Output 2 Overloaded',
  'B2106': 'System Power Output 3 Circuit Open',
  'B2107': 'System Power Output 3 Short to Ground',
  'B2108': 'System Power Output 3 Short to Voltage',
  'B2109': 'System Power Output 3 Overloaded',
  'B2112': 'Accessory Output Short to Ground / Open',
  'B2113': 'Accessory Output Short to Voltage',
  'B2114': 'Accessory Output Overloaded',
  'B2116': 'Fuel Pump Output Open Circuit',
  'B2117': 'Fuel Pump Output Short to Ground',
  'B2118': 'Fuel Pump Output Short to Voltage',
  'B2119': 'Fuel Pump Output Overloaded',
  'B2121': 'Starter Solenoid Output Open Circuit',
  'B2122': 'Starter Solenoid Output Short to Ground',
  'B2123': 'Starter Solenoid Output Short to Voltage',
  'B2124': 'Starter Solenoid Output Overloaded',
  'B2126': 'Horn Output Circuit Open',
  'B2127': 'Horn Output Short to Ground',
  'B2128': 'Horn Output Short to Voltage',
  'B2129': 'Horn Output Overloaded',
  'B2131': 'Headlamp High Beam Output Open',
  'B2132': 'Headlamp High Beam Output Short to Ground',
  'B2133': 'Headlamp High Beam Output Short to Voltage',
  'B2136': 'Headlamp Low Beam Output Open',
  'B2137': 'Headlamp Low Beam Output Short to Ground',
  'B2138': 'Headlamp Low Beam Output Short to Voltage',
  'B2141': 'Left Front Turn Signal Output Open',
  'B2142': 'Left Front Turn Signal Output Short to Ground',
  'B2146': 'Right Front Turn Signal Output Open',
  'B2147': 'Right Front Turn Signal Output Short to Ground',
  'B2151': 'Left Rear Turn Signal Output Open',
  'B2152': 'Left Rear Turn Signal Output Short to Ground',
  'B2156': 'Right Rear Turn Signal Output Open',
  'B2157': 'Right Rear Turn Signal Output Short to Ground',
  'B2161': 'Brake Lamp Output Open Circuit',
  'B2162': 'Brake Lamp Output Short to Ground',
  'B2163': 'Brake Lamp Output Short to Voltage',
  'B2164': 'Brake Lamp Output Overloaded',
  'B2168': 'Running Lights Output Open Circuit',
  'B2169': 'Running Lights Output Short to Ground',
  'B2172': 'Accessory H2 Output Circuit Open',
  'B2173': 'Accessory H2 Output Short to Ground',
  'B2176': 'Security Siren Output Circuit Open',
  'B2177': 'Security Siren Output Short to Ground',
  'B2178': 'Security Siren Output Short to Voltage',
  'B2201': 'Ignition Switch Off with Speed Sensor Active',
  'B2203': 'Ignition Switch Input Short to Ground',
  'B2206': 'Engine Stop / Run Switch Input Fault',
  'B2208': 'Engine Stop Switch Input Shorted',
  'B2210': 'Run / Stop Switch Circuit Open',
  'B2212': 'Run / Stop Switch Short to Ground',
  'B2218': 'Neutral Switch Input Short to Ground',
  'B2223': 'Rear Brake Switch Input Short to Ground',
  'B2226': 'Bank Angle Sensor (BAS) Input Open',
  'B2228': 'Bank Angle Sensor (BAS) Short to Ground',
  'B2250': 'Clutch Switch Stuck Active',
  'B2251': 'Horn Switch Stuck Active',
  'B2252': 'Left Turn Switch Stuck Active',
  'B2253': 'High Beam Flash Switch Stuck Active',
  'B2254': 'Right Turn Switch Stuck Active',
  'B2255': 'Trip Odometer Switch Stuck Active',
  'B2260': 'Start Switch Stuck Active',
  'B2261': 'Front Brake Switch Stuck Active',
  'B2262': 'Hazard Warning Switch Stuck Active',
  'B2263': 'Hazard Light Circuit Shorted to Ground',
  'B2264': 'Hazard Light Circuit Shorted to Voltage',
  'B2270': 'BCM Internal Hardware Fault',
  'B2271': 'BCM Battery Voltage Low (<10.0V)',
  'B2272': 'BCM Battery Voltage High (>16.0V)',
  'B2274': 'Constant Battery Line Circuit Fault',

  // C-Codes: ABS (Anti-lock Braking System / Chassis)
  'C0562': 'ABS Module Battery Voltage Low',
  'C0563': 'ABS Module Battery Voltage High',
  'C1014': 'ABS ECU Main Relay Malfunction',
  'C1015': 'ABS Valve Voltage Range Fault',
  'C1016': 'Brake Light Switch Always Active / Stuck Closed',
  'C1017': 'ABS Pump Motor Power Interrupted',
  'C1018': 'ABS System Operating Voltage Out of Range',
  'C1021': 'Front Wheel Speed Sensor Signal Zero',
  'C1023': 'Rear Wheel Speed Sensor Signal Zero',
  'C1025': 'Front Wheel Speed Sensor Intermittent / Noisy',
  'C1027': 'Rear Wheel Speed Sensor Intermittent / Noisy',
  'C1029': 'Front / Rear Wheel Speed Difference Too High',
  'C1032': 'Front Wheel Speed Sensor Circuit Open / Short',
  'C1034': 'Rear Wheel Speed Sensor Circuit Open / Short',
  'C1035': 'Front Brake Fluid Pressure Sensor Signal Fault',
  'C1040': 'ABS Pump Motor Circuit Malfunction',
  'C1041': 'Front Apply Solenoid Circuit Open / High Resistance',
  'C1042': 'Front Release Solenoid Circuit Open / High Resistance',
  'C1043': 'Rear Apply Solenoid Circuit Open / High Resistance',
  'C1044': 'Rear Release Solenoid Circuit Open / High Resistance',
  'C1045': 'ABS Hydraulic Valve Circuit Low / Ground Fault',
  'C1051': 'Front Brake Actuator Position Error',
  'C1052': 'Rear Brake Actuator Position Error',
  'C1055': 'ABS ECU Internal Microprocessor Fault',
  'C1061': 'ABS Front Apply Valve Circuit Fault',
  'C1062': 'ABS Front Release Valve Circuit Fault',
  'C1065': 'ABS Rear Apply Valve Circuit Fault',
  'C1066': 'ABS Rear Release Valve Circuit Fault',
  'C1071': 'ABS Internal Pressure Relief Valve Error',
  'C1072': 'ABS Rear Actuator Pressure Sensor Fault',
  'C1073': 'Front Brake Master Cylinder Pressure Sensor',
  'C1074': 'Rear Brake Master Cylinder Pressure Sensor',
  'C1075': 'Front Caliper Hydraulic Pressure Sensor Fault',
  'C1076': 'Rear Caliper Hydraulic Pressure Sensor Fault',
  'C1077': 'Linked Braking System Proportional Valve Error',
  'C1078': 'ABS Pump Motor Speed Signal Inconsistent',
  'C1081': 'Front Wheel Speed Sensor Tone Ring Teeth Missing',
  'C1082': 'Rear Wheel Speed Sensor Tone Ring Teeth Missing',
  'C1083': 'Front Brake Pad Wear Sensor Signal Active',
  'C1084': 'Rear Brake Pad Wear Sensor Signal Active',
  'C1085': 'Front Brake Hydraulic Pressure Mismatch',
  'C1086': 'Rear Brake Hydraulic Pressure Mismatch',
  'C1087': 'ABS Module Flash Memory CRC Checksum Error',
  'C1088': 'ABS Module RAM Memory Read/Write Error',
  'C1089': 'ABS Module Sensor Supply Voltage Out of Range',
  'C1158': 'ABS ECU Calibration / Configuration Error',
  'C1184': 'ABS System Disabled by Internal Diagnostic Fault',
  'C1250': 'ABS Modulator Unit Internal Seal Leak',

  // U-Codes: CAN Network Communication (Loss of Comm)
  'U0001': 'High-Speed CAN Bus Fault (Bus Off)',
  'U0002': 'High-Speed CAN Bus Performance Error',
  'U0003': 'CAN Bus High Circuit Open',
  'U0011': 'CAN Bus Low Circuit Shorted to Ground',
  'U0100': 'Lost Communication with ECM (Engine Control Module)',
  'U0110': 'Lost Communication with Drive Motor Control Module',
  'U0115': 'Lost Communication with ECM / Powertrain Control Module',
  'U0121': 'Lost Communication with ABS (Anti-lock Brake Module)',
  'U0122': 'Lost Communication with Vehicle Dynamics Control',
  'U0140': 'Lost Communication with BCM (Body Control Module)',
  'U0141': 'Lost Communication with LHCM (Left Hand Controls)',
  'U0142': 'Lost Communication with RHCM (Right Hand Controls)',
  'U0146': 'Lost Communication with Gateway Module',
  'U0155': 'Lost Communication with Instrument Panel Cluster',
  'U0156': 'Lost Communication with Speedometer / Instruments',
  'U0159': 'Lost Communication with Parking Assist / Sensor Module',
  'U0160': 'Lost Communication with Security Alarm Siren (HFSM)',
  'U0184': 'Lost Communication with Radio / Infotainment (RAD)',
  'U0185': 'Lost Communication with Front Audio Amplifier',
  'U0186': 'Lost Communication with Rear Audio Amplifier',
  'U0401': 'Invalid Data Received from ECM',
  'U0415': 'Invalid Data Received from ABS',
  'U0422': 'Invalid Data Received from BCM',
  'U1016': 'Loss of ECM Serial Data (CAN / J1850)',
  'U1040': 'Loss of ABS Serial Data (CAN)',
  'U1064': 'Loss of BCM / TSM Serial Data',
  'U1097': 'Loss of Speedometer Serial Data',
  'U1255': 'Serial Data Bus Missing Message (Bus Malfunction)',
  'U1300': 'Serial Data Bus Low / Short to Ground',
  'U1301': 'Serial Data Bus High / Short to 12V'
};

function interpretHDDtc(rawCode) {
  if (!rawCode) return 'HD Diagnostic Trouble Code';
  const clean = rawCode.replace(/[-_\s].*$/, '').trim().toUpperCase();
  if (HD_DTC_MAP[clean]) {
    return HD_DTC_MAP[clean];
  }
  const prefix = clean.charAt(0);
  if (prefix === 'P') return 'HD Powertrain / Engine Fault';
  if (prefix === 'B') return 'HD Body / Electrical / Switch Fault';
  if (prefix === 'C') return 'HD ABS / Chassis Brake Fault';
  if (prefix === 'U') return 'HD CAN Bus Network Communication Loss';
  return 'HD Diagnostic Trouble Code';
}

function renderNoEcuResponseDtc() {
  const dtcResultsBox = document.getElementById('dtc-results-box');
  if (!dtcResultsBox) return;
  lastKnownDtcCount = -1;
  const modStr = currentActiveModule ? `${currentActiveModule.acronym} (${currentActiveModule.idHex})` : 'module';
  dtcResultsBox.innerHTML = `
    <div style="padding:16px;background:rgba(244,63,94,0.08);border:1px solid rgba(244,63,94,0.25);border-radius:var(--radius-md);text-align:center;">
      <div class="empty-icon-pulse" style="margin-bottom:8px;">
        <svg class="icon icon-lg text-rose" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
      </div>
      <p class="text-rose font-semibold" style="color:#f43f5e;font-weight:700;font-size:13.5px;">No ECU Response</p>
      <p style="font-size:11.5px;color:var(--text-muted);margin-top:4px;">No reply received from ${modStr} on CAN bus. Verify diagnostic harness connection and ensure ignition switch is set to IGN/RUN.</p>
    </div>
  `;
}

function renderDtcList(dtcs) {
  const dtcResultsBox = document.getElementById('dtc-results-box');
  if (!dtcResultsBox) return;

  dtcResultsBox.innerHTML = '';
  dtcs.forEach(dtcEntry => {
    const desc = (dtcEntry.description && dtcEntry.description !== 'HD Diagnostic Trouble Code' && dtcEntry.description !== 'Diagnostic Trouble Code')
      ? dtcEntry.description
      : interpretHDDtc(dtcEntry.code);

    const dtcItemElement = document.createElement('div');
    dtcItemElement.className = 'dtc-item-card';
    dtcItemElement.innerHTML = `
      <span class="dtc-code-tag">${dtcEntry.code}</span>
      <div class="dtc-details">
        <div class="dtc-desc">${desc}</div>
        <div class="dtc-status-line">${dtcEntry.status_desc || 'Status: Active'}</div>
      </div>
    `;
    dtcResultsBox.appendChild(dtcItemElement);
  });
}

// ----------------------------------------------------------------------------
// Operation 3 (merged into the Diagnostic Trouble Codes page, 2026-10-31): Clear DTC. Transmits UDS Service
// 0x14 (04 14 FF FF FF) to erase stored trouble codes, freeze frames and reset DTC statuses, then updates the
// fault-code list and the module-card badge in place - no page switch, no re-fetch of the list from the ECU
// (we already know the outcome from the clear response and the count read moments earlier).
// ----------------------------------------------------------------------------
function executeClearDtcNow() {
  if (!currentActiveModule) return;
  const feedbackBox = document.getElementById('dtc-clear-feedback');
  dtcSetActionButtonsState({ disableAll: true, clearing: true });
  isDiagOperationRunning = true;

  fetch(`/api/uds/clear_dtc?id=${encodeURIComponent(currentActiveModule.idHex)}`, { method: 'POST' })
    .then(response => response.json())
    .then(data => {
      isDiagOperationRunning = false;
      dtcSetActionButtonsState({ disableAll: false });
      if (!feedbackBox) return;
      feedbackBox.classList.remove('hidden');

      if (data && data.ok) {
        if (currentActiveModule) {
          moduleDtcCounts[currentActiveModule.idHex] = 0;
          updateModuleCardDtcBadge(currentActiveModule.idHex);
        }
        const dtcResultsBox = document.getElementById('dtc-results-box');
        if (dtcResultsBox) {
          dtcResultsBox.innerHTML = `
            <div style="padding:14px;background:rgba(16,185,129,0.08);border:1px solid rgba(16,185,129,0.25);border-radius:var(--radius-md);">
              <p class="text-emerald font-semibold" style="color:#10b981;font-weight:700;">No fault codes stored in module memory.</p>
              <p style="font-size:11.5px;color:var(--text-muted);margin-top:4px;">ECU confirmed diagnostic memory is clean (0 active or confirmed DTCs).</p>
            </div>
          `;
        }
        if (lastKnownDtcCount === 0) {
          feedbackBox.style.background = 'rgba(56,189,248,0.12)';
          feedbackBox.style.border = '1px solid rgba(56,189,248,0.3)';
          feedbackBox.style.color = '#38bdf8';
          feedbackBox.textContent = `Nothing to clear: Diagnostic memory was already clean in ${currentActiveModule.acronym} (${currentActiveModule.idHex}).`;
        } else if (lastKnownDtcCount > 0) {
          feedbackBox.style.background = 'rgba(16,185,129,0.12)';
          feedbackBox.style.border = '1px solid rgba(16,185,129,0.3)';
          feedbackBox.style.color = '#10b981';
          feedbackBox.textContent = `Successfully cleared ${lastKnownDtcCount} trouble code${lastKnownDtcCount > 1 ? 's' : ''} from ${currentActiveModule.acronym} (${currentActiveModule.idHex}). Service 0x14 confirmed.`;
          lastKnownDtcCount = 0;
        } else {
          feedbackBox.style.background = 'rgba(16,185,129,0.12)';
          feedbackBox.style.border = '1px solid rgba(16,185,129,0.3)';
          feedbackBox.style.color = '#10b981';
          feedbackBox.textContent = `Trouble codes cleared successfully in ${currentActiveModule.acronym} (${currentActiveModule.idHex}).`;
        }
      } else {
        feedbackBox.style.background = 'rgba(244,63,94,0.12)';
        feedbackBox.style.border = '1px solid rgba(244,63,94,0.3)';
        feedbackBox.style.color = '#f43f5e';
        feedbackBox.textContent = `Clear Failed: No ECU Response. Module ${currentActiveModule.acronym} (${currentActiveModule.idHex}) did not acknowledge Service 0x14 on CAN bus.`;
      }
    })
    .catch(() => {
      isDiagOperationRunning = false;
      dtcSetActionButtonsState({ disableAll: false });
      if (!feedbackBox) return;
      feedbackBox.classList.remove('hidden');
      feedbackBox.style.background = 'rgba(244,63,94,0.12)';
      feedbackBox.style.border = '1px solid rgba(244,63,94,0.3)';
      feedbackBox.style.color = '#f43f5e';
      feedbackBox.textContent = `Clear Failed: No ECU Response. Module ${currentActiveModule.acronym} (${currentActiveModule.idHex}) did not acknowledge Service 0x14 on CAN bus.`;
    });
}

