// web_src/js/04-live-inputs.js - one part of the web UI script. build_web_ui.py joins web_src/js/*.js in name order
// into main.js (one shared global scope, same as a single file), so order matters.
// ----------------------------------------------------------------------------
// Operation 4: Read Module Inputs (ECM DID 0x0200 - Full 41 Dynamic Parameters)
// Families selected by calibration-ID prefix (see config.h): M8 (67/64/32107), TC_ETC (410/325/324/32109 + default), XL (329 / 'XL'), TC_CABLE (<300)
// ----------------------------------------------------------------------------
const ECM_DID_0200_PARAMETERS = [
  { key: 'battery_voltage',               label: 'Battery Voltage',                   unit: 'V',     decimals: 2 },
  { key: 'map_kpa',                       label: 'MAP Pressure',                      unit: 'kPa',   decimals: 2 },
  { key: 'map_volts',                     label: 'MAP Sensor Voltage',                unit: 'V',     decimals: 2 },
  { key: 'engine_temperature',            label: 'Engine Temperature',                unit: '°C',    decimals: 1 },
  { key: 'engine_temperature_sensor',     label: 'Engine Temp. Sensor Voltage',       unit: 'V',     decimals: 2 },
  { key: 'intake_air_temperature',        label: 'Intake Air Temperature (IAT)',      unit: '°C',    decimals: 1 },
  { key: 'intake_air_temperature_sensor', label: 'Intake Air Temp. Sensor Voltage',   unit: 'V',     decimals: 2 },
  { key: 'throttle_position',             label: 'Throttle Position',                 unit: '%',     decimals: 2 },
  { key: 'throttle_position_sensor_1',    label: 'Throttle Position Sensor 1 (TPS1)', unit: 'V',     decimals: 2 },
  { key: 'throttle_position_sensor_2',    label: 'Throttle Position Sensor 2 (TPS2)', unit: 'V',     decimals: 2 },
  { key: 'twistgrip_position',            label: 'Twistgrip Position',                unit: '%',     decimals: 2 },
  { key: 'twistgrip_sensor_1',            label: 'Twistgrip Sensor 1 (TGS1)',         unit: 'V',     decimals: 2 },
  { key: 'twistgrip_sensor_2',            label: 'Twistgrip Sensor 2 (TGS2)',         unit: 'V',     decimals: 2 },
  { key: 'idle_set_speed',                label: 'Idle Set Speed',                    unit: 'RPM',   decimals: 0 },
  { key: 'engine_speed',                  label: 'Engine Speed',                      unit: 'RPM',   decimals: 0 },
  { key: 'vehicle_speed',                 label: 'Vehicle Speed',                     unit: 'km/h',  decimals: 0 },
  { key: 'front_closed_loop_integrator',  label: 'Front Closed Loop Integrator',      unit: '%',     decimals: 2 },
  { key: 'rear_closed_loop_integrator',   label: 'Rear Closed Loop Integrator',       unit: '%',     decimals: 2 },
  { key: 'front_adaptive_fuel_value',     label: 'Front Adaptive Fuel Value (AFV)',   unit: '%',     decimals: 2 },
  { key: 'rear_adaptive_fuel_value',      label: 'Rear Adaptive Fuel Value (AFV)',    unit: '%',     decimals: 2 },
  { key: 'front_oxygen_sensor',           label: 'Front Oxygen Sensor (O2)',          unit: 'V',     decimals: 2 },
  { key: 'rear_oxygen_sensor',            label: 'Rear Oxygen Sensor (O2)',           unit: 'V',     decimals: 2 },
  { key: 'injector_time_front',           label: 'Injector Time Front',               unit: 'ms',    decimals: 2 },
  { key: 'injector_time_rear',            label: 'Injector Time Rear',                unit: 'ms',    decimals: 2 },
  { key: 'spark_advance_front',           label: 'Spark Advance Front',               unit: 'deg',   decimals: 2 },
  { key: 'spark_advance_rear',            label: 'Spark Advance Rear',                unit: 'deg',   decimals: 2 },
  { key: 'front_spark_knock_retard',      label: 'Front Spark Knock Retard',          unit: 'deg',   decimals: 1 },
  { key: 'rear_spark_knock_retard',       label: 'Rear Spark Knock Retard',           unit: 'deg',   decimals: 1 },
  { key: 'idle_air_control_steps',        label: 'Idle Air Control Steps (IAC)',      unit: 'steps', decimals: 0 },
  { key: 'run_mode_flag',                 label: 'Run Mode Flag',                     unit: '',      isDiscrete: true },
  { key: 'tssm_security_state',           label: 'TSSM Security State',               unit: '',      isDiscrete: true },
  { key: 'bank_angle_sensor_mode',        label: 'Bank Angle Sensor Mode',            unit: '',      isDiscrete: true },
  { key: 'neutral_switch_input',          label: 'Neutral Switch Input',              unit: '',      isDiscrete: true },
  { key: 'clutch_lever_switch_state',     label: 'Clutch Lever Switch State',         unit: '',      isDiscrete: true },
  { key: 'gear_position',                 label: 'Gear Position',                     unit: '',      isDiscrete: true },
  { key: 'cruise_brake_input',            label: 'Cruise Brake Input',                unit: '',      isDiscrete: true },
  { key: 'cruise_set',                    label: 'Cruise Set Switch',                 unit: '',      isDiscrete: true },
  { key: 'cruise_res',                    label: 'Cruise Resume Switch',              unit: '',      isDiscrete: true },
  { key: 'cruise_enable_switch',          label: 'Cruise Enable Switch',              unit: '',      isDiscrete: true },
  { key: 'cruise_mode',                   label: 'Cruise Mode',                       unit: '',      isDiscrete: true },
  { key: 'cruise_rolloff_input',          label: 'Cruise Roll-Off Input',             unit: '',      isDiscrete: true }
];

// ----------------------------------------------------------------------------
// Operation 4B: ABS (0x7E1) Live Sensor Inputs (DID 0x0200)
// The ABS returns one of 4 layouts (families A-D, chosen by the firmware from the ABS
// calibration ID, see config.h 5B). The firmware only sends the parameters that exist in
// the active family, so rows are built from the keys present in each frame.
// ----------------------------------------------------------------------------
const ABS_DID_0200_PARAMETERS = [
  { key: 'front_wheel_speed',               label: 'Front Wheel Speed',                 unit: 'km/h', decimals: 2 },
  { key: 'rear_wheel_speed',                label: 'Rear Wheel Speed',                  unit: 'km/h', decimals: 2 },
  { key: 'rear_right_wheel_speed',          label: 'Rear Right Wheel Speed',            unit: 'km/h', decimals: 2 },
  { key: 'vehicle_speed',                   label: 'Vehicle Speed',                     unit: 'km/h', decimals: 2 },
  { key: 'abs_ecu_module_voltage',          label: 'Battery Voltage',                   unit: 'V',    decimals: 2 },
  { key: 'front_actuator_current',          label: 'Front Actuator Power',              unit: 'A',    decimals: 2 },
  { key: 'rear_actuator_current',           label: 'Rear Actuator Power',               unit: 'A',    decimals: 2 },
  { key: 'front_actuator_voltage',          label: 'Front Actuator Volts',              unit: 'V',    decimals: 2 },
  { key: 'rear_actuator_voltage',           label: 'Rear Actuator Volts',               unit: 'V',    decimals: 2 },
  { key: 'front_master_cylinder_pressure',  label: 'Front Master Cylinder Pressure',    unit: 'kPa',  decimals: 1 },
  { key: 'rear_master_cylinder_pressure',   label: 'Rear Master Cylinder Pressure',     unit: 'kPa',  decimals: 1 },
  { key: 'front_caliper_circuit_pressure',  label: 'Front Caliper Circuit Pressure',    unit: 'kPa',  decimals: 1 },
  { key: 'rear_caliper_circuit_pressure',   label: 'Rear Caliper Circuit Pressure',     unit: 'kPa',  decimals: 1 },
  { key: 'abs_enabled',                     label: 'ABS Enabled',                       unit: '',     isDiscrete: true },
  { key: 'abs_failed',                      label: 'ABS Failed',                        unit: '',     isDiscrete: true },
  { key: 'abs_active',                      label: 'ABS Active',                        unit: '',     isDiscrete: true },
  { key: 'front_wheel_sensor_fault',        label: 'Front Wheel Speed Sensor Fault',    unit: '',     isDiscrete: true },
  { key: 'rear_wheel_sensor_fault',         label: 'Rear Wheel Speed Sensor Fault',     unit: '',     isDiscrete: true },
  { key: 'rear_right_wheel_sensor_fault',   label: 'Rear Right Wheel Speed Sensor Fault', unit: '',   isDiscrete: true },
  { key: 'front_brake_switch',              label: 'Front Brake Switch',                unit: '',     isDiscrete: true },
  { key: 'rear_brake_switch',               label: 'Rear Brake Switch',                 unit: '',     isDiscrete: true },
  { key: 'pump_motor_status',               label: 'Pump Motor Status',                 unit: '',     isDiscrete: true },
  { key: 'front_inlet_status',              label: 'Front Inlet Status',                unit: '',     isDiscrete: true },
  { key: 'front_outlet_status',             label: 'Front Outlet Status',               unit: '',     isDiscrete: true },
  { key: 'rear_inlet_status',               label: 'Rear Inlet Status',                 unit: '',     isDiscrete: true },
  { key: 'rear_outlet_status',              label: 'Rear Outlet Status',                unit: '',     isDiscrete: true },
  { key: 'rear_right_inlet_status',         label: 'Rear Right Inlet Status',           unit: '',     isDiscrete: true },
  { key: 'rear_right_outlet_status',        label: 'Rear Right Outlet Status',          unit: '',     isDiscrete: true },
  { key: 'front_actuator',                  label: 'Front Actuator',                    unit: '',     isDiscrete: true },
  { key: 'rear_actuator',                   label: 'Rear Actuator',                     unit: '',     isDiscrete: true },
  { key: 'front_release_solenoid',          label: 'Front Release Solenoid',            unit: '',     isDiscrete: true },
  { key: 'front_apply_solenoid',            label: 'Front Apply Solenoid',              unit: '',     isDiscrete: true },
  { key: 'rear_release_solenoid',           label: 'Rear Release Solenoid',             unit: '',     isDiscrete: true },
  { key: 'rear_apply_solenoid',             label: 'Rear Apply Solenoid',               unit: '',     isDiscrete: true }
];

// Parameters actually present in a frame (keeps the table order). Before the first frame: empty.
function getAbsParamsForData(dataObj) {
  if (!dataObj || typeof dataObj !== 'object') return [];
  return ABS_DID_0200_PARAMETERS.filter(p => dataObj[p.key] !== undefined && dataObj[p.key] !== null);
}

// ----------------------------------------------------------------------------
// Operation 4C: BCM (0x7E2) Live Body & Security Inputs (DID 0x0200)
// The BCM returns one of 5 layouts (families A-E, chosen by the firmware from the BCM
// calibration ID, see config.h 5C). Only the parameters that exist in the active family
// are sent, so rows are built from the keys present in each frame.
// ----------------------------------------------------------------------------
const BCM_DID_0200_PARAMETERS = [
  { key: 'system_voltage', label: 'Battery Voltage (BCM)', unit: 'V', decimals: 2 },
  { key: 'oil_pressure_input_lamp', label: "Oil Pressure Input Lamp", unit: '', isDiscrete: true },
  { key: 'rear_brake_switch', label: "Rear Brake Switch", unit: '', isDiscrete: true },
  { key: 'neutral_switch_input', label: "Neutral Switch Input", unit: '', isDiscrete: true },
  { key: 'hi_beam_input', label: "Hi Beam Input", unit: '', isDiscrete: true },
  { key: 'horn_input', label: "Horn Input", unit: '', isDiscrete: true },
  { key: 'left_turn_switch_input', label: "Left Turn Switch Input", unit: '', isDiscrete: true },
  { key: 'hazard_switch_input', label: "Hazard Switch Input", unit: '', isDiscrete: true },
  { key: 'clutch_switch_input', label: "Clutch Switch Input", unit: '', isDiscrete: true },
  { key: 'trip_switch_status', label: "Trip Switch Status", unit: '', isDiscrete: true },
  { key: 'run_mode_flag', label: "Run Mode Flag", unit: '', isDiscrete: true },
  { key: 'start_input', label: "Start Input", unit: '', isDiscrete: true },
  { key: 'right_turn_switch_input', label: "Right Turn Switch Input", unit: '', isDiscrete: true },
  { key: 'front_brake_switch', label: "Front Brake Switch", unit: '', isDiscrete: true },
  { key: 'switched_power', label: "Switched Power", unit: '', isDiscrete: true },
  { key: 'accessory_power', label: "Accessory Power", unit: '', isDiscrete: true },
  { key: 'fuel_pump', label: "Fuel Pump", unit: '', isDiscrete: true },
  { key: 'low_beam', label: "Low Beam", unit: '', isDiscrete: true },
  { key: 'high_beam', label: "High Beam", unit: '', isDiscrete: true },
  { key: 'horn', label: "Horn", unit: '', isDiscrete: true },
  { key: 'rear_right_turn', label: "Rear Right Turn", unit: '', isDiscrete: true },
  { key: 'rear_left_turn', label: "Rear Left Turn", unit: '', isDiscrete: true },
  { key: 'brake_lamp', label: "Brake Lamp", unit: '', isDiscrete: true },
  { key: 'run_position_lights', label: "Run Position Lights", unit: '', isDiscrete: true },
  { key: 'front_right_turn', label: "Front Right Turn", unit: '', isDiscrete: true },
  { key: 'system_power', label: "System Power", unit: '', isDiscrete: true },
  { key: 'front_left_turn', label: "Front Left Turn", unit: '', isDiscrete: true },
  { key: 'tip_over_state', label: "Tip-over State", unit: '', isDiscrete: true },
  { key: 'sidecar_triglide_mode_flag', label: "Sidecar / TriGlide Mode Flag", unit: '', isDiscrete: true },
  { key: 'starter_relay_enable_output', label: "Starter Relay Enable Output", unit: '', isDiscrete: true },
  { key: 'accel_axis', label: "Accel Axis", unit: '', isDiscrete: true },
  { key: 'low_beam_switch', label: "Low Beam Switch", unit: '', isDiscrete: true },
  { key: 'aux_police_front_lts', label: "Aux/Police Front Lts", unit: '', isDiscrete: true },
  { key: 'off_switch_input', label: "Off Switch Input", unit: '', isDiscrete: true },
  { key: 'coolant_pump', label: "Coolant Pump", unit: '', isDiscrete: true }
];
const BCM_STATE_KEYS = ['oil_pressure_input_lamp', 'rear_brake_switch', 'neutral_switch_input', 'hi_beam_input', 'horn_input', 'left_turn_switch_input', 'hazard_switch_input', 'clutch_switch_input', 'trip_switch_status', 'run_mode_flag', 'start_input', 'right_turn_switch_input', 'front_brake_switch', 'switched_power', 'accessory_power', 'fuel_pump', 'low_beam', 'high_beam', 'horn', 'rear_right_turn', 'rear_left_turn', 'brake_lamp', 'run_position_lights', 'front_right_turn', 'system_power', 'front_left_turn', 'tip_over_state', 'sidecar_triglide_mode_flag', 'starter_relay_enable_output', 'accel_axis', 'low_beam_switch', 'aux_police_front_lts', 'off_switch_input', 'coolant_pump'];

// Parameters actually present in a frame (keeps the table order). Before the first frame: empty.
function getBcmParamsForData(dataObj) {
  if (!dataObj || typeof dataObj !== 'object') return [];
  return BCM_DID_0200_PARAMETERS.filter(param => dataObj[param.key] !== undefined && dataObj[param.key] !== null);
}

function isEcmActiveModule() {
  if (!currentActiveModule) return true;
  const moduleHex = String(currentActiveModule.idHex || '').toUpperCase();
  const moduleAcronym = String(currentActiveModule.acronym || '').toUpperCase();
  return moduleHex === '0X7E0' || moduleAcronym === 'ECM';
}

function isAbsActiveModule() {
  if (!currentActiveModule) return false;
  const moduleHex = String(currentActiveModule.idHex || '').toUpperCase();
  const moduleAcronym = String(currentActiveModule.acronym || '').toUpperCase();
  return moduleHex === '0X7E1' || moduleAcronym === 'ABS';
}

function isBcmActiveModule() {
  if (!currentActiveModule) return false;
  const moduleHex = String(currentActiveModule.idHex || '').toUpperCase();
  const moduleAcronym = String(currentActiveModule.acronym || '').toUpperCase();
  return moduleHex === '0X7E2' || moduleAcronym === 'BCM';
}

function isSpdoActiveModule() {
  if (!currentActiveModule) return false;
  const moduleHex = String(currentActiveModule.idHex || '').toUpperCase();
  const moduleAcronym = String(currentActiveModule.acronym || '').toUpperCase();
  return moduleHex === '0X7F2' || moduleAcronym === 'SPDO';
}

function isRadActiveModule() {
  if (!currentActiveModule) return false;
  const moduleHex = String(currentActiveModule.idHex || '').toUpperCase();
  const moduleAcronym = String(currentActiveModule.acronym || '').toUpperCase();
  return moduleHex === '0X7F1' || moduleAcronym === 'RAD';
}

function isLhcActiveModule() {
  if (!currentActiveModule) return false;
  const moduleHex = String(currentActiveModule.idHex || '').toUpperCase();
  const moduleAcronym = String(currentActiveModule.acronym || '').toUpperCase();
  return moduleHex === '0X7E3' || moduleAcronym === 'LHC';
}

const GEN_PARAM_META = {"battery_voltage":{"label":"Battery Voltage","unit":"Volts","t":"v","dec":2},"security_state":{"label":"Security State","unit":"","t":"s","on":"Disarmed","off":"Armed"},"siren":{"label":"Siren","unit":"","t":"s","on":"on","off":"off"},"horn_switch":{"label":"Horn Switch","unit":"","t":"s","on":"on","off":"off"},"high_beam_switch":{"label":"High Beam Switch","unit":"","t":"s","on":"on","off":"off"},"clutch_switch":{"label":"Clutch Switch","unit":"","t":"s","on":"Pulled In","off":"Released"},"hazard_switch":{"label":"Hazard Switch","unit":"","t":"s","on":"on","off":"off"},"start_switch":{"label":"Start Switch","unit":"","t":"s","on":"on","off":"off"},"right_turn_switch":{"label":"Right Turn Switch","unit":"","t":"s","on":"on","off":"off"},"front_brake_switch":{"label":"Front Brake Switch","unit":"","t":"s","on":"on","off":"off"},"engine_off_switch":{"label":"Engine OFF Switch","unit":"","t":"s","on":"on","off":"off"},"engine_run_switch":{"label":"Engine RUN Switch","unit":"","t":"s","on":"on","off":"off"},"front_wheel_speed":{"label":"Front Wheel Speed","unit":"Km/h","t":"v","dec":0},"rear_wheel_speed":{"label":"Rear Wheel Speed","unit":"Km/h","t":"v","dec":0},"rear_wheel_speed_sensor_fault":{"label":"Rear Wheel Speed Sensor Fault","unit":"","t":"s","on":"Yes","off":"No"},"front_wheel_speed_sensor_fault":{"label":"Front Wheel Speed Sensor Fault","unit":"","t":"s","on":"Yes","off":"No"},"rear_brake_switch":{"label":"Rear Brake Switch","unit":"","t":"s","on":"on","off":"off"},"pump_motor_status":{"label":"Pump Motor Status","unit":"","t":"s","on":"on","off":"off"},"front_inlet_status":{"label":"Front Inlet Status","unit":"","t":"s","on":"on","off":"off"},"front_outlet_status":{"label":"Front Outlet Status","unit":"","t":"s","on":"on","off":"off"},"rear_inlet_status":{"label":"Rear Inlet Status","unit":"","t":"s","on":"on","off":"off"},"rear_outlet_status":{"label":"Rear Outlet Status","unit":"","t":"s","on":"on","off":"off"},"abs_active":{"label":"ABS Active","unit":"","t":"s","on":"Yes","off":"No"},"front_caliper_circuit_pressure":{"label":"Front Caliper Circuit Pressure","unit":"kPa","t":"v","dec":1},"front_master_cylinder_pressure":{"label":"Front Master Cylinder Pressure","unit":"kPa","t":"v","dec":1},"rear_master_cylinder_pressure":{"label":"Rear Master Cylinder Pressure","unit":"kPa","t":"v","dec":1},"rear_caliper_circuit_pressure":{"label":"Rear Caliper Circuit Pressure","unit":"kPa","t":"v","dec":1},"battery_voltage_speedometer":{"label":"Battery Voltage (Speedometer)","unit":"Volts","t":"v","dec":3},"odometer_km":{"label":"Odometer","unit":"km","t":"v","dec":3},"fuel_sender_volts":{"label":"Fuel Sender Volts","unit":"Volts","t":"v","dec":3},"ambient_light_sensor":{"label":"Ambient Light Sensor","unit":"Volts","t":"v","dec":2},"fuel_level_percent":{"label":"Fuel Level Percent","unit":"%","t":"v","dec":1},"trip_a_displayed":{"label":"Trip A Displayed","unit":"KM","t":"v","dec":3},"trip_b_displayed":{"label":"Trip B Displayed","unit":"KM","t":"v","dec":3},"check_engine_lamp":{"label":"Check Engine Lamp","unit":"","t":"s","on":"on","off":"off"},"battery_charge_telltale":{"label":"Battery Charge Telltale","unit":"","t":"s","on":"on","off":"off"},"6th_gear_lamp":{"label":"6th Gear Lamp","unit":"","t":"s","on":"on","off":"off"},"low_fuel_telltale":{"label":"Low Fuel Telltale","unit":"","t":"s","on":"on","off":"off"},"high_beam_indicator":{"label":"High Beam Indicator","unit":"","t":"s","on":"on","off":"off"},"oil_telltale":{"label":"Oil Telltale","unit":"","t":"s","on":"on","off":"off"},"neutral_indicator_lamp":{"label":"Neutral Indicator Lamp","unit":"","t":"s","on":"on","off":"off"},"right_turn_indicator":{"label":"Right Turn Indicator","unit":"","t":"s","on":"on","off":"off"},"left_turn_indicator":{"label":"Left Turn Indicator","unit":"","t":"s","on":"on","off":"off"},"trip_keyon_displayed":{"label":"Trip KeyOn Displayed","unit":"KM","t":"v","dec":3},"left_turn_switch_input":{"label":"Left Turn Switch Input","unit":"","t":"s","on":"on","off":"off"},"traction_control_telltale":{"label":"Traction Control Telltale","unit":"","t":"s","on":"on","off":"off"},"powertrain_warning":{"label":"Powertrain Warning","unit":"","t":"s","on":"on","off":"off"},"powertrain_fault":{"label":"Powertrain Fault","unit":"","t":"s","on":"on","off":"off"},"tpms_telltale":{"label":"TPMS Telltale","unit":"","t":"s","on":"on","off":"off"},"12v_battery_telltale":{"label":"12V Battery Telltale","unit":"","t":"s","on":"on","off":"off"},"service_telltale":{"label":"Service Telltale","unit":"","t":"s","on":"on","off":"off"},"check_engine_regulatory_mil_telltale":{"label":"Check Engine / Regulatory MIL Telltale","unit":"","t":"s","on":"on","off":"off"},"fil_telltale":{"label":"FIL Telltale","unit":"","t":"s","on":"on","off":"off"},"coolant_temp_telltale":{"label":"Coolant Temp Telltale","unit":"","t":"s","on":"on","off":"off"},"abs_telltale":{"label":"ABS Telltale","unit":"","t":"s","on":"on","off":"off"},"traction_control_fault_telltale":{"label":"Traction Control Fault Telltale","unit":"","t":"s","on":"on","off":"off"},"left_turn_telltale":{"label":"Left Turn Telltale","unit":"","t":"s","on":"on","off":"off"},"right_turn_telltale":{"label":"Right Turn Telltale","unit":"","t":"s","on":"on","off":"off"},"low_tire_pressure_telltale":{"label":"Low Tire Pressure Telltale","unit":"","t":"s","on":"on","off":"off"},"lcd_intensity_level":{"label":"LCD Intensity Level","unit":"%","t":"v","dec":1},"remaining_miles_to_marry":{"label":"Remaining Miles to Marry","unit":"","t":"v","dec":0},"telltale_intensity_level":{"label":"Telltale Intensity Level","unit":"%","t":"v","dec":1},"low_fuel_trip_meter":{"label":"Low Fuel Trip Meter","unit":"KM","t":"v","dec":3},"bluetooth_status_telltale":{"label":"Bluetooth Status Telltale","unit":"","t":"s","on":"on","off":"off"},"coolant_telltale":{"label":"Coolant Telltale","unit":"","t":"s","on":"on","off":"off"},"high_beam_telltale":{"label":"High Beam Telltale","unit":"","t":"s","on":"on","off":"off"},"neutral_telltale":{"label":"Neutral Telltale","unit":"","t":"s","on":"on","off":"off"},"oil_pressure_telltale":{"label":"Oil Pressure Telltale","unit":"","t":"s","on":"on","off":"off"},"cruise_enabled_telltale_amber":{"label":"Cruise Enabled Telltale (Amber)","unit":"","t":"s","on":"on","off":"off"},"cruise_enabled_telltale_green":{"label":"Cruise Enabled Telltale (Green)","unit":"","t":"s","on":"on","off":"off"},"rear_abs_disabled_telltale":{"label":"Rear ABS Disabled Telltale","unit":"","t":"s","on":"on","off":"off"},"park_brake_telltale":{"label":"Park Brake Telltale","unit":"","t":"s","on":"on","off":"off"},"heated_grip_telltale":{"label":"Heated Grip Telltale","unit":"","t":"s","on":"on","off":"off"},"shift_detection_telltale":{"label":"Shift Detection Telltale","unit":"","t":"s","on":"on","off":"off"},"vehicle_hold_control_telltale":{"label":"Vehicle Hold Control Telltale","unit":"","t":"s","on":"on","off":"off"},"variable_ride_height_telltale":{"label":"Variable Ride Height Telltale","unit":"","t":"s","on":"on","off":"off"},"fog_lamps_aux_light":{"label":"Fog Lamps/Aux Light","unit":"","t":"s","on":"on","off":"off"},"ride_mode_telltale":{"label":"Ride Mode Telltale","unit":"","t":"s","on":"on","off":"off"},"road_ride_mode_telltale":{"label":"Road Ride Mode Telltale","unit":"","t":"s","on":"on","off":"off"},"rain_ride_mode_telltale":{"label":"Rain Ride Mode Telltale","unit":"","t":"s","on":"on","off":"off"},"sport_ride_mode_telltale":{"label":"Sport Ride Mode Telltale","unit":"","t":"s","on":"on","off":"off"}};

// ----------------------------------------------------------------------------
// Generic DID 0x0200 modules: SCM, LHC, RHC, EHCU, SPEEDO (layouts chosen by the firmware from the
// module calibration ID, see config.h 5D). Firmware sends numbers (flags as 0/1); text comes from GEN_PARAM_META.
// ----------------------------------------------------------------------------
const GEN_MODULE_IDS = ['0X7D0', '0X7E3', '0X7E5', '0X7E7', '0X7F2'];
let genStreamFrameCount = 0;
let latestGen0200Data = null;
let genPillCtx = false;

function isGenActiveModule() {
  return !!currentActiveModule && GEN_MODULE_IDS.indexOf(String(currentActiveModule.idHex || '').toUpperCase()) !== -1;
}

function activeModuleHex() {
  return currentActiveModule ? String(currentActiveModule.idHex || '') : '';
}

function isInputsKey(inputsKey) {
  return inputsKey === 'ecm' || inputsKey === 'abs' || inputsKey === 'bcm' || inputsKey === 'gen';
}

function pickByModule(modKey, absId, bcmId, ecmId) {
  if (modKey === 'abs') return absId;
  if (modKey === 'bcm') return bcmId;
  if (modKey === 'gen') return bcmId.replace('bcm', 'gen');
  return ecmId;
}

function getGenParamsForData(dataObj) {
  const paramList = [];
  if (!dataObj) return paramList;
  Object.keys(dataObj).forEach(paramKey => {
    const metaEntry = GEN_PARAM_META[paramKey];
    paramList.push(metaEntry
      ? { key: paramKey, label: metaEntry.label, unit: metaEntry.unit || '', decimals: metaEntry.dec, isDiscrete: metaEntry.t === 's' }
      : { key: paramKey, label: paramKey, unit: '' });
  });
  return paramList;
}

function genValueHtml(param, rawValue) {
  const metaEntry = GEN_PARAM_META[param.key];
  const shown = (rawValue === undefined || rawValue === null) ? undefined : ((metaEntry && metaEntry.t === 's') ? (rawValue ? metaEntry.on : metaEntry.off) : rawValue);
  genPillCtx = true;
  try { return buildEcmParameterValueHtml(param, shown); } finally { genPillCtx = false; }
}

function genPillClass(key, stateText) {
  const active = (stateText === 'ON' || stateText === 'YES' || stateText === 'PULLED IN' || stateText === 'ARMED');
  if (/fault|warning/.test(key)) return active ? 'state-red' : 'state-green';
  return active ? 'state-orange' : 'state-green';
}

function buildGenRowsHtml(params, dataObj) {
  let html = '';
  params.forEach(param => {
    html += `<div class="ecm-input-row" id="gen-row-${param.key}"><span class="ecm-input-label">${param.label}</span>` +
      `<div class="ecm-input-val-wrap" id="gen-val-${param.key}">${genValueHtml(param, dataObj ? dataObj[param.key] : undefined)}</div></div>`;
  });
  return html;
}

function updateGenInputs0200Dom(dataObj, layout) {
  inputsFrameArrived();
  if (!dataObj || typeof dataObj !== 'object') return;
  latestGen0200Data = dataObj;
  genStreamFrameCount++;

  let gridEl = document.getElementById('gen-inputs-grid');
  if (!gridEl && currentActiveOperation === 'inputs' && isGenActiveModule()) {
    renderModuleInputsView();
    gridEl = document.getElementById('gen-inputs-grid');
  }
  if (!gridEl) return;

  const params = getGenParamsForData(dataObj);
  const paramKeysSignature = params.map(param => param.key).join(',');
  if (gridEl.getAttribute('data-keys') !== paramKeysSignature) {
    gridEl.setAttribute('data-keys', paramKeysSignature);
    gridEl.innerHTML = buildGenRowsHtml(params, dataObj);
  } else {
    params.forEach(param => {
      const valueElement = document.getElementById(`gen-val-${param.key}`);
      if (valueElement) valueElement.innerHTML = genValueHtml(param, dataObj[param.key]);
    });
  }
  const famEl = document.getElementById('gen-family-label');
  if (famEl && layout) famEl.textContent = `Layout ${layout}`;
  const badgeEl = document.getElementById('gen-stream-status-badge');
  if (badgeEl) {
    badgeEl.classList.toggle('paused', !ecmStreamActive);
    const txtEl = document.getElementById('gen-stream-status-text');
    if (txtEl) txtEl.textContent = ecmStreamActive ? `LIVE (#${genStreamFrameCount})` : 'PAUSED';
  }
}


function getActiveInputsModuleKey() {
  if (isAbsActiveModule()) return 'abs';
  if (isBcmActiveModule()) return 'bcm';
  if (isEcmActiveModule()) return 'ecm';
  if (isGenActiveModule()) return 'gen';
  return String((currentActiveModule && currentActiveModule.acronym) || 'other').toLowerCase();
}

const ABS_FAULT_KEYS = ['abs_failed', 'front_wheel_sensor_fault', 'rear_wheel_sensor_fault', 'rear_right_wheel_sensor_fault'];
const ABS_ONOFF_KEYS = ['front_brake_switch', 'rear_brake_switch', 'pump_motor_status', 'front_inlet_status', 'front_outlet_status',
  'rear_inlet_status', 'rear_outlet_status', 'rear_right_inlet_status', 'rear_right_outlet_status', 'front_actuator', 'rear_actuator',
  'front_release_solenoid', 'front_apply_solenoid', 'rear_release_solenoid', 'rear_apply_solenoid'];

function formatDiscretePillClass(key, valStr) {
  const stateString = String(valStr || '').toUpperCase();
  if (stateString === 'N/A') return 'state-orange';
  if (genPillCtx) return genPillClass(key, stateString);
  // ABS (0x7E1) Yes/No flags and On/Off switches, solenoids & pump
  if (ABS_FAULT_KEYS.indexOf(key) !== -1) return stateString === 'YES' ? 'state-red' : 'state-green';
  if (key === 'abs_active') return stateString === 'YES' ? 'state-orange' : 'state-green';
  if (key === 'abs_enabled') return stateString === 'YES' ? 'state-green' : 'state-orange';
  if (ABS_ONOFF_KEYS.indexOf(key) !== -1) return stateString === 'ON' ? 'state-orange' : 'state-green';
  // BCM (0x7E2) switches, lamps & outputs (neutral / run-mode keep their shared rules below)
  if (key === 'tip_over_state') return stateString === 'TIPPED' ? 'state-red' : 'state-green';
  if (key === 'oil_pressure_input_lamp') return stateString === 'ON' ? 'state-red' : 'state-green';
  if (BCM_STATE_KEYS.indexOf(key) !== -1 && key !== 'neutral_switch_input' && key !== 'run_mode_flag') {
    return (stateString === 'ON' || stateString === 'PRESSED' || stateString === 'PULLED IN' || stateString === 'ACTIVE' || stateString === 'YES' || stateString === 'Z AXIS') ? 'state-orange' : 'state-green';
  }
  if (key === 'fuel_mixture_state') {
    return stateString.indexOf('RICH') !== -1 ? 'state-orange' : 'state-green';
  }
  if (key === 'engine_run_stop_switch' || key === 'run_mode_flag' || key === 'kill_switch_state') {
    return (stateString === 'RUN' || stateString === 'ON') ? 'state-green' : 'state-red';
  }
  if (key === 'vehicle_theft_deterrent' || key === 'tssm_security_state' || key === 'security_fob_status') {
    return stateString === 'ARMED' ? 'state-orange' : 'state-green';
  }
  if (key === 'vehicle_tipped' || key === 'bank_angle_sensor_mode') {
    return stateString === 'TIPPED' ? 'state-red' : 'state-green';
  }
  if (key === 'neutral_switch' || key === 'neutral_switch_input' || key === 'gear_position') {
    return (stateString === 'IN NEUTRAL' || stateString === 'NEUTRAL') ? 'state-green' : 'state-orange';
  }
  if (key === 'clutch_switch' || key === 'clutch_lever_switch_state' || key === 'start_button_state' || key === 'horn_switch_state') {
    return stateString === 'PRESSED' ? 'state-orange' : 'state-green';
  }
  if (key === 'front_brake_switch' || key === 'rear_brake_switch' || key === 'left_turn_switch' || key === 'right_turn_switch') {
    return (stateString === 'APPLIED' || stateString === 'ACTIVE') ? 'state-orange' : 'state-green';
  }
  if (key === 'high_beam_state') {
    return stateString.indexOf('HIGH') !== -1 ? 'state-orange' : 'state-green';
  }
  if (key.indexOf('cruise_') === 0) {
    return stateString === 'ON' ? 'state-orange' : 'state-green';
  }
  // ABS (0x7E1) Discrete Switches, Lamp, Pump Relay & Hydraulic Solenoid Valves
  if (key === 'front_brake_light_switch' || key === 'rear_brake_light_switch') {
    return stateString === 'ACTIVE' ? 'state-orange' : 'state-green';
  }
  if (key === 'abs_warning_lamp_state') {
    return stateString === 'LAMP ON' ? 'state-red' : 'state-green';
  }
  if (key === 'abs_motor_pump_relay_status') {
    return stateString === 'PUMP RUNNING' ? 'state-orange' : 'state-green';
  }
  if (
    key === 'front_inlet_valve_state' ||
    key === 'front_outlet_valve_state' ||
    key === 'rear_inlet_valve_state' ||
    key === 'rear_outlet_valve_state'
  ) {
    return stateString === 'VALVE OPEN' ? 'state-orange' : 'state-green';
  }
  return 'state-green';
}

// ---- Display units (Settings > Units; persisted on the device, default metric) ----
// The modules always report km/h and km; these helpers convert for display only.
let hdUnitsMph = false;
const HD_KM_TO_MI = 0.621371;
function hdSpeedUnit() { return hdUnitsMph ? 'mph' : 'km/h'; }
function hdSpeed(kmh) { return Number(kmh || 0) * (hdUnitsMph ? HD_KM_TO_MI : 1); }
function hdFmtSpeed(kmh, decimals = 1) { return hdSpeed(kmh).toFixed(decimals) + ' ' + hdSpeedUnit(); }
// Converts a live-data value + unit label (km/h, Km/h, km, KM) to the chosen system; other units pass through.
function hdConvertUnit(unit, value) {
  const u = String(unit || '').toLowerCase();
  if (!hdUnitsMph) return { unit, value };
  if (u === 'km/h') return { unit: 'mph', value: value === null ? null : value * HD_KM_TO_MI };
  if (u === 'km')   return { unit: 'mi',  value: value === null ? null : value * HD_KM_TO_MI };
  return { unit, value };
}
function applyUnitsFlag(mph) {
  hdUnitsMph = !!mph;
  const sel = document.getElementById('cfg-units');
  if (sel) sel.value = hdUnitsMph ? 'imperial' : 'metric';
}
function handleUnitsChange() {
  const sel = document.getElementById('cfg-units');
  const mph = sel && sel.value === 'imperial' ? '1' : '0';
  fetch('/api/settings/units?mph=' + mph, { method: 'POST', cache: 'no-store' })
    .then(r => r.json()).then(f => applyUnitsFlag(!!f.units_mph)).catch(() => {});
}

function buildEcmParameterValueHtml(param, rawVal) {
  const shownUnit = hdConvertUnit(param.unit, null).unit;
  if (rawVal === undefined || rawVal === null || rawVal === '--') {
    return `<span class="ecm-input-value val-orange">--</span>${shownUnit ? `<span class="ecm-input-unit">${shownUnit}</span>` : ''}`;
  }
  if (rawVal === 'N/A') {
    return `<span class="ecm-state-pill state-orange">N/A</span>`;
  }
  if (param.isDiscrete || typeof rawVal === 'string') {
    const strVal = String(rawVal);
    const pillClass = formatDiscretePillClass(param.key, strVal);
    return `<span class="ecm-state-pill ${pillClass}">${strVal}</span>`;
  }
  const numericValue = Number(rawVal);
  const shown = hdConvertUnit(param.unit, isNaN(numericValue) ? null : numericValue);
  const formatted = isNaN(numericValue) ? String(rawVal) : shown.value.toFixed(param.decimals !== undefined ? param.decimals : 1);
  return `<span class="ecm-input-value">${formatted}</span>${shown.unit ? `<span class="ecm-input-unit">${shown.unit}</span>` : ''}`;
}

function updateAbsInputs0200Dom(dataObj) {
  inputsFrameArrived();
  if (!dataObj || typeof dataObj !== 'object') return;
  latestAbs0200Data = dataObj;
  absStreamFrameCount++;

  let gridEl = document.getElementById('abs-inputs-grid');
  if (!gridEl && currentActiveOperation === 'inputs' && isAbsActiveModule()) {
    renderModuleInputsView();
    gridEl = document.getElementById('abs-inputs-grid');
  }
  if (!gridEl) return;

  const absParams = getAbsParamsForData(dataObj);
  const paramKeysSignature = absParams.map(p => p.key).join(',');
  if (gridEl.getAttribute('data-keys') !== paramKeysSignature) {
    gridEl.innerHTML = '';
    gridEl.setAttribute('data-keys', paramKeysSignature);
    absParams.forEach(param => {
      const rowElement = document.createElement('div');
      rowElement.className = 'ecm-input-row';
      rowElement.id = `abs-row-${param.key}`;
      rowElement.innerHTML = `
        <span class="ecm-input-label">${param.label}</span>
        <div class="ecm-input-val-wrap" id="abs-val-${param.key}">
          ${buildEcmParameterValueHtml(param, dataObj[param.key])}
        </div>
      `;
      gridEl.appendChild(rowElement);
    });
  } else {
    absParams.forEach(param => {
      const valWrap = document.getElementById(`abs-val-${param.key}`);
      if (valWrap) {
        valWrap.innerHTML = buildEcmParameterValueHtml(param, dataObj[param.key]);
      }
    });
  }

  const famEl = document.getElementById('abs-family-label');
  if (famEl && dataObj.abs_family) famEl.textContent = `Layout ${dataObj.abs_family}`;

  const badgeEl = document.getElementById('abs-stream-status-badge');
  if (badgeEl) {
    badgeEl.classList.toggle('paused', !ecmStreamActive);
    const txtEl = document.getElementById('abs-stream-status-text');
    if (txtEl) {
      txtEl.textContent = ecmStreamActive ? `LIVE (#${absStreamFrameCount})` : 'PAUSED';
    }
  }

  // Keep ABS Actuator Wheel Speed Safety Lock synchronized whenever ABS DID 0x0200 updates
  if (typeof updateAbsOutputsHeaderTelemetry === 'function') {
    updateAbsOutputsHeaderTelemetry(
      dataObj.abs_ecu_module_voltage,
      dataObj.front_wheel_speed !== undefined ? dataObj.front_wheel_speed : dataObj.vehicle_speed,
      Math.max(Number(dataObj.rear_wheel_speed || 0), Number(dataObj.rear_right_wheel_speed || 0), Number(dataObj.vehicle_speed || 0))
    );
  }
}

function updateBcmInputs0200Dom(dataObj) {
  inputsFrameArrived();
  if (!dataObj || typeof dataObj !== 'object') return;
  latestBcm0200Data = dataObj;
  bcmStreamFrameCount++;

  let gridEl = document.getElementById('bcm-inputs-grid');
  if (!gridEl && currentActiveOperation === 'inputs' && isBcmActiveModule()) {
    renderModuleInputsView();
    gridEl = document.getElementById('bcm-inputs-grid');
  }
  if (!gridEl) return;

  const bcmParams = getBcmParamsForData(dataObj);
  const paramKeysSignature = bcmParams.map(p => p.key).join(',');
  if (gridEl.getAttribute('data-keys') !== paramKeysSignature) {
    gridEl.innerHTML = '';
    gridEl.setAttribute('data-keys', paramKeysSignature);
    bcmParams.forEach(param => {
      const rowElement = document.createElement('div');
      rowElement.className = 'ecm-input-row';
      rowElement.id = `bcm-row-${param.key}`;
      rowElement.innerHTML = `
        <span class="ecm-input-label">${param.label}</span>
        <div class="ecm-input-val-wrap" id="bcm-val-${param.key}">
          ${buildEcmParameterValueHtml(param, dataObj[param.key])}
        </div>
      `;
      gridEl.appendChild(rowElement);
    });
  } else {
    bcmParams.forEach(param => {
      const valWrap = document.getElementById(`bcm-val-${param.key}`);
      if (valWrap) {
        valWrap.innerHTML = buildEcmParameterValueHtml(param, dataObj[param.key]);
      }
    });
  }

  const bcmFamEl = document.getElementById('bcm-family-label');
  if (bcmFamEl && dataObj.bcm_family) bcmFamEl.textContent = `Layout ${dataObj.bcm_family}`;

  const badgeEl = document.getElementById('bcm-stream-status-badge');
  if (badgeEl) {
    badgeEl.classList.toggle('paused', !ecmStreamActive);
    const txtEl = document.getElementById('bcm-stream-status-text');
    if (txtEl) {
      txtEl.textContent = ecmStreamActive ? `LIVE (#${bcmStreamFrameCount})` : 'PAUSED';
    }
  }
}

function updateEcmInputs0200Dom(dataObj) {
  inputsFrameArrived();
  if (!dataObj || typeof dataObj !== 'object') return;
  latestEcm0200Data = dataObj;
  ecmStreamFrameCount++;

  let gridEl = document.getElementById('ecm-inputs-grid');
  if (!gridEl && currentActiveOperation === 'inputs' && isEcmActiveModule()) {
    renderModuleInputsView();
    gridEl = document.getElementById('ecm-inputs-grid');
  }
  if (!gridEl) return;

  // Ensure all 41 parameter rows exist in the grid; create dynamically if empty
  if (gridEl.children.length !== ECM_DID_0200_PARAMETERS.length) {
    gridEl.innerHTML = '';
    ECM_DID_0200_PARAMETERS.forEach(param => {
      const rowElement = document.createElement('div');
      rowElement.className = 'ecm-input-row';
      rowElement.id = `ecm-row-${param.key}`;
      rowElement.innerHTML = `
        <span class="ecm-input-label">${param.label}</span>
        <div class="ecm-input-val-wrap" id="ecm-val-${param.key}">
          ${buildEcmParameterValueHtml(param, dataObj[param.key])}
        </div>
      `;
      gridEl.appendChild(rowElement);
    });
  } else {
    // Fast in-place update of all 41 parameter values
    ECM_DID_0200_PARAMETERS.forEach(param => {
      const valWrap = document.getElementById(`ecm-val-${param.key}`);
      if (valWrap && dataObj[param.key] !== undefined) {
        valWrap.innerHTML = buildEcmParameterValueHtml(param, dataObj[param.key]);
      }
    });
  }

  const badgeEl = document.getElementById('ecm-stream-status-badge');
  if (badgeEl) {
    badgeEl.classList.toggle('paused', !ecmStreamActive);
    const txtEl = document.getElementById('ecm-stream-status-text');
    if (txtEl) {
      txtEl.textContent = ecmStreamActive ? `LIVE (#${ecmStreamFrameCount})` : 'PAUSED';
    }
  }
}

function renderModuleInputsView() {
  const container = document.getElementById('op-content-container');
  if (!container) return;

  const modHex = currentActiveModule ? currentActiveModule.idHex : '0x7E0';
  const modAbbr = currentActiveModule ? currentActiveModule.acronym : 'ECM';
  const isAbs = isAbsActiveModule();
  const isBcm = isBcmActiveModule();
  const isEcm = isEcmActiveModule();

  if (isAbs) {
    let absRowsHtml = '';
    const absInitParams = getAbsParamsForData(latestAbs0200Data);
    absInitParams.forEach(param => {
      absRowsHtml += `
        <div class="ecm-input-row" id="abs-row-${param.key}">
          <span class="ecm-input-label">${param.label}</span>
          <div class="ecm-input-val-wrap" id="abs-val-${param.key}">
            ${buildEcmParameterValueHtml(param, latestAbs0200Data[param.key])}
          </div>
        </div>
      `;
    });
    if (!absRowsHtml) {
      absRowsHtml = '<div class="ecm-input-row"><span class="ecm-input-label">Waiting for ABS DID 0x0200 data...</span></div>';
    }
    const absInitSig = absInitParams.map(p => p.key).join(',');

    container.innerHTML = `
      <div class="results-card" id="abs-live-sensor-card" data-module="0x7E1" data-did="0200">
        <div class="results-header-row ecm-telemetry-toolbar">
          <div>
            <span class="results-title">ABS LIVE SENSOR INPUTS</span>
            <span class="ecm-input-unit" id="abs-family-label" style="margin-left:8px;"></span>
          </div>
          <div class="inputs-toolbar-controls">
            <div class="inputs-toolbar-buttons">
              <button type="button" class="btn btn-primary btn-xs btn-read-now" onclick="requestEcmInputs0200Once()">
                <span>Read Now</span>
              </button>
              <button type="button" class="btn btn-secondary btn-xs" id="btn-toggle-abs-stream" onclick="toggleEcmLiveStream0200()">
                <span id="btn-toggle-abs-stream-lbl">Pause</span>
              </button>
            </div>
            <span class="ecm-stream-badge" id="abs-stream-status-badge">
              <span class="ecm-stream-dot"></span>
              <span id="abs-stream-status-text">LIVE</span>
            </span>
          </div>
        </div>
        <div id="abs-inputs-error-banner" class="hidden" style="padding:10px 12px;background:rgba(244,63,94,0.1);border:1px solid rgba(244,63,94,0.3);border-radius:var(--radius-md);color:#fb7185;font-size:12px;font-weight:700;"></div>
        <div class="ecm-inputs-grid" id="abs-inputs-grid" data-did="0200" data-module="0x7E1" data-keys="${absInitSig}">
          ${absRowsHtml}
        </div>
      </div>
    `;

    startEcmLiveStream0200();
    return;
  }

  if (isBcm) {
    let bcmRowsHtml = '';
    const bcmInitParams = getBcmParamsForData(latestBcm0200Data);
    bcmInitParams.forEach(param => {
      bcmRowsHtml += `
        <div class="ecm-input-row" id="bcm-row-${param.key}">
          <span class="ecm-input-label">${param.label}</span>
          <div class="ecm-input-val-wrap" id="bcm-val-${param.key}">
            ${buildEcmParameterValueHtml(param, latestBcm0200Data[param.key])}
          </div>
        </div>
      `;
    });
    if (!bcmRowsHtml) {
      bcmRowsHtml = '<div class="ecm-input-row"><span class="ecm-input-label">Waiting for BCM DID 0x0200 data...</span></div>';
    }
    const bcmInitSig = bcmInitParams.map(p => p.key).join(',');

    container.innerHTML = `
      <div class="results-card" id="bcm-live-sensor-card" data-module="0x7E2" data-did="0200">
        <div class="results-header-row ecm-telemetry-toolbar">
          <div>
            <span class="results-title">BCM LIVE BODY &amp; SECURITY INPUTS</span>
            <span class="ecm-input-unit" id="bcm-family-label" style="margin-left:8px;"></span>
          </div>
          <div class="inputs-toolbar-controls">
            <div class="inputs-toolbar-buttons">
              <button type="button" class="btn btn-primary btn-xs btn-read-now" onclick="requestEcmInputs0200Once()">
                <span>Read Now</span>
              </button>
              <button type="button" class="btn btn-secondary btn-xs" id="btn-toggle-bcm-stream" onclick="toggleEcmLiveStream0200()">
                <span id="btn-toggle-bcm-stream-lbl">Pause</span>
              </button>
            </div>
            <span class="ecm-stream-badge" id="bcm-stream-status-badge">
              <span class="ecm-stream-dot"></span>
              <span id="bcm-stream-status-text">LIVE</span>
            </span>
          </div>
        </div>
        <div id="bcm-inputs-error-banner" class="hidden" style="padding:10px 12px;background:rgba(244,63,94,0.1);border:1px solid rgba(244,63,94,0.3);border-radius:var(--radius-md);color:#fb7185;font-size:12px;font-weight:700;"></div>
        <div class="ecm-inputs-grid" id="bcm-inputs-grid" data-did="0200" data-module="0x7E2" data-keys="${bcmInitSig}">
          ${bcmRowsHtml}
        </div>
      </div>
    `;

    startEcmLiveStream0200();
    return;
  }

  if (isGenActiveModule()) {
    const genParams = getGenParamsForData(latestGen0200Data);
    const genRows = genParams.length ? buildGenRowsHtml(genParams, latestGen0200Data)
      : `<div class="ecm-input-row"><span class="ecm-input-label">Waiting for ${modAbbr || modHex} DID 0x0200 data...</span></div>`;
    container.innerHTML = `
      <div class="results-card" id="gen-live-sensor-card" data-module="${modHex}" data-did="0200">
        <div class="results-header-row ecm-telemetry-toolbar">
          <div>
            <span class="results-title">${modAbbr} LIVE INPUTS</span>
            <span class="ecm-input-unit" id="gen-family-label" style="margin-left:8px;"></span>
          </div>
          <div class="inputs-toolbar-controls">
            <div class="inputs-toolbar-buttons">
              <button type="button" class="btn btn-primary btn-xs btn-read-now" onclick="requestEcmInputs0200Once()">
                <span>Read Now</span>
              </button>
              <button type="button" class="btn btn-secondary btn-xs" id="btn-toggle-gen-stream" onclick="toggleEcmLiveStream0200()">
                <span id="btn-toggle-gen-stream-lbl">Pause</span>
              </button>
            </div>
            <span class="ecm-stream-badge" id="gen-stream-status-badge">
              <span class="ecm-stream-dot"></span>
              <span id="gen-stream-status-text">LIVE</span>
            </span>
          </div>
        </div>
        <div id="gen-inputs-error-banner" class="hidden" style="padding:10px 12px;background:rgba(244,63,94,0.1);border:1px solid rgba(244,63,94,0.3);border-radius:var(--radius-md);color:#fb7185;font-size:12px;font-weight:700;"></div>
        <div class="ecm-inputs-grid" id="gen-inputs-grid" data-did="0200" data-module="${modHex}" data-keys="${genParams.map(p => p.key).join(',')}">
          ${genRows}
        </div>
      </div>
    `;
    startEcmLiveStream0200();
    return;
  }

  if (!isEcm) {
    stopEcmLiveStream0200();
    container.innerHTML = `
      <div class="results-card" data-module="${modHex}">
        <div class="results-header-row">
          <span class="results-title">${modAbbr || modHex} Module Inputs</span>
        </div>
        <div style="padding:16px;background:rgba(245,158,11,0.08);border:1px solid rgba(245,158,11,0.28);border-radius:var(--radius-md);color:#fcd34d;font-size:12.5px;">
          Live DID 0x0200 Input Streaming is not available for <strong>${modAbbr || modHex} (${modHex})</strong>: this module has no data-stream definition.
        </div>
      </div>
    `;
    return;
  }

  let rowsHtml = '';
  ECM_DID_0200_PARAMETERS.forEach(param => {
    const initialVal = latestEcm0200Data ? latestEcm0200Data[param.key] : '--';
    rowsHtml += `
      <div class="ecm-input-row" id="ecm-row-${param.key}">
        <span class="ecm-input-label">${param.label}</span>
        <div class="ecm-input-val-wrap" id="ecm-val-${param.key}">
          ${buildEcmParameterValueHtml(param, initialVal)}
        </div>
      </div>
    `;
  });

  container.innerHTML = `
    <div class="results-card" data-module="0x7E0" data-did="0200">
      <div class="results-header-row ecm-telemetry-toolbar">
        <div>
          <span class="results-title">ECM Live Module Inputs (41 Parameters)</span>
        </div>
        <div class="inputs-toolbar-controls">
          <div class="inputs-toolbar-buttons">
            <button type="button" class="btn btn-primary btn-xs btn-read-now" onclick="requestEcmInputs0200Once()">
              <span>Read Now</span>
            </button>
            <button type="button" class="btn btn-secondary btn-xs" id="btn-toggle-ecm-stream" onclick="toggleEcmLiveStream0200()">
              <span id="btn-toggle-ecm-stream-lbl">Pause</span>
            </button>
          </div>
          <span class="ecm-stream-badge" id="ecm-stream-status-badge">
            <span class="ecm-stream-dot"></span>
            <span id="ecm-stream-status-text">LIVE</span>
          </span>
        </div>
      </div>
      <div id="ecm-inputs-error-banner" class="hidden" style="padding:10px 12px;background:rgba(244,63,94,0.1);border:1px solid rgba(244,63,94,0.3);border-radius:var(--radius-md);color:#fb7185;font-size:12px;font-weight:700;"></div>
      <div class="ecm-inputs-grid" id="ecm-inputs-grid" data-did="0200" data-module="${modHex}">
        ${rowsHtml}
      </div>
    </div>
  `;

  startEcmLiveStream0200();
}

// ----------------------------------------------------------------------------
// Read Inputs: stale-data protection + "no communication" detection
// ----------------------------------------------------------------------------
let inputsLastFrameMs = 0;
let inputsViewStartMs = 0;
let inputsNoComm = false;
let inputsGoodCount = 0;        // consecutive good reads since an error (banner clears at 8 ≈ 4 s)
let inputsWatchTimer = null;

function inputsResetCache() {
  latestEcm0200Data = null;
  latestAbs0200Data = null;
  latestBcm0200Data = null;
  latestGen0200Data = null;
  ecmStreamFrameCount = 0;
  absStreamFrameCount = 0;
  bcmStreamFrameCount = 0;
  genStreamFrameCount = 0;
  inputsLastFrameMs = 0;
  inputsNoComm = false;
}

function inputsHideAllErrorBanners() {
  ['ecm', 'abs', 'bcm', 'gen'].forEach(moduleKey => {
    const banner = document.getElementById(moduleKey + '-inputs-error-banner');
    if (banner) banner.classList.add('hidden');
  });
}
// Clear the "no communication" error immediately (used by a successful manual Read Now).
function inputsClearNoComm() {
  inputsNoComm = false;
  inputsGoodCount = 0;
  inputsHideAllErrorBanners();
}
function inputsFrameArrived() {
  inputsLastFrameMs = Date.now();
  // When an error is showing, clear it only after 8 consecutive good reads (~4 s at 500 ms), so a flaky
  // bus does not flicker the banner on and off. A manual Read Now clears it at once.
  if (inputsNoComm) {
    inputsGoodCount++;
    if (inputsGoodCount >= 8) inputsClearNoComm();
  } else {
    inputsGoodCount = 0;
  }
}

function inputsShowNoComm() {
  if (currentActiveOperation !== 'inputs' || !currentActiveModule) return;
  const modKey = getActiveInputsModuleKey();
  const abbr = currentActiveModule.acronym || currentActiveModule.idHex;
  inputsNoComm = true;
  inputsGoodCount = 0;        // restart the 8-good-reads requirement for this new error
  // forget the old values: never keep showing a previous read as if it were current
  if (modKey === 'abs') latestAbs0200Data = null;
  else if (modKey === 'bcm') latestBcm0200Data = null;
  else if (modKey === 'gen') latestGen0200Data = null;
  else if (modKey === 'ecm') latestEcm0200Data = null;

  const banner = document.getElementById(modKey + '-inputs-error-banner');
  if (banner) {
    banner.classList.remove('hidden');
    banner.textContent = `No communication with ${abbr} (${currentActiveModule.idHex}). Check that the ignition is in RUN, the CAN wiring and that the module is fitted.`;
  }
  const grid = document.getElementById(modKey + '-inputs-grid');
  if (grid) {
    grid.setAttribute('data-keys', '');
    grid.innerHTML = `<div class="ecm-input-row"><span class="ecm-input-label">Waiting for ${abbr} DID 0x0200 data...</span></div>`;
  }
  const streamStatusText = document.getElementById(modKey + '-stream-status-text');
  if (streamStatusText) streamStatusText.textContent = 'NO COMMUNICATION';
}

function inputsStartWatchdog() {
  inputsViewStartMs = Date.now();
  inputsLastFrameMs = 0;
  inputsNoComm = false;
  if (inputsWatchTimer) clearInterval(inputsWatchTimer);
  inputsWatchTimer = setInterval(() => {
    if (currentActiveOperation !== 'inputs' || !document.getElementById('op-content-container')) {
      clearInterval(inputsWatchTimer); inputsWatchTimer = null; return;
    }
    if (!ecmStreamActive) return;                       // paused by the user
    const now = Date.now();
    const lastSign = inputsLastFrameMs || inputsViewStartMs;
    if (now - lastSign > 3000 && !inputsNoComm) inputsShowNoComm();
  }, 1000);
}

// Toggle the visible "Read Now" button between its normal label and a "Reading…" busy state.
// Read Now is only usable while the live stream is PAUSED (when streaming, reads already arrive live).
function setReadNowBusy(busy) {
  const btn = document.querySelector('#op-content-container .btn-read-now');
  if (!btn) return;
  const lock = busy || !!ecmStreamActive;
  btn.disabled = lock;
  btn.style.opacity = lock ? '0.5' : '1';
  const lbl = btn.querySelector('span');
  if (lbl) lbl.textContent = busy ? 'Reading…' : 'Read Now';
}
// Refresh the Read Now enabled state when streaming starts/stops (enabled only when paused).
function updateReadNowEnabled() { setReadNowBusy(false); }

function requestEcmInputs0200Once(withStream) {
  if (currentActiveOperation !== 'inputs') return;
  const modHex = currentActiveModule ? currentActiveModule.idHex : '0x7E0';
  const modKey = getActiveInputsModuleKey();
  if (!isInputsKey(modKey)) return;
  isDiagOperationRunning = true;
  setReadNowBusy(true);

  fetch(`/api/uds/inputs?id=${encodeURIComponent(modHex)}&module=${encodeURIComponent(modKey)}&did=0x0200${withStream === true ? '&stream=1' : ''}`, { method: 'POST', cache: 'no-store' })
    .then(response => response.json())
    .then(payload => {
      isDiagOperationRunning = false;
      if (payload && (payload.type === 'live_data' || payload.ok) && String(payload.did || '').replace(/^0x/i, '') === '0200' && payload.data) {
        inputsClearNoComm();      // a successful manual read clears the error immediately
        const rxMod = String(payload.module || modKey).toLowerCase();
        if (payload.gen_layout !== undefined) {
          updateGenInputs0200Dom(payload.data, payload.gen_layout);
        } else if (rxMod === 'abs') {
          updateAbsInputs0200Dom(payload.data);
        } else if (rxMod === 'bcm') {
          updateBcmInputs0200Dom(payload.data);
        } else {
          updateEcmInputs0200Dom(payload.data);
        }
      } else if (payload && payload.no_reply) {
        inputsShowNoComm();
      }
    })
    .catch(() => {
      isDiagOperationRunning = false;
    })
    .then(() => setReadNowBusy(false));
}

function startEcmLiveStream0200() {
  const modKey = getActiveInputsModuleKey();
  if (!isInputsKey(modKey)) {
    stopEcmLiveStream0200();
    return;
  }

  ecmStreamActive = true;
  updateReadNowEnabled();     // streaming -> Read Now disabled
  inputsStartWatchdog();
  if (ecmStreamPollTimer) {
    clearInterval(ecmStreamPollTimer);
    ecmStreamPollTimer = null;
  }

  const btnLblId = pickByModule(modKey, 'btn-toggle-abs-stream-lbl', 'btn-toggle-bcm-stream-lbl', 'btn-toggle-ecm-stream-lbl');
  const badgeId = pickByModule(modKey, 'abs-stream-status-badge', 'bcm-stream-status-badge', 'ecm-stream-status-badge');

  const btnLbl = document.getElementById(btnLblId);
  if (btnLbl) btnLbl.textContent = 'Pause';
  const badgeEl = document.getElementById(badgeId);
  if (badgeEl) badgeEl.classList.remove('paused');

  // Notify ESP32 to stream DID 0x0200 for the active module (ecm, abs, or bcm).
  // ORDERING FIX: a previous stopEcmLiveStream0200() (called by navigateToOperation) may still have an
  // HTTP "stream?enable=0" request in flight. The single-threaded ESP32 server would process it AFTER
  // our WebSocket start_stream and silently cancel the stream. So wait for that request first.
  const mySeq = ++ecmStartSeq;
  Promise.resolve(ecmStopPending).then(() => {
    if (mySeq !== ecmStartSeq || !ecmStreamActive) return;   // superseded by a newer start/stop
    if (telemetryWs && telemetryWs.readyState === WebSocket.OPEN) {
      try {
        telemetryWs.send(JSON.stringify({ cmd: 'start_stream', module: modKey, id: activeModuleHex(), did: '0200' }));
      } catch (e) {}
    } else {
      initTelemetryWebSocket();   // onopen sends start_stream
    }
    // Trigger a single initial read; all subsequent updates arrive via the 200ms WebSocket push stream.
    // If the WebSocket is not open yet, also ask the HTTP endpoint to enable streaming (fallback).
    requestEcmInputs0200Once(!(telemetryWs && telemetryWs.readyState === WebSocket.OPEN));
  });
}

function stopEcmLiveStream0200() {
  ecmStreamActive = false;
  updateReadNowEnabled();     // paused -> Read Now enabled
  ecmStartSeq++;   // cancel any delayed start
  if (ecmStreamPollTimer) {
    clearInterval(ecmStreamPollTimer);
    ecmStreamPollTimer = null;
  }
  const modKey = getActiveInputsModuleKey();
  if (telemetryWs && telemetryWs.readyState === WebSocket.OPEN) {
    // WebSocket is ordered: a later start_stream can never be overtaken by this stop.
    try {
      telemetryWs.send(JSON.stringify({ cmd: 'stop_stream', module: modKey, id: activeModuleHex(), did: '0200' }));
    } catch (e) {}
    ecmStopPending = null;
  } else {
    // No WebSocket: fall back to HTTP and remember the request so a following start waits for it.
    ecmStopPending = fetch('/api/uds/inputs/stream?enable=0', { method: 'POST', cache: 'no-store' })
      .catch(() => {})
      .then(() => { ecmStopPending = null; });
  }
}

function toggleEcmLiveStream0200() {
  const modKey = getActiveInputsModuleKey();
  const btnLblId = pickByModule(modKey, 'btn-toggle-abs-stream-lbl', 'btn-toggle-bcm-stream-lbl', 'btn-toggle-ecm-stream-lbl');
  const badgeId = pickByModule(modKey, 'abs-stream-status-badge', 'bcm-stream-status-badge', 'ecm-stream-status-badge');
  const txtId = pickByModule(modKey, 'abs-stream-status-text', 'bcm-stream-status-text', 'ecm-stream-status-text');

  if (ecmStreamActive) {
    stopEcmLiveStream0200();
    const btnLbl = document.getElementById(btnLblId);
    if (btnLbl) btnLbl.textContent = 'Resume';
    const badgeEl = document.getElementById(badgeId);
    if (badgeEl) badgeEl.classList.add('paused');
    const txtEl = document.getElementById(txtId);
    if (txtEl) txtEl.textContent = 'PAUSED';
  } else {
    startEcmLiveStream0200();
  }
}

