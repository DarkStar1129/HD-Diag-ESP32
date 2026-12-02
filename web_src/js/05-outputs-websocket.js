// web_src/js/05-outputs-websocket.js - one part of the web UI script. build_web_ui.py joins web_src/js/*.js in name order
// into main.js (one shared global scope, same as a single file), so order matters.
// ----------------------------------------------------------------------------
// Operation 5: Set Module Outputs (ECM 0x7E0 & ABS 0x7E1 - UDS Service 0x2F)
// Includes:
//   1. ECM (0x7E0) 7 Core Actuator Command Map (Pulse 2s, Toggle, Test Output)
//   2. ABS (0x7E1) "ABS ACTUATOR TESTS" Command Map:
//      - Extended Session Switch: 02 10 03 00 00 00 00 00 to 0x7E1
//      - Periodic TesterPresent (2000ms): 02 3E 80 00 00 00 00 00 to 0x7E1
//      - ABS Hydraulic Pump Motor (DID 0x0540) -> Button: "Test Pump (1s)"
//        * Non-blocking 1000ms pulse: 06 2F 05 40 03 20 20 00 -> 04 2F 05 40 00 00 00 00
//      - Wheel Speed Safety Lock (km/h > 0): Disables button with "Disabled: Vehicle is Moving"
//      - Negative Response (NRC) Interception (03 7F 2F [NRC], e.g. 0x22 -> "Conditions Not Correct")
//      - 3000ms UI Timeout Guard ("ABS Module Communication Timeout")
//      - Failsafe Cleanup on exit/disconnect: 04 2F 05 40 00 00 00 00 + 02 10 01 00 00 00 00 00
// ----------------------------------------------------------------------------
const ABS_OUTPUT_ACTUATORS = [
  {
    did: '0540',
    didHex: '0x0540',
    targetId: '0x7E1',
    responseId: '0x7E9',
    label: 'ABS Hydraulic Pump Motor',
    btnText: 'Test Pump (1s)',
    mode: 'pulse_1s',
    pulseMs: 1000,
    txSession: '02 10 03 00 00 00 00 00',
    txHeartbeat: '02 3E 80 00 00 00 00 00',
    txOn: '06 2F 05 40 03 20 20 00',
    txReset: '04 2F 05 40 00 00 00 00',
    txDefaultSession: '02 10 01 00 00 00 00 00'
  }
];

const UDS_NRC_DESCRIPTIONS = {
  0x10: 'General Reject',
  0x11: 'Service Not Supported',
  0x12: 'Sub-Function Not Supported',
  0x13: 'Incorrect Message Length or Invalid Format',
  0x21: 'Busy Repeat Request',
  0x22: 'Conditions Not Correct',
  0x24: 'Request Sequence Error',
  0x31: 'Request Out of Range',
  0x33: 'Security Access Denied',
  0x72: 'General Programming Failure',
  0x78: 'Request Correctly Received - Response Pending',
  0x7E: 'Sub-Function Not Supported In Active Session',
  0x7F: 'Service Not Supported In Active Session'
};

let actuatorStates = {};
let actuatorGuardTimers = {};
let actuatorPulseUiTimers = {};
let outputsLastVoltage = 12.6;
let outputsLastRpm = 0;
let absOutputsLastVoltage = 12.6;
let absOutputsFrontWheelKmh = 0.0;
let absOutputsRearWheelKmh = 0.0;

function findAnyActuatorByDid(did) {
  const norm = String(did || '').replace(/^0x/i, '').toUpperCase().padStart(4, '0');
  return ABS_OUTPUT_ACTUATORS.find(a => a.did === norm);
}

function isAbsVehicleMoving() {
  if (absOutputsFrontWheelKmh > 0.0 || absOutputsRearWheelKmh > 0.0) return true;
  if (latestAbs0200Data) {
    if (Number(latestAbs0200Data.front_wheel_speed || 0) > 0.0) return true;
    if (Number(latestAbs0200Data.rear_wheel_speed || 0) > 0.0) return true;
    if (Number(latestAbs0200Data.rear_right_wheel_speed || 0) > 0.0) return true;
    if (Number(latestAbs0200Data.vehicle_speed || 0) > 0.0) return true;
  }
  if (latestEcm0200Data && Number(latestEcm0200Data.vehicle_speed || 0) > 0.0) {
    return true;
  }
  return false;
}

function getMaxAbsWheelSpeedKmh() {
  let maxSpd = Math.max(absOutputsFrontWheelKmh || 0, absOutputsRearWheelKmh || 0);
  if (latestAbs0200Data) {
    maxSpd = Math.max(
      maxSpd,
      Number(latestAbs0200Data.front_wheel_speed || 0),
      Number(latestAbs0200Data.rear_wheel_speed || 0),
      Number(latestAbs0200Data.rear_right_wheel_speed || 0),
      Number(latestAbs0200Data.vehicle_speed || 0)
    );
  }
  if (latestEcm0200Data) {
    maxSpd = Math.max(maxSpd, Number(latestEcm0200Data.vehicle_speed || 0));
  }
  return maxSpd;
}

function clearAllActuatorTimers() {
  Object.keys(actuatorGuardTimers).forEach(k => {
    if (actuatorGuardTimers[k]) clearTimeout(actuatorGuardTimers[k]);
  });
  Object.keys(actuatorPulseUiTimers).forEach(k => {
    if (actuatorPulseUiTimers[k]) clearTimeout(actuatorPulseUiTimers[k]);
  });
  actuatorGuardTimers = {};
  actuatorPulseUiTimers = {};
}

function showActuatorAlertBanner(msgText, bannerType, isAbsTarget) {
  const useAbs = isAbsTarget !== undefined ? isAbsTarget : isAbsActiveModule();
  const bannerEl = document.getElementById(useAbs ? 'abs-actuator-status-banner' : 'actuator-status-banner')
    || document.getElementById('actuator-status-banner');
  if (!bannerEl) return;
  bannerEl.className = 'actuator-banner ' + (bannerType || 'banner-error');
  bannerEl.classList.remove('hidden');
  const canLabel = useAbs ? 'CAN 0x7E1 &middot; SID 0x2F' : 'CAN 0x7E0 &middot; SID 0x2F';
  bannerEl.innerHTML = `
    <span>${msgText}</span>
    <span class="mono" style="font-size:11px;opacity:0.85;">${canLabel}</span>
  `;
}

function showBatteryWarningBanner(volts, msgText) {
  const battBanner = document.getElementById('actuator-battery-banner');
  if (!battBanner) return;
  if (volts > 0.5 && volts < 11.8) {
    battBanner.classList.remove('hidden');
    battBanner.innerHTML = `
      <span>&#9888; ${msgText || ('LOW BATTERY SAFEGUARD: Battery voltage dropped to ' + Number(volts).toFixed(1) + 'V (< 11.8V) during service testing!')}</span>
      <span class="mono">${Number(volts).toFixed(2)} V</span>
    `;
  } else {
    battBanner.classList.add('hidden');
  }
}

function updateAbsOutputsHeaderTelemetry(volts, frontKmh, rearKmh) {
  if (volts !== undefined && volts !== null && !isNaN(Number(volts)) && Number(volts) > 0) {
    absOutputsLastVoltage = Number(volts);
  }
  if (frontKmh !== undefined && frontKmh !== null && !isNaN(Number(frontKmh))) {
    absOutputsFrontWheelKmh = Number(frontKmh);
  }
  if (rearKmh !== undefined && rearKmh !== null && !isNaN(Number(rearKmh))) {
    absOutputsRearWheelKmh = Number(rearKmh);
  }

  const maxKmh = getMaxAbsWheelSpeedKmh();
  const moving = maxKmh > 0.0;

  const speedPill = document.getElementById('abs-outputs-speed-pill');
  if (speedPill) {
    speedPill.className = 'ecm-state-pill ' + (moving ? 'state-red' : 'state-green');
    speedPill.textContent = moving
      ? `Disabled: Vehicle is Moving (${hdFmtSpeed(maxKmh)})`
      : `SPEED: ${hdFmtSpeed(0)} (STATIONARY)`;
  }

  const battPill = document.getElementById('abs-outputs-batt-pill');
  if (battPill) {
    const isLow = absOutputsLastVoltage < 11.8;
    battPill.className = 'ecm-state-pill ' + (isLow ? 'state-red' : 'state-green');
    battPill.textContent = `ABS VOLTS: ${absOutputsLastVoltage.toFixed(1)} V`;
  }

  const speedBanner = document.getElementById('abs-speed-interlock-banner');
  if (speedBanner) {
    speedBanner.classList.toggle('hidden', !moving);
    if (moving) {
      speedBanner.innerHTML = `
        <span>&#9888; Disabled: Vehicle is Moving (Wheel Speed ${hdFmtSpeed(maxKmh)} &gt; 0)</span>
        <span class="mono">0x7E1 SAFETY LOCK</span>
      `;
    }
  }

  // Update ABS Hydraulic Pump button (0x0540) state if vehicle speed lock changes
  if (document.getElementById('act-btn-0540')) {
    const cur0540 = actuatorStates['0540'] || { on: false, pulsing: false, loading: false, error: false };
    updateActuatorRowUi('0540', cur0540);
  }
}

function updateOutputsHeaderTelemetry(volts, rpm) {
  if (volts !== undefined && volts !== null && !isNaN(Number(volts)) && Number(volts) > 0) {
    outputsLastVoltage = Number(volts);
  }
  if (rpm !== undefined && rpm !== null && !isNaN(Number(rpm))) {
    outputsLastRpm = Number(rpm);
  }
  const vBadge = document.getElementById('outputs-batt-pill');
  if (vBadge) {
    const isLow = outputsLastVoltage < 11.8;
    vBadge.className = 'ecm-state-pill ' + (isLow ? 'state-red' : 'state-green');
    vBadge.textContent = `BATT: ${outputsLastVoltage.toFixed(1)} V`;
  }
  const rpmBadge = document.getElementById('outputs-rpm-pill');
  if (rpmBadge) {
    const isRunning = outputsLastRpm > 0;
    rpmBadge.className = 'ecm-state-pill ' + (isRunning ? 'state-red' : 'state-green');
    rpmBadge.textContent = `RPM: ${outputsLastRpm.toFixed(0)}`;
  }
  showBatteryWarningBanner(outputsLastVoltage);
}

function updateActuatorRowUi(did, stateInfo) {
  const actuator = findAnyActuatorByDid(did);
  if (!actuator) return;

  const isAbsPump = actuator.did === '0540';
  const vehicleMoving = isAbsPump && isAbsVehicleMoving();

  const rowEl = document.getElementById(`actuator-row-${actuator.did}`);
  const btnEl = document.getElementById(`actuator-btn-${actuator.did}`);
  const pillEl = document.getElementById(`actuator-pill-${actuator.did}`);
  const frameEl = document.getElementById(`actuator-frame-${actuator.did}`);

  if (rowEl) {
    rowEl.classList.toggle('is-active', !!(stateInfo.loading || stateInfo.pulsing || stateInfo.on));
    rowEl.classList.toggle('is-error', !!(stateInfo.error || vehicleMoving));
  }

  if (frameEl && stateInfo.lastFrame) {
    frameEl.textContent = `TX: ${stateInfo.lastFrame}`;
  }

  if (pillEl) {
    if (vehicleMoving) {
      pillEl.className = 'ecm-state-pill state-red';
      pillEl.textContent = 'Disabled: Vehicle is Moving';
    } else if (stateInfo.loading) {
      pillEl.className = 'ecm-state-pill state-orange';
      pillEl.textContent = isAbsPump ? 'AWAITING ABS (0x7E9)...' : 'AWAITING ECU...';
    } else if (stateInfo.pulsing) {
      pillEl.className = 'ecm-state-pill state-orange';
      pillEl.textContent = isAbsPump ? 'PUMP PULSING (1s)' : (actuator.mode === 'pulse_2s' ? 'PULSING (2s)' : 'FIRING PULSE');
    } else if (stateInfo.on) {
      pillEl.className = 'ecm-state-pill state-orange';
      pillEl.textContent = 'ACTIVE (ON)';
    } else if (stateInfo.error) {
      pillEl.className = 'ecm-state-pill state-red';
      pillEl.textContent = stateInfo.errorTag || 'TIMEOUT / ERR';
    } else {
      pillEl.className = 'ecm-state-pill state-green';
      pillEl.textContent = 'ECU CONTROL (IDLE)';
    }
  }

  if (btnEl) {
    if (vehicleMoving) {
      btnEl.disabled = true;
      btnEl.classList.remove('active-on');
      btnEl.innerHTML = `<span>Disabled: Vehicle is Moving</span>`;
    } else if (stateInfo.loading) {
      btnEl.disabled = true;
      btnEl.classList.remove('active-on');
      btnEl.innerHTML = `<span class="actuator-spinner"></span><span>Sending...</span>`;
    } else if (stateInfo.pulsing) {
      btnEl.disabled = true;
      btnEl.classList.add('active-on');
      const pulseLbl = isAbsPump ? 'Testing Pump (1s)...' : (actuator.mode === 'pulse_2s' ? 'Pulsing (2s)...' : 'Testing...');
      btnEl.innerHTML = `<span class="actuator-spinner"></span><span>${pulseLbl}</span>`;
    } else if (actuator.mode === 'toggle') {
      btnEl.disabled = false;
      btnEl.classList.toggle('active-on', !!stateInfo.on);
      btnEl.innerHTML = `<span>${stateInfo.on ? 'Toggle (ON)' : 'Toggle'}</span>`;
    } else {
      btnEl.disabled = false;
      btnEl.classList.remove('active-on');
      btnEl.innerHTML = `<span>${actuator.btnText}</span>`;
    }
  }
}

function handleActuatorWsResponse(msg) {
  if (!msg) return;
  const did = String(msg.did || '').replace(/^0x/i, '').toUpperCase().padStart(4, '0');
  const actuator = findAnyActuatorByDid(did);
  if (!actuator) return;

  const isAbs = (did === '0540' || String(msg.module || '').toLowerCase() === 'abs');

  // Clear the 3000ms frontend guard timer immediately upon receiving ECU response
  if (actuatorGuardTimers[did]) {
    clearTimeout(actuatorGuardTimers[did]);
    actuatorGuardTimers[did] = null;
  }

  const actuatorState = actuatorStates[did] || { on: false, pulsing: false, loading: false, error: false };
  actuatorState.loading = false;
  if (msg.tx_hex) {
    actuatorState.lastFrame = msg.tx_hex;
  }

  // Case 0: Neither the ABS nor the ECM reported a wheel speed, so the firmware could not confirm the bike is
  // stationary. Nothing was actuated: warn the operator and only retry if they confirm.
  if (msg.speed_unknown) {
    actuatorState.on = false;
    actuatorState.pulsing = false;
    actuatorState.error = false;
    actuatorStates[did] = actuatorState;
    updateActuatorRowUi(did, actuatorState);
    showActuatorAlertBanner('Wheel speed could not be read (no answer from ABS or ECM)', 'banner-timeout', isAbs);
    hdConfirm('The wheel speed could not be read - neither the ABS nor the ECM answered. Only continue if the ' +
      'motorcycle is stationary on a stand with both wheels still. Run ' + actuator.label + ' anyway?', 'Wheel speed unknown')
      .then(proceed => { if (proceed && isAbs) triggerAbsActuatorCommand(did, { confirmSpeed: true }); });
    return;
  }

  // Case 1: Automatic asynchronous pulse reset completed on ESP32 (04 2F <DID> 00 00 00 00)
  if (msg.auto_reset) {
    if (actuatorPulseUiTimers[did]) {
      clearTimeout(actuatorPulseUiTimers[did]);
      actuatorPulseUiTimers[did] = null;
    }
    actuatorState.on = false;
    actuatorState.pulsing = false;
    actuatorState.error = false;
    actuatorState.lastFrame = msg.tx_hex || actuator.txReset;
    actuatorStates[did] = actuatorState;
    updateActuatorRowUi(did, actuatorState);
    showActuatorAlertBanner(
      `${actuator.label} (${actuator.didHex}): 1s Pulse complete -> Returned Control to ECU [${msg.tx_hex || actuator.txReset}]`,
      'banner-ok',
      isAbs
    );
    return;
  }

  // Case 2: ECU did not reply (Timeout on CAN bus)
  if (!msg.got_reply && !msg.is_positive && !msg.is_negative) {
    actuatorState.on = false;
    actuatorState.pulsing = false;
    actuatorState.error = true;
    actuatorState.errorTag = isAbs ? 'ABS TIMEOUT' : 'NO RESPONSE';
    actuatorStates[did] = actuatorState;
    updateActuatorRowUi(did, actuatorState);
    showActuatorAlertBanner(
      isAbs ? 'ABS Module Communication Timeout' : 'Communication Timeout - No Response from ECU',
      'banner-timeout',
      isAbs
    );
    return;
  }

  // Case 3: Negative Response (03 7F 2F [NRC]) or Wheel Speed / RPM Safety Interlock
  if (msg.is_negative || msg.rpm_interlock || msg.speed_interlock) {
    actuatorState.on = false;
    actuatorState.pulsing = false;
    actuatorState.error = true;
    const nrcCode = Number(msg.nrc || 0x22);
    const nrcHex = nrcCode.toString(16).toUpperCase().padStart(2, '0');
    const nrcDesc = UDS_NRC_DESCRIPTIONS[nrcCode] || 'Conditions Not Correct';

    if (msg.speed_interlock) {
      actuatorState.errorTag = 'Disabled: Vehicle is Moving';
      actuatorStates[did] = actuatorState;
      updateActuatorRowUi(did, actuatorState);
      showActuatorAlertBanner('Disabled: Vehicle is Moving (Wheel Speed > 0 ' + hdSpeedUnit() + ')', 'banner-error', isAbs);
      return;
    }

    actuatorState.errorTag = msg.rpm_interlock ? 'RPM INTERLOCK' : `NRC 0x${nrcHex} (${nrcDesc})`;
    actuatorStates[did] = actuatorState;
    updateActuatorRowUi(did, actuatorState);

    const nrcBannerMsg = isAbs
      ? `ABS Negative Response (03 7F 2F ${nrcHex}): ${nrcDesc}`
      : (msg.message || `ECU Negative Response (03 7F 2F ${nrcHex}): ${nrcDesc}`);
    showActuatorAlertBanner(nrcBannerMsg, 'banner-error', isAbs);
    return;
  }

  // Case 4: Positive Response (0x6F)
  actuatorState.error = false;
  if (msg.state === 2 || (actuator.mode !== 'toggle' && msg.requested_state === 1)) {
    actuatorState.pulsing = true;
    actuatorState.on = true;
    const pulseMs = Number(msg.pulse_ms) || actuator.pulseMs || (isAbs ? 1000 : 1200);
    showActuatorAlertBanner(
      `${actuator.label} (${actuator.didHex}): Active [${msg.tx_hex || actuator.txOn}] -> Auto-reset in ${pulseMs} ms [${actuator.txReset}]`,
      'banner-ok',
      isAbs
    );
    if (actuatorPulseUiTimers[did]) clearTimeout(actuatorPulseUiTimers[did]);
    actuatorPulseUiTimers[did] = setTimeout(() => {
      const actuatorState = actuatorStates[did];
      if (actuatorState && actuatorState.pulsing) {
        actuatorState.pulsing = false;
        actuatorState.on = false;
        actuatorState.lastFrame = actuator.txReset;
        updateActuatorRowUi(did, actuatorState);
        showActuatorAlertBanner(
          `${actuator.label} (${actuator.didHex}): Returned Control to ECU [${actuator.txReset}]`,
          'banner-ok',
          isAbs
        );
      }
    }, pulseMs + 450);
  } else if (msg.state === 1) {
    actuatorState.pulsing = false;
    actuatorState.on = true;
    showActuatorAlertBanner(
      `${actuator.label} (${actuator.didHex}): Toggled ON [${msg.tx_hex || actuator.txOn}] (0x6F Confirmed)`,
      'banner-ok',
      isAbs
    );
  } else {
    actuatorState.pulsing = false;
    actuatorState.on = false;
    showActuatorAlertBanner(
      `${actuator.label} (${actuator.didHex}): Returned to ECU [${msg.tx_hex || actuator.txOff || actuator.txReset}] (0x6F Confirmed)`,
      'banner-ok',
      isAbs
    );
  }

  actuatorStates[did] = actuatorState;
  updateActuatorRowUi(did, actuatorState);
}

// Dedicated ABS Actuator Trigger (CAN ID 0x7E1 · Service 0x2F · DID 0x0540)
function triggerAbsActuatorCommand(did, opts) {
  const confirmSpeed = !!(opts && opts.confirmSpeed);   // operator acknowledged "wheel speed unknown"
  const normDid = String(did || '0540').replace(/^0x/i, '').toUpperCase().padStart(4, '0');
  const actuator = ABS_OUTPUT_ACTUATORS.find(actuatorEntry => actuatorEntry.did === normDid) || ABS_OUTPUT_ACTUATORS[0];
  if (!actuator) return;

  // 1. Wheel Speed Safety Lock (km/h > 0):
  //    Refuse execution of the pump actuator test if the vehicle is moving (km/h > 0)
  //    and disable the button on the UI dashboard with a warning notice ("Disabled: Vehicle is Moving").
  if (isAbsVehicleMoving()) {
    const lockState = actuatorStates[actuator.did] || { on: false, pulsing: false, loading: false, error: true };
    lockState.error = true;
    lockState.errorTag = 'Disabled: Vehicle is Moving';
    actuatorStates[actuator.did] = lockState;
    updateActuatorRowUi(actuator.did, lockState);
    showActuatorAlertBanner('Disabled: Vehicle is Moving (Wheel Speed > 0 ' + hdSpeedUnit() + ')', 'banner-error', true);
    return;
  }

  const actuatorState = actuatorStates[actuator.did] || { on: false, pulsing: false, loading: false, error: false };
  if (actuatorState.loading || actuatorState.pulsing) return;

  actuatorState.loading = true;
  actuatorState.error = false;
  actuatorState.lastFrame = actuator.txOn;
  actuatorStates[actuator.did] = actuatorState;
  updateActuatorRowUi(actuator.did, actuatorState);

  // 2. UI Timeout Guard (3000ms):
  //    Start a 3-second safeguard timer in the web UI. If no response confirmation
  //    arrives within 3000ms, reset the button state and flash "ABS Module Communication Timeout".
  if (actuatorGuardTimers[actuator.did]) {
    clearTimeout(actuatorGuardTimers[actuator.did]);
  }
  actuatorGuardTimers[actuator.did] = setTimeout(() => {
    actuatorGuardTimers[actuator.did] = null;
    const actuatorState = actuatorStates[actuator.did];
    if (actuatorState && actuatorState.loading) {
      actuatorState.loading = false;
      actuatorState.pulsing = false;
      actuatorState.on = false;
      actuatorState.error = true;
      actuatorState.errorTag = 'ABS TIMEOUT (3s)';
      updateActuatorRowUi(actuator.did, actuatorState);
      showActuatorAlertBanner('ABS Module Communication Timeout', 'banner-timeout', true);
    }
  }, 3000);

  // 3. Send WebSocket Action Payload: {"action":"control_abs_output","did":"0540","state":1}
  const actionPayload = JSON.stringify({
    action: 'control_abs_output',
    module: 'abs',
    target_id: '0x7E1',
    did: actuator.did,
    state: 1,
    confirm_speed: confirmSpeed ? 1 : 0
  });

  if (telemetryWs && telemetryWs.readyState === WebSocket.OPEN) {
    try {
      telemetryWs.send(actionPayload);
      return;
    } catch (e) {}
  }

  fetch(`/api/uds/outputs?id=0x7E1&module=abs&did=0x${encodeURIComponent(actuator.did)}&state=1${confirmSpeed ? '&confirm_speed=1' : ''}`, {
    method: 'POST',
    cache: 'no-store'
  })
    .then(response => response.json())
    .then(data => {
      if (data && data.type === 'actuator_response') {
        handleActuatorWsResponse(data);
      }
    })
    .catch(() => {});
}

function triggerActuatorCommand(did) {
  // ECM output tests use ecmOutCmd(); this entry point only serves the ABS pump test.
  triggerAbsActuatorCommand(String(did || '').replace(/^0x/i, '').toUpperCase().padStart(4, '0'));
}

function cleanupAbsModuleOutputs(manualReset) {
  clearAllActuatorTimers();
  ABS_OUTPUT_ACTUATORS.forEach(actuator => {
    actuatorStates[actuator.did] = {
      on: false,
      pulsing: false,
      loading: false,
      error: false,
      lastFrame: actuator.txReset
    };
    updateActuatorRowUi(actuator.did, actuatorStates[actuator.did]);
  });

  // Failsafe Cleanup Routine for ABS (0x7E1):
  // Immediately sends UDS Reset frame (04 2F 05 40 00 00 00 00) + Default Session drop (02 10 01 00 00 00 00 00)
  // to 0x7E1 and stops the 2000ms 02 3E 80 00 00 00 00 00 TesterPresent heartbeat.
  if (telemetryWs && telemetryWs.readyState === WebSocket.OPEN) {
    try {
      telemetryWs.send(JSON.stringify({
        action: 'cleanup_abs_outputs',
        module: 'abs',
        target_id: '0x7E1',
        reset_frame: '04 2F 05 40 00 00 00 00',
        session_reset: '02 10 01 00 00 00 00 00'
      }));
    } catch (e) {}
  }
  fetch('/api/uds/outputs/cleanup?module=abs&id=0x7E1', { method: 'POST', keepalive: true }).catch(() => {});

  if (manualReset) {
    showActuatorAlertBanner(
      'ABS Failsafe Cleanup: Sent 04 2F 05 40 00 00 00 00 + Default Session (02 10 01 00 00 00 00 00) to 0x7E1',
      'banner-ok',
      true
    );
  }
}

function cleanupModuleOutputs(manualReset) {
  ecmSpcExit(false);
  if (isAbsActiveModule()) {
    cleanupAbsModuleOutputs(manualReset);
    return;
  }
  ecmOutExit(manualReset);
}

// ----------------------------------------------------------------------------
// WebSocket Receiver for Real-Time UDS Telemetry (DID 0x0200 & SID 0x2F)
// ----------------------------------------------------------------------------
// Operator heartbeat for the firmware's output deadman (see serviceOperatorDeadman() in web_server.cpp): if an
// output is on and the firmware hears nothing for 4 s, it returns every output to the ECUs. Sent every second;
// falls back to HTTP while an output page is open and the WebSocket is down.
setInterval(() => {
  if (!hdAuth.token) return;
  if (telemetryWs && telemetryWs.readyState === WebSocket.OPEN) {
    try { telemetryWs.send('{"action":"heartbeat"}'); return; } catch (e) {}
  }
  if (typeof ecmOut !== 'undefined' && ecmOut.open) {
    fetch('/api/heartbeat', { method: 'POST', cache: 'no-store', hdNoAuthPrompt: true }).catch(() => {});
  }
}, 1000);

function initTelemetryWebSocket() {
  if (!window.WebSocket) return;
  if (telemetryWs && (telemetryWs.readyState === WebSocket.OPEN || telemetryWs.readyState === WebSocket.CONNECTING)) {
    return;
  }

  try {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    if (!hdAuth.token) return;   // connected again by hdAuth.onLogin once logged in
    const wsUrl = `${proto}//${window.location.host}/ws?t=${encodeURIComponent(hdAuth.token)}`;
    telemetryWs = new WebSocket(wsUrl);

    telemetryWs.onopen = () => {
      if (ecmStreamActive && currentActiveOperation === 'inputs') {
        const modKey = getActiveInputsModuleKey();
        if (isInputsKey(modKey)) {
          try {
            telemetryWs.send(JSON.stringify({ cmd: 'start_stream', module: modKey, id: activeModuleHex(), did: '0200' }));
          } catch (e) {}
        }
      } else if (currentActiveOperation === 'outputs') {
        try {
          if (isAbsActiveModule()) {
            telemetryWs.send(JSON.stringify({ action: 'enter_abs_outputs', module: 'abs', target_id: '0x7E1' }));
          } else if (isEcmActiveModule()) {
            telemetryWs.send(JSON.stringify({ action: 'enter_outputs' }));
          }
        } catch (e) {}
      }
    };

    telemetryWs.onmessage = (event) => {
      if (!event || !event.data) return;
      try {
        const msg = JSON.parse(event.data);
        const normalizedDid = String(msg.did || '').replace(/^0x/i, '').toUpperCase();
        const normalizedMod = String(msg.module || '').toLowerCase();

        if (msg.type === 'live_data' && normalizedDid === '0200' && msg.data) {
          if (msg.gen_layout !== undefined) {
            const genErr = document.getElementById('gen-inputs-error-banner');
            if (genErr) genErr.classList.add('hidden');
            updateGenInputs0200Dom(msg.data, msg.gen_layout);
          } else if (normalizedMod === 'abs') {
            const absErr = document.getElementById('abs-inputs-error-banner');
            if (absErr) absErr.classList.add('hidden');
            updateAbsInputs0200Dom(msg.data);
          } else if (normalizedMod === 'bcm') {
            const bcmErr = document.getElementById('bcm-inputs-error-banner');
            if (bcmErr) bcmErr.classList.add('hidden');
            updateBcmInputs0200Dom(msg.data);
          } else {
            const errBanner = document.getElementById('ecm-inputs-error-banner');
            if (errBanner) errBanner.classList.add('hidden');
            updateEcmInputs0200Dom(msg.data);
            if (msg.data.battery_voltage !== undefined) {
              updateOutputsHeaderTelemetry(msg.data.battery_voltage, msg.data.engine_speed);
            }
          }
        } else if (msg.type === 'ecm_out' || msg.type === 'bcm_out' || msg.type === 'abs_out') {
          const msgKind = msg.type === 'bcm_out' ? 'bcm' : (msg.type === 'abs_out' ? 'abs' : 'ecm');
          if (msg.event === 'status' && msgKind === outModuleKind()) ecmOutApplyStatus(msg);
        } else if (msg.type === 'actuator_response') {
          handleActuatorWsResponse(msg);
        } else if (msg.type === 'abs_outputs_telemetry') {
          updateAbsOutputsHeaderTelemetry(msg.battery_voltage, msg.front_wheel_speed, msg.rear_wheel_speed);
        } else if (msg.type === 'battery_warning') {
          updateOutputsHeaderTelemetry(msg.voltage, msg.rpm);
          showBatteryWarningBanner(msg.voltage, msg.message);
        } else if (msg.type === 'outputs_telemetry') {
          updateOutputsHeaderTelemetry(msg.battery_voltage, msg.engine_speed);
        } else if (msg.type === 'failsafe') {
          // The firmware's deadman released every output (no heartbeat from this UI for 4 s).
          showActuatorAlertBanner(msg.message || 'All outputs were returned to the ECUs (failsafe).', 'banner-error', true);
          const outMsg = document.getElementById('ecmout-msg');
          if (outMsg) { outMsg.textContent = msg.message || ''; outMsg.className = 'actuator-banner banner-error'; }
          if (ecmOut.open) ecmOutRefresh();
        } else if (msg.type === 'actuator_cleanup') {
          const isAbsClean = (normalizedMod === 'abs');
          showActuatorAlertBanner(
            msg.message || (isAbsClean
              ? 'ABS Hydraulic Pump Motor (0x0540) returned to ECU (04 2F 05 40 00 00 00 00) + Default Session (02 10 01)'
              : 'Returned all 7 actuators to ECU control (0x00) + Default Session (02 10 01)'),
            'banner-ok',
            isAbsClean
          );
        }
      } catch (err) {
        /* Ignore non-JSON frames */
      }
    };

    telemetryWs.onclose = () => {
      telemetryWs = null;
    };
    telemetryWs.onerror = () => {};
  } catch (e) {
    telemetryWs = null;
  }
}

function renderModuleOutputsView() {
  const container = document.getElementById('op-content-container');
  if (!container) return;

  clearAllActuatorTimers();

  // Branch 1: ABS Module (0x7E1) -> database-driven output tests (same page as ECM/BCM,
  // catalogue chosen from the ABS Calibration ID - see abs_outputs.h)
  if (isAbsActiveModule()) {
    ecmOut.base = '/api/abs/outputs';
    renderEcmOutputsView();
    return;
  }

  // Branch 1A: BCM (0x7E2) -> database-driven output tests (same page as the ECM)
  if (isBcmActiveModule()) {
    ecmOut.base = '/api/bcm/outputs';
    renderEcmOutputsView();
    return;
  }

  // Branch 1C: SPDO (0x7F2) -> database-driven output tests (same page as ECM/BCM/ABS - see spdo_outputs.h)
  if (isSpdoActiveModule()) {
    ecmOut.base = '/api/spdo/outputs';
    renderEcmOutputsView();
    return;
  }

  // Branch 1B: Non-ECM/BCM/ABS/SPDO Modules (e.g., LHC 0x7E3, RHC 0x7E5, RAD 0x7F1)
  if (!isEcmActiveModule()) {
    const modHex = currentActiveModule ? currentActiveModule.idHex : '0x7E2';
    const modAbbr = currentActiveModule ? (currentActiveModule.acronym || modHex) : 'BCM';
    container.innerHTML = `
      <div class="results-card" data-module="${modHex}">
        <div class="results-header-row">
          <span class="results-title">${modAbbr} Module Outputs</span>
        </div>
        <div style="padding:16px;background:rgba(245,158,11,0.08);border:1px solid rgba(245,158,11,0.28);border-radius:var(--radius-md);color:#fcd34d;font-size:12.5px;">
          Output tests are available for <strong>ECM (0x7E0)</strong>, <strong>BCM (0x7E2)</strong>, <strong>ABS (0x7E1)</strong> and <strong>SPDO (0x7F2)</strong>. Use <strong>Read Module Inputs</strong> on <strong>${modAbbr} (${modHex})</strong> to monitor live switch &amp; security states.
        </div>
      </div>
    `;
    return;
  }

  // Branch 2: ECM Module (CAN ID 0x7E0) -> database-driven output tests
  ecmOut.base = '/api/ecm/outputs';
  renderEcmOutputsView();
}

