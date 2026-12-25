# Controller API

The Raspberry Pi controller is the source of truth. Home Assistant and WebUI are clients only.

All machine endpoints require `Authorization: Bearer <API key>`. Keys are made in the WebUI under
**Opsætning → Adgang for programmer**, look like `dth_` + 43 characters, and are stored only as a SHA-256 hash.
A key is never accepted in the URL. The token from 1.8.x and earlier (`controller-token.json` or
`DANTHERM_CONTROLLER_TOKEN`) was moved in as the key *Home Assistant* with the scope `control` and keeps working.

| Scope | WebUI name | Endpoints |
| --- | --- | --- |
| `read` | Kun læse | `GET /api/controller/state`, `GET /api/controller/rooms` |
| `control` | Læse og styre | `read` + `POST /api/controller/heartbeat`, `/inputs`, `/signals`, `/command`, `/ha-catalog` |
| `admin` | Administrator | `control` + `POST /api/controller/config` (settings, like a technician in the WebUI) |

No key can manage users, keys, the Kontrolrum sign-in or the Pi itself.

Answers: `401` unknown, deleted or expired key; `403` the key lacks the scope, or it is limited to the home
network and the call came from outside or through a proxy/tunnel (`X-Forwarded-For`, `Forwarded`,
`CF-Connecting-IP` …); `429` with `Retry-After` when a key makes more than 120 reads, 240 heartbeat/inputs/signals
or 60 command/config calls a minute, or an address sent 10 wrong keys within 5 minutes (a valid key is never held
back by that). Changes made with a key show the key's name in the change log (`apikey:<name>`; the moved key keeps
`home_assistant`).

## GET /api/controller/state

Returns persistent controller configuration, desired/effective state, actual HCH/HAC1 state, master arbitration and smart-room diagnostics.

## POST /api/controller/command

Accepts the same persistent configuration fields as the WebUI, except `enabled` is forbidden because the Pi controller cannot be user-disabled.

Examples:

```json
{"mode":"manual","manual_level":4}
```

```json
{"mode":"smart_auto"}
```

```json
{"afterheat_setpoint":22}
```

The HAC1 afterheat setpoint writes only the verified FC16 block 185..189;
register 186 carries the requested setpoint in degrees Celsius multiplied by
256, with the other words kept to their captured values. No standalone
single-register write has been verified.
The live temperature block 180..184 is refreshed independently every four
seconds while the Pi is the permitted bus master, preserving the outdoor
temperature used by HAC1's afterheat lockout. `t3_setpoint` and `t5_setpoint`
are currently persisted locally only; no verified Modbus write mapping exists
for either setting.

Live T2, T2AH, HAC1 frost, and HRC2 T5 readings are hidden from state and
history when no valid sample has arrived for 45 seconds. Missing samples are
stored as gaps, not as repeated copies of the last value. Historical rows
without freshness markers from before this change are treated as unverifiable
and their affected temperature values are hidden.

The controller-aware gateway enables read-only active polling by default;
`serial.active_reads_enabled: false` remains an opt-out. Active polls run only
when Pi owns the bus or after the configured quiet-time takeover probe. Valid
HCP4 FC03/FC04 read requests and FC06/FC16 writes mark HCP4 active, pausing
Pi polls until the bus has been quiet for the master release timeout (10
seconds by default). The passive gateway entry point keeps active polling
disabled unless explicitly enabled.

```json
{"fireplace":true}
```

## POST /api/controller/inputs

Leased Home Assistant room measurements. They are never written directly to Modbus.

```json
{
  "source":"home_assistant",
  "valid_for_s":180,
  "rooms":{
    "bathroom":{"temperature":22.8,"humidity":68.4,"enabled":true,"control":true,"priority":"high"},
    "bedroom":{"co2":1180,"enabled":true,"control":true,"priority":"auto"},
    "kitchen":{"co2":920,"enabled":true,"control":false,"priority":"low"}
  }
}
```

Pi derives levels 1–4 (or 1–6 with six-step control, `fan_step_count`) from worst-room CO2/RH and a 10-minute RH rise trigger. Priority changes how early a room reacts, but a severe normal-priority measurement still beats a mild high-priority measurement. Disabled and monitor-only rooms never control ventilation. The HCH5/HAC1 local CO2/RH sensors remain part of the decision. Stale leased input automatically falls back to Local Auto with the configured downshift/boost protection.

At most 32 rooms are accepted. Invalid metadata or out-of-range measurements return HTTP 400 instead of being silently used. Bypass is status-only in this beta; non-`auto` commands are rejected because the verified hardware sequence is not documented.

## POST /api/controller/signals

Leased external switches, machine token required. Today only `fireplace`: while `true` and *Automatic fireplace mode* is enabled in the WebUI, the Pi holds the unit's fireplace mode (bypass closed) and keeps it for the configured afterrun after the signal ends. The lease (`valid_for_s`, 30–900 s, default 300) must be renewed; an expired lease counts as `false`.

```json
{"fireplace":true,"valid_for_s":300}
```

From 1.14.0-beta.20 also the district-heating unit's heating supply for the afterheat's water side, both optional, °C 5..95 (`null` clears): `heating_supply_c` (measured) and `heating_supply_wanted_c` (its own wanted supply). Whatever `valid_for_s` says, the Pi uses them only for 120 s after they came. The measured supply less the pipe's learnt loss stands in for the own 1-Wire supply sensor when that is missing; both are shown in the WebUI. A value out of range refuses the whole request before any field is applied.

```json
{"heating_supply_c":50.9,"heating_supply_wanted_c":51.9,"valid_for_s":120}
```

From 1.14.0-beta.54 also `heating_pump_running` (optional, `true` / `false`, `null` clears): whether the circulation pump that feeds the coil runs. Like the supply it counts for 120 s after it came; missing or old means unknown, and then nothing changes. While it is `false` for 15 s the Shelly valve rests (closed when it pulses at the seat, else at the opening in force), the coil model learns nothing, and the law starts gently when the pump runs again. Never at frost risk, and a "stopped" that does not fit warm air for 10 minutes is ignored until the pump runs. State: `afterheat_heating_pump_running`, `afterheat_valve_pump_pause`.

Rooms sent to `/api/controller/inputs` can also serve as measurement sources chosen in the WebUI: a stove temperature for automatic fireplace mode, outdoor humidity for absolute-humidity control, and a room temperature for afterheat. Rooms selected as stove or outdoor sources never take part in air-quality decisions; send them with `"control": false`, or give them the type `source`, `outdoor` or `extract` on the page Rum.

## Rooms: POST /api/controller/ha-catalog and GET /api/controller/rooms

Rooms are set up in the WebUI on the page **Opsætning → Rum** and stored in the controller config as `room_setup`
(a list of rooms: `id`, `name`, `area_id`, `type`, `priority`, `control`, `enabled`, `unit_sensor`, `sensors`
`{temperature, humidity, co2, pm25}` and, for bathrooms, optional `rh_setpoint`, `rh_hysteresis`, `max_level`; for rooms that control, an optional `co2_limit` in ppm, 600–2000, that replaces the house `co2_setpoint` for that room only — leave it out for the house value).
Types: `normal`, `bedroom`, `bathroom`, `kitchen` (indoor rooms in the control), `source`, `outdoor`, `extract`
(measuring only, usable as sources) and `excluded` (not ventilated, ignored everywhere). At most one room has
`unit_sensor` – the room the unit's own sensor (T5 and RH) sits in; the unit fills in what HA does not measure there.
Technicians and administrators save it with `POST /api/controller/config` `{"room_setup": [...]}`.

Home Assistant sends its areas and their sensors (start-up and every 10 minutes):

```json
{"areas": [{"area_id": "stue", "area_name": "Stue", "sensors": [
  {"entity_id": "sensor.stue_temperature", "name": "Stue temperatur", "kind": "temperature", "unit": "°C"}]}],
 "legacy_rooms": {"Bad": {"room_type": "bathroom", "entities": {"humidity": "sensor.bad_rh"}}}}
```

`legacy_rooms` (the rooms from the integration's old options flow) become the room setup once, when the Pi has
none and never had one. The answer, like `GET /api/controller/rooms`, is the room setup, the catalogue and its age.
HA then sends the values of the chosen sensors to `/api/controller/inputs` under the room names; the room setup on
the Pi decides type, priority and control, and drops excluded rooms.

## Afterheat valve through a Shelly (beta, off by default)

From 1.14.0-beta.8 the Pi can drive the afterheat valve steplessly through a Shelly Dimmer 0/1-10V PM Gen3
whose switched output pulls a changeover relay: Shelly off → the relay drops and HAC1's own 0-10 V drives the
valve; Shelly on → the Shelly's 0-10 V drives it. It only takes effect with `afterheat_control_mode: "pi"`.
Any fault turns the Shelly off, so HAC1 drives again; the Shelly's own off-timer (`toggle_after`) does the same
if the Pi stops answering.

These settings are changed in the WebUI (technician/administrator) or with an `admin` key; a `control` key gets
`403` for them on both `/command` and `/config`.

| Key | Default | Values |
| --- | --- | --- |
| `afterheat_actuator` | `"hac1"` | `"hac1"` or `"shelly"` (`shelly` needs a host) |
| `afterheat_shelly_host` | `""` | IPv4 address or host name, optional `:port`, e.g. `"192.168.1.50"` |
| `afterheat_shelly_watchdog_s` | `90` | 30..300; the Shelly's off-timer (at most 60 under the frost lock) |
| `afterheat_shelly_renew_s` | `20` | 5..60, at most a third of the watchdog |
| `afterheat_valve_min_percent` | `1.0` | 1..30 |
| `afterheat_valve_max_percent` | `100.0` | 20..100, at least min + 5 |
| `afterheat_shelly_relay_min_w` | `0.8` | 0..20 W; relay coil power below this means the relay did not pull (0 = no check) |
| `afterheat_shelly_ble` | `false` | Bluetooth as reserve when WiFi fails (needs a MAC) |
| `afterheat_shelly_ble_mac` | `""` | `"AA:BB:CC:DD:EE:FF"` |
| `afterheat_valve_pulse_enabled` | `false` | Short pulses at the valve's seat: between `low` and `high` the valve gets `high` for a share of each period and `low` the rest, instead of a small steady opening it cannot hold |
| `afterheat_valve_pulse_low_percent` | `11` | 1..30 whole %; surely closed (a little under the closing point) |
| `afterheat_valve_pulse_high_percent` | `16` | 2..40 whole %, at least low + 2; surely open (about 1.5 % over the opening point) |
| `afterheat_valve_pulse_period_s` | `120` | 20..300 s (from 1.14.0-beta.19; was 60..300) |
| `afterheat_valve_pulse_auto` | `false` | The Pi chooses the period itself (from 1.14.0-beta.53): the longest one, 20..60 s, that the shared coil model and the measured swing say keeps the air after the coil within about 0.6 K top to bottom; at most half of the coil's faster lag. `afterheat_valve_pulse_period_s` is then not used. The period in force is `afterheat_valve_pulse_period_now_s` in the state |
| `afterheat_valve_motor_s_per_percent` | `0.3` | 0..10 s per % of travel of the valve's motor (measured live: about 30 s from closed to fully open); the pulses are sized so their heat, the motor's ramps up and down included, matches the duty. `0` = an instant valve (the pulses exactly as before 1.14.0-beta.19) |
| `afterheat_valve_crack_percent` | `0` | Where water starts to flow (%): `0` = automatic (`low` + 1), else from `low` up to under `high` |
| `afterheat_valve_crack_test` | – | An action, never saved: `"start"` or `"stop"` the search for the valve's opening point (administrators only). It runs only while the Shelly drives in mode `pi` with the own after-coil sensor healthy, the frost sensor more than 4 K above its limit, the fans running, not during the unit's own frost reduction (`actual_unit_frost_protection`: the reduced air would distort it), and under the frost lock only with the coil warm on both sides (air before the coil and frost sensor at least 12 °C) and the colder after-coil reading at least 1 K above the frost floor (rounded up; 1.14.0-beta.24, before: never under the frost lock) and the air at most 1 K above the target. It holds `low` until the air is steady, then holds steady openings `low`+1, `low`+2 ... up to `high`, each at least the coil's dead time plus its lag (the coil model's, 60 s + 110 s before it has learnt) and until the rise still to come is small (at most 6 min); a step is judged only on the air after its dead time, its rise is the end value extrapolated from the line (slope x lag), measured against the air before the coil when that is known (so a drifting inlet cancels). It ends early at a 4 K rise, with the air 2 K above the target, or when the time left does not fit another step. It stops at once (no result) on any safety rule, frost (any of the conditions above), the unit's frost reduction, air 2.5 K above the target, a missing sensor, a change of the settings, the supply fan moving more than 5 percentage points, or after 30 min. The result is only a suggestion (see `afterheat_valve_crack_test` in the state) |
| `afterheat_model_relearn` | – | An action, never saved: `true` = "Lær forfra" (administrators only). The shared coil model goes back to the prior, every algorithm's learned state and the standard pilot's heat per level, fall overruns and hold biases are cleared, the Shelly law forgets a lowered `low`; the energy telemetry and HAC1's clock phase stay. Saved at once. The same happens by itself when the measurement basis changes (`t2_offset_k`, `afterheat_air_source`, the own after-coil sensor, `afterheat_actuator`); a store from before 1.14.0-beta.19 adopts the current basis without a reset, and the runtime's temporary fallback to HAC1's sensor never counts |

```json
{"afterheat_actuator":"shelly","afterheat_shelly_host":"192.168.1.50"}
```

State fields in `GET /api/controller/state`:

| Key | Meaning |
| --- | --- |
| `actual_afterheat_valve_percent` | The valve opening: the Shelly's read-back brightness with one decimal while it drives, else HAC1's level × 10 |
| `actual_afterheat_level` | HAC1's own level register (unchanged) |
| `afterheat_actuator` | The chosen actuator |
| `afterheat_valve_state` | `hac1`, `starting`, `shelly`, `cooldown` (10 min after a fault) or `latched` (off until the next save) |
| `afterheat_valve_active` | `true` while the Shelly drives (starting or shelly) |
| `afterheat_valve_percent` | Same opening as `actual_afterheat_valve_percent` (also in history, one decimal) |
| `afterheat_valve_command` / `afterheat_valve_wanted` | The opening sent to the Shelly / the control law's own wish (%) |
| `afterheat_valve_low_percent` / `afterheat_valve_high_percent` | The limits in force (%) |
| `afterheat_valve_reason` | Plain Danish: what the valve control does now |
| `afterheat_valve_handback_reason` / `afterheat_valve_handback_at` | Why and when HAC1 last took over |
| `afterheat_valve_retry_seconds` | Seconds until the Shelly may take over again after a fault |
| `afterheat_valve_shadow_setpoint` | The setpoint HAC1 gets while the Shelly drives (so a takeover lands softly) |
| `afterheat_valve_start_source` | Where the Shelly's takeover started while it drives: `model` (the coil model's steady opening), `hac1_avg` (HAC1's mean opening over the last 10 min it drove) or `hac1_level` (HAC1's level now); `null` while HAC1 drives |
| `afterheat_valve_relay_ok` | `true`/`false` from the relay coil power, `null` unknown or check off |
| `afterheat_shelly_online` / `afterheat_shelly_error` / `afterheat_shelly_last_ok_seconds` | Connection to the Shelly |
| `afterheat_shelly_output` / `afterheat_shelly_brightness` | The Shelly's own read-back output and brightness (%) |
| `afterheat_shelly_power_w` / `afterheat_shelly_temperature` | Relay coil power (W) and the Shelly's temperature (°C) |
| `afterheat_shelly_channel` | `"wifi"`, `"bluetooth"` or `null`: the channel of the last good call |
| `afterheat_shelly_ble_state` | Plain Danish state of the Bluetooth reserve |
| `afterheat_valve_pulse_active` | `true` while the valve pulses at its seat; `null` while HAC1 drives |
| `afterheat_valve_pulse_duty` | The share of this period at `high` (0-100 %) while pulsing, else `null` |
| `afterheat_valve_pulse_low_percent` / `afterheat_valve_pulse_high_percent` | The pulse levels in force (`low` after any lowering); `null` with pulses off |
| `afterheat_valve_pulse_low_lowered` | 0-3: how many % `low` lowered itself because the air stayed warm there (the valve did not close); `null` with pulses off |
| `afterheat_valve_equivalent_percent` | The control law's continuous opening (%) while the Shelly drives; while pulsing the steady opening the pulses stand for |
| `afterheat_valve_motor_position_percent` | Where the valve's motor is estimated to be (%) while the Shelly drives, else `null` |
| `afterheat_valve_pulse_on_s` / `afterheat_valve_pulse_crack_percent` | This period's on-time (s) as sized to the motor, and the opening point used; `null` when not pulsing |
| `afterheat_valve_crack_test` | The opening-point search: `status` (`idle`, `running`, `done`, `aborted`, `refused`), `step` and `reason` in plain Danish, `started_at`/`ended_at`, `results` per step (`percent`, `rise_k`, `air_c`, `held_s`, `settled`, `full`) and `suggestion` (`crack_percent`, `gain_k_per_percent` = K per % above it, `pulse_low_percent`/`pulse_high_percent` = a suggested pair: `low` one under the opening point, `high` the first opening giving about 3-4 K, never above the highest opening measured, `baseline_c`, `confidence` `high`/`medium`/`low`, `text`). Kept in memory until the next measurement or a restart; nothing is applied by itself Since 1.14.0-beta.25 also `blocked_reason` (why a start is refused right now, plain Danish; `null` when it could start or while it runs), `fan_hold_level` and `fan_hold_text` (while it runs the automatic fan level is held at the level it started at, at most 45 min; the owner's choices, cooling and a rise for poor air go through, and a level that changes anyway stops it) |
| `afterheat_model.refit_last.fan_*` | The fan's exponent fitted on its own on the minutes around fan changes (1.14.0-beta.25): `fan_exp_fit`, `fan_rmse_prior` / `fan_rmse_fitted` (K on those minutes), `fan_accepted` (1 adopted, 0.5 moved a third of the way, 0 kept) and `fan_segments`; missing without at least two fan changes in the buffer. `fan_exp` is the exponent in use after the re-fit |
| `afterheat_model.prediction_checks` | The minute-ahead checks of the last hour, saved with the model since 1.14.0-beta.25 (a restart keeps them; the first 2 min after the filter starts again, or another air sensor, are not scored). A learned model's `state` changes only on at least 10 checks |
| diagnostics code `supply_fan_fault` | 1.14.0-beta.25: register 8 says frost, but the supply fan runs far below even the frost speed (`actual_unit_frost_fan_fault`) for 5 min: its own warning "Tilluftsblæseren kører langt langsommere end den skal …" (mailed like the other alarms, no push); the general `fan_speed_mismatch` leaves the supply to it |
| `afterheat_model.relearn_at` / `afterheat_model.relearn_reason` | The last "Lær forfra" (Unix time) and why: `owner` or `basis changed`; `null` before the first. While `afterheat_model.state` is `learning` the Shelly law opens at half its usual pace |
| `afterheat_model_state`, `afterheat_model_progress_percent`, `afterheat_model_learned_minutes`, `afterheat_model_needed_minutes`, `afterheat_model_since_relearn_minutes`, `afterheat_model_prediction_error_k`, `afterheat_model_pace_limited`, `afterheat_model_text`, `afterheat_model_relearn_at`, `afterheat_model_relearn_reason` | How far the coil model has come, flat (1.14.0-beta.23, also under `now` in the afterheat view). `state`: `learning`, `uncertain` or `ready`. `progress_percent` 0-100: while learning the larger of learned minutes / `needed_minutes` (30) and observed time since the model began / 60 min, at most 99; 100 exactly when the model leaves `learning` (30 learned minutes and a prediction score) or the Shelly law's half pace upwards ends (`pace_limited` false); 100 when `ready`/`uncertain`. `since_relearn_minutes`: observed minutes since the last "Lær forfra", `null` before the first. `text`: one line of plain Danish for the WebUI and Home Assistant |
| `afterheat_valve_air_glitches` | Short downward dips of the air sensor held by the dip filter since the takeover; `null` with pulses off |
| `afterheat_shelly_resolution` | The opening's step on the Shelly (%): `0.1` (firmware 1.x), or `1` once the Shelly has refused decimals (firmware 2.x takes whole percent only; the valve then moves in whole percent, a new one only when the wish is 0.65 % away); `null` without a Shelly address |
| `afterheat_shelly_firmware` | The Shelly's firmware version (`ver` from `Shelly.GetDeviceInfo`), read when it first connects, then at most hourly and after a reboot; `null` while unknown or without a Shelly address. A changed version makes the driver try decimals again, so `afterheat_shelly_resolution` follows a firmware rollback or update |
| `actual_unit_frost_protection` / `actual_unit_frost_supply_percent` / `actual_unit_frost_source` | The unit's own exchanger frost reduction holds the supply back, the percent the real supply speed corresponds to, and which sign said it: `readback` (register 67 lowered), `status` (register 8 = 5, first since 1.14.0-beta.24) or `rpm` (the supply speed, the reserve while register 8 is missing or shows an unknown value). While it is on, the afterheat (law, coil model, pilot) uses that lower supply percent instead of the written one, and the opening-point measurement is refused/stopped |
| `actual_unit_frost_status_flag` / `actual_unit_frost_by_rpm` / `actual_unit_frost_fan_fault` | Each sign on its own (1.14.0-beta.24): register 8 (`true` at 5, `false` at 2, `null` missing/unknown), the speed detector, and register 8 = 5 with the supply fan far below even the frost speed (a fan fault: not counted as frost reduction, so diagnostics still alarm) |

## Hardware profile

Since 1.14.0-beta.29 the state says which optional parts the installation has, so an HCH5 without a HAC1 (Modbus slave `0x40`) is not polled, steered or shown as if it had one. All fields are in both the full and the compact state (`?compact=1`) and in `/api/live`.

| Field | Values |
| --- | --- |
| `afterheat_installed` | Setting, `auto` (default), `yes` or `no`; `POST /api/controller/config` with `{"afterheat_installed": "no"}` (admin/configure) |
| `hw_hac1` | `yes`, `no`, `fault` (answered before on this installation, silent for 3 minutes on a healthy bus; alarm `hac1_lost`), `detecting` (auto: not answered yet, at most 10 minutes of healthy bus) |
| `hw_afterheat` | `yes`, `no`, `detecting`. `no` only with `afterheat_installed: no`, or auto with no HAC1 found and no Shelly valve set up |
| `hw_water_sensors` | `yes`, `no` (no 1-Wire sensor has the role `t2`, `after_coil`, `water_flow` or `water_return`, or no afterheat), `fault` (one of them does not answer) |
| `hw_afterheat_valve` | `shelly` (`afterheat_actuator: shelly` with an address), `hac1`, `no` |
| `hw_hac1_text`, `hw_afterheat_text`, `hw_water_sensors_text`, `hw_afterheat_valve_text`, `hw_profile_text` | Plain Danish text for each, and a summary |
| `hw_profile_source` | `auto` or `manual` (the installer chose yes/no) |
| `hac1_ever_seen` / `hac1_absent_confirmed` | Saved flags: the HAC1 answered once on this installation / auto decided it is not there. Not settable through the API |

With `hw_afterheat: no` the controller writes nothing to the HAC1 and runs no afterheat control, model, Shelly valve or frost lock; `afterheat_command` is `null`, `afterheat_frost_lock` is `false`, and the afterheat alarms (`afterheat_no_lift`, `coil_frost`, `afterheat_water_cold`, `afterheat_pilot_fallback`, `afterheat_rate_high`, `afterheat_status_stale`, `hac1_lost`) are never raised. With `hw_hac1: no` the gateway only probes slave `0x40` once every 10 minutes (one try, not in `rs485_hac1_*`), and with `afterheat_installed: no` never. A Shelly valve without a HAC1 still drives the afterheat, but the HAC1 is not written.

## Balance calibration (1.14.0-beta.34)

"Kalibrér balance" measures the duct ratio `k_supply/k_extract` that makes the chosen `balance_extract_excess_percent` true **through the exchanger**. It holds the normal step (`normal_level`) with its extract percentage fixed and moves only the supply fan, adaptively ("frit slag" until the two sides meet): it starts at the supply the duct ratio in use expects for balance, then moves towards the crossing (from the line through the points so far, or with one point from the physics), 5–15 % of supply/extract rpm per move and a little past it, until `ε ud − ε ind` changes sign; then it fills in next to the crossing until 5 settings are measured (at most 8 settings, 3 hours). Each setting waits until the temperatures are steady (at least 10 min, the first 15 min; at most 25 min, an extreme setting at most 15 min; steady = `ε ud − ε ind` moves less than 0.3 %-points and `ε ind` less than 0.6 %-points per 10 min over the last 6 min), and the mean of the last 5 min is its point. A weighted straight line through the (up to 5) points nearest the crossing gives the zero `x*` of `ε ud − ε ind` against `x = supply rpm / extract rpm`; the suggested duct ratio is `1/x*`. A typical run takes 1–1½ hours.

Limits of the search: supply at least 10 % and at least 40 % of the extract fan's speed (the floor), and normally at most the extract percentage. The balance's 35-point limit (`MAX_PERCENT_GAP`) does not apply to the calibration. Supply goes above extract (up to 15 points, against Dantherm's "supply never above extract") only when the crossing needs it, and the result says so (`supply_above_extract`). Settings that end at the same fan speed count as one point.

`ε ind = (T2 − T1)/(T3 − T1)`, `ε ud = (T3 − T4)/(T3 − T1)`, with T2 from the 1-Wire role `t2` (raw), T3 the extract temperature (the duct sensor while healthy), and T1/T4 from the own 1-Wire roles `intake`/`exhaust` while healthy, else the unit's. Corrections: **fan heat** (half of each fan's power on each side, the whole on a side measured by an own duct sensor; power from `unit_power_w` split by speed, else the fan model) and **condensation** (when T4 is below the dew point of the extract air, from the indoor absolute humidity, the exhaust is taken as saturated at T4 and the latent heat of the water lost is added to `T3 − T4`, i.e. the extract side is counted in enthalpy). Casing losses and sensor differences are not corrected; no offset is ever added to a 1-Wire sensor.

**Confidence:** `high` (zero inside the measured range, relative error of `x*` ≤ 3 %, at least 4 steady points), `medium` (≤ 7 %), `low` otherwise, and always `low` when extrapolated (at most 25 % of the range), when the measured ratio lies outside 0.70–1.50 (the suggestion is capped), or when the slope disagrees with the physics by more than a factor 2 (`ε ud − ε ind = ε ind × (R − 1)` predicts `slope × x* ≈ ε ind`).

**When it may run:** only while `T3 − T1` holds at least 10 K for 10 min (offered, `available: true`) and until it has held below 8.5 K for 10 min (hysteresis); the WebUI shows nothing while it is not available, and `start` is refused. A running calibration ends below 8 K for 5 min. Further: the Pi is bus master; no fireplace (manual, automatic or signalled) now or within the last 3 hours (a fire with extra underpressure can pull smoke in), standby, bonfire, Quick Boost, Køl, vacation, open bypass (also free/night cooling), unit frost protection, urgent air demand (HA boost, bathroom drying, unit RH/CO2 over the limit), valve opening-point test; T4 at least 1 °C (near frost: ice in the core); all of T1–T4 and both fan speeds present (missing for 2 min ends it); the supply fan not held below the floor for 5 min; the stove sensor (`stove_temperature`) not 2 K warmer than at the start. The afterheat's frost lock does not touch the fans and does not stop it.

**Nothing is changed while it runs:** the engine holds the fans through an overlay (`effective_reason` "Kalibrerer luftbalancen · skridt x af n · indblæsning y %", flag `balance_calibration_active`, renewed every tick and dropped after a minute without one); mode, step, excess, duct ratio and profiles stay as they are. Stopping, any change of `mode`, `manual_level`, fireplace, standby, boosts, bonfire, vacation, bypass, step settings or balance settings (WebUI, Home Assistant or the API), a press on the HCP 4 (it becomes bus master), a guard above, or a restart (`aborted`, "Pi'en genstartede under kørslen") ends the run, and the house simply runs on as before. The heat-balance learner takes no windows while it runs.

### Heat lost through the casing (unit on a cold loft)

`ε ud − ε ind` only depends on `(T1 + T3 − T2 − T4)/(T3 − T1)`, so equal errors on T1 and T4 cancel, but heat the unit loses through its casing does not: on a cold loft the extract air loses heat after T3 (before the core) and the supply air after the core (before T2). Both look like "more supply than extract" without any imbalance. With the loft temperature from the 1-Wire role `attic` the energy balance is

`C_s (T2 − T1) = C_e (T3 − T4) − UA ((T2 + T3)/2 − T_loft)`, i.e. `ε ud = r · (x · ε ind) + u · ((T2 + T3)/2 − T_loft)/(T3 − T1)`

with `r` the duct ratio, `x` = supply/extract rpm and `u = UA/C_e` (constant during a run: extract does not move). A least-squares fit over all settings gives `r` (the suggested ratio) and `u` (the loss, reported in W as an estimate) at once; the loss is constant in watts while the imbalance moves with the supply, which is what separates them (method (a)). Used when the warm air in the unit is at least 8 K above the loft (`casing.cold_attic`). The result is accepted (`casing.separable`) only when `r` is within 0.5–2.5, its standard error at most 6 % and `u` not clearly negative; otherwise `result.casing_unresolved` is set, the report says that loss and imbalance could not be told apart, lists the casing loss as the first possible cause and offers no "Ret det". A second run at another total airflow (the loss in kelvin scales with 1/airflow, the imbalance does not; method (b)) would separate them better but is not done. Without an `attic` sensor the plain crossing is used and the report notes that a cold loft can bias it.

The owner's manual test (three settings 4 % apart, loft about 2 °C) cannot separate them: the fit gives a negative ratio with a 20 % error, so the report refuses the fix.

A measured indoor-outdoor pressure (`house_pressure_pa`, see below) is the preferred measure of the balance in the house: when it is more than 1 Pa and the fix would push it further the same way (a higher ratio means less supply, i.e. more underpressure), the report says the pressure and the temperatures disagree and offers no "Ret det".

### The report

After a run `balance_calibration.report` (kept with the date, `created_at`) says in plain Danish what was found:

- `kind: "adjustment"` ("Kun justering"): a crossing inside a reasonable range and nothing that looks wrong. "Ret det" (`apply`) is offered.
- `kind: "possible_fault"` ("Mulig fejl"): `findings`, each with what was `seen`, what it **can** be (`causes`, most likely first, never certain) and how to find out (`check`). "Ret det" is only offered (`fix_allowed`) when the crossing itself is confident (high/medium), and then with `fix_warning`.
- `kind: "no_result"`.

Findings and their thresholds: no crossing even at the limits (a T1/T4 measuring error, T2 placement, a leak between the sides of the core); a ratio more than 30 % from what was **measured** before (an earlier calibration, else the heat-balance learning; never the installer's commissioning, which may predate a change such as sealing the unit: a large difference from the ratio in use alone is only a note in "Kun justering"); recovery at the balance below 80 % (normal 85–95 %; a dirty core, a leaking bypass); unsteady measurements (2 settings that never settled, or more than 7 % uncertainty); a slope that disagrees with the physics (sensor placement or leaks); attic air in the extract above 5 % (`attic_air_percent`, the duct loss rooms → duct sensor over rooms − attic, from `extract_duct_loss_percent`): the exchanger can then be in balance while the house has overpressure, so the duct must be sealed first; the unit's T1 more than 1 K from the house's own outdoor sensor (the "Udeluft" room) on average during the run without a healthy own `intake` sensor (`t1_doubtful`, `t1_difference_k`): a T1 error of d K moves `ε ud − ε ind` by about d/(T3 − T1) × 100 points, so then no fix is offered until T1 is cleared up (1-Wire sensor in the intake duct, or an indoor/outdoor pressure sensor).

The report also has the points, the crossing (`crossing.supply_percent`), the old and new ratio (`ratio_old`, `ratio_new`, `ratio_measured`), `recovery_at_balance`, the normal step before and after the fix against the house's need from the airflow plan (`airflow`: `supply_percent_now`, `supply_real_m3h`, `supply_model_m3h`, `supply_percent_new`, `supply_new_m3h`, `extract_m3h`, `required_m3h`; estimates from the fans) and `airflow_text`, a `checklist` of signs of under- and overpressure the owner can check (an outer door that is hard to close means underpressure, a paper at an extract valve, a stove that draws badly), and `method_note`: the calibration finds the **balance through the exchanger**, not the airflow itself (that needs a measurement at the valves).

`house_pressure_pa` (indoor minus outdoor, negative = underpressure): since 1.14.0-beta.42 the own pressure meter's 1-minute mean (see [Pressure meter](#pressure-meter-indoor-outdoor-and-controlled-overpressure-1140-beta42)), else a value sent by Home Assistant. When there is one, the report quotes it.

**"Ret det"** (`apply`) sets `balance_ratio_mode` to `fixed`, `balance_duct_ratio` to the suggested ratio (capped to 0.70–1.50), switches the balance on and recalculates every step. When the measured ratio needs supply more than 35 points below extract on a step, it also raises the balance's gap limit `balance_max_gap` to what is needed (at most 50; the 35-point limit is a sanity limit from the first controller, not a Dantherm or fan limit). The previous `balance_ratio_mode`, `balance_duct_ratio`, `balance_enabled` and `balance_max_gap` are kept, and **"Fortryd"** (`undo`) puts them back. A monthly run with `balance_calibration_auto_apply` applies by itself only a "Kun justering" with high confidence.

Actions and settings (`POST /api/controller/config`, admin):

| Field | Meaning |
| --- | --- |
| `balance_calibration_action` | `start` (refused with a Danish reason when it may not run, e.g. "Kalibreringen kan ikke starte: Det er ikke koldt nok udenfor …"), `stop`, `apply` ("Ret det"; refused without a result that may be used), `undo` ("Fortryd"), `dismiss` ("Luk rapporten") |
| `balance_calibration_monthly` | `false` by default. Run by itself between 01 and 05 at night when it is available and the last result is at least 30 days old (tried at most once an hour) |
| `balance_calibration_auto_apply` | `false` by default. Use the result of a monthly run by itself when it is "Kun justering" with high confidence |

Status in `/api/controller/state`: `balance_calibration` with `state` (`idle`, `running`, `done`, `aborted`), `reason`, `trigger` (`manual`/`monthly`), `available`, `step`, `steps` (at least 5), `plan` (supply % tried), `level`, `extract_percent`, `supply_percent`, `step_seconds`, `remaining_seconds`, `expected_minutes` (`[60, 90]`), `live` (`eps_in`, `eps_out`, `d`, `delta_t`, `condensing`, `latent_k`), `points` (per setting: `x`, `d`, `sd`, `eps_in`, `eps_out`, `delta_t`, `latent_k`, rpm, `steady`, `seconds`, `supply_percent`, `same_as_earlier`), `end_reason` (`done`, `limit`, `max_steps`, `time`), `result` (`status` `ok`/`outside`/`unclear`/`none`, `ratio`, `ratio_measured`, `confidence`, `slope`, `intercept`, `r2`, `zero_x`, `zero_sigma`, `rel_error`, `slope_consistency`, `extrapolated`, `real_excess_percent_now`, `max_gap`, `unreachable_levels`, `supply_above_extract`, `text`), `report` (above), `result_at`, `applied_at`, `usable`, `can_undo`, `dismissed`, `normal_level`, `monthly`, `auto_apply`, `show_delta_t`. `balance_status.max_gap` is the gap limit in use. Flat fields for Home Assistant: `balance_calibration_state`, `balance_calibration_available`, `balance_calibration_step`, `balance_calibration_steps`, `balance_calibration_remaining_seconds`, `balance_calibration_suggested_ratio`, `balance_calibration_confidence`, `balance_calibration_result_unused`.

The WebUI shows the card under Teknik → Blæsertrin & Luftbalance only while the calibration is available, running, or has a report that is not closed.

### Intake and exhaust sensors (1-Wire roles `intake`, `exhaust`)

Optional DS18B20 sensors in the outdoor-air duct before the unit (`intake`, "Udeluft ind (før veksleren)") and in the exhaust duct after it (`exhaust`, "Afkast (efter veksleren)"), one sensor per role. While healthy (read within 90 s, −40..60 °C, within 6 K of the unit's T1/T4) they stand in for T1/T4 in the calibration, `supply_recovery_percent` and `extract_recovery_percent`; the control itself keeps the unit's T1/T4. Raw values, never corrected. Fields: `intake_onewire_temperature`, `exhaust_onewire_temperature`, `intake_onewire_status`, `exhaust_onewire_status` (`ok`, `not_configured`, `missing`, `stale`, `range`, `disagree`), `recovery_outdoor_temperature` / `recovery_outdoor_source` (`onewire_intake`/`t1`), `recovery_exhaust_temperature` / `recovery_exhaust_source` (`onewire_exhaust`/`t4`).

## Pressure meter indoor/outdoor and controlled overpressure (1.14.0-beta.42)

An optional Sensirion SDP3x or SDP8xx differential pressure sensor on the Pi's I2C bus (`/dev/i2c-1`, override with `DANTHERM_I2C_DEVICE`). The gateway looks for it on 0x21, 0x22, 0x23 and 0x25, starts continuous measurement with averaging (`0x3615`), reads the 9 bytes about once a second in its own thread (CRC-8 0x31/0xFF checked, pressure = raw / the scale factor the sensor sends, temperature = raw / 200) and keeps the last minute. The RS485 control never waits for I2C. Wiring and hoses: [Trykmåler inde/ude](trykmaaler.da.md).

State (`GET /api/controller/state`), all `null` without a fresh value (the last value older than 5 s):

- `house_pressure_pa`: indoor minus outdoor, 1-minute mean in Pa (positive = overpressure; needs 20 values);
- `house_pressure_10s_pa`: the 10-second mean (needs 5 values), used by the controlled overpressure;
- `house_pressure_temperature` (°C, the sensor's own), `house_pressure_age_seconds`, `house_pressure_read_errors`, `house_pressure_inverted`;
- `house_pressure_status`: `ok`, `starting`, `no_driver` (smbus2 missing), `no_bus` (I2C off), `no_access` (the service user is not in the group `i2c`), `not_found`, `lost`; `house_pressure_sensor` (e.g. `SDP8xx på 0x25 (±125 Pa)`); `house_pressure_note`: one plain-Danish line while there is no working meter (shown under Diagnostik), else `null`.

Without a bus, driver or sensor the reader logs one line, looks again every 5 minutes and reports no values, so Home Assistant creates no entities.

Settings (`POST /api/controller/config` or `/command`): `overpressure_enabled` (bool, default `false`), `overpressure_target_pa` (1.0..5.0, default 3.0), `overpressure_max_minutes` (5..180, default 30), `house_pressure_invert` (bool, default `false`; turns the sign of every value when the hoses sit the other way round; admin keys only, not a "control" key).

**Controlled overpressure** (MK1 only): the fireplace pattern the Pi writes every second is register 68 = 0, 76 = 1, 67 = supply percent, 66 = 0. Normally 67 is the supply the unit ran with when the fireplace started (`fireplace_base_supply_percent` in the gateway state). With `overpressure_enabled` and a fresh value the controller moves only that supply percent (hardware action `fireplace_supply`, written at once and then every second in the pattern; `null` = the fireplace's own): it holds `overpressure_target_pa` ± 0.5 Pa on the 10-second mean, waits 30 s between changes and moves at most 2 points (1 point per Pa); after a change that overshot it only turns back when more than 1 Pa off. Above 5 Pa it always goes down, 3 points every 10 s. Limits: the supply of the lowest and the highest fan step (above 5 Pa down to 20 %, never 0, which would be standby). It never raises the supply during the frost lock, the unit's own frost protection or with supply air under 10 °C (and goes back to the fireplace's own supply then). It stands down, and the fireplace runs with its own supply exactly as before, when the fireplace ends, on standby or bonfire, while the HCP4 panel is master, 30 s after the measurement is lost, and after `overpressure_max_minutes` (until the next fireplace). Not offered on an HCH5 MKII (its own fireplace mode). Stopping the fireplace restores the saved pair as always.

State: `overpressure_active`, `overpressure_status` (`off`, `waiting_fireplace`, `waiting_base`, `no_measurement`, `holding`, `raising`, `lowering`, `too_high`, `frost`, `standby`, `bonfire`, `panel`, `max_time`, `unsupported`, `error`), `overpressure_text` (plain Danish), `overpressure_supply_percent`, `overpressure_remaining_seconds`.

## Extract duct sensor (1-Wire role `extract_duct`)

Since 1.14.0-beta.31 a DS18B20 in the extract duct just before the unit can have the 1-Wire role `extract_duct` ("Udsugningskanal"), set in `onewire_roles` like the other roles (only one sensor may have it). Its value is the driver's raw reading: no correction is ever added to a 1-Wire sensor.

### The extract temperature (1.14.0-beta.32)

Since 1.14.0-beta.32 the duct sensor **is** the extract temperature while it is healthy (read within 60 s, 0..45 °C and within 5 K of the unit's raw T3). The gateway chooses where every T3 sample enters, so everything the Pi uses and sends gets the same value: `extract_temp` / `extract_temperature` in `/state.json`, MQTT and the history, the control engine (room-temperature fallback for free cooling, night cooling and the afterheat, the afterheat summer lock, indoor absolute humidity), the heat balance, the supply-side and extract-side recovery, the duct loss, the T2 estimate, the unit's extract RH (`relative_humidity`) and the diagnostics. When it is not healthy everything falls back to the unit's raw T3, visibly (see `extract_air_status` and the alarm `extract_duct_fallback`). After a fault the sensor must read well for 120 s before it is used again, so a sensor on the edge does not flip back and forth.

**Nothing is corrected.** `duct_t3_offset_k` is no longer added to T3 (it is still accepted and stored, but ignored), and the duct sensor never gets an offset. The unit's own T3 stays available as raw data:

| Field | Where | Meaning |
| --- | --- | --- |
| `extract_temp` / `extract_temperature` | `/state.json`, MQTT, history | The extract temperature: the duct sensor while healthy, else the unit's raw T3 |
| `extract_temp_raw` / `extract_temperature_raw` | `/state.json`; `extract_temp_raw` also in `/api/controller/state` and the history | The unit's own T3, never corrected |
| `extract_air_source` | `/state.json` | `onewire_extract_duct` or `t3` |
| `extract_air_status` | `/state.json`, `/api/controller/state` | `ok` (duct sensor in use), `not_configured` (no sensor has the role: plain T3, no warning), or why the Pi falls back to T3: `missing`, `stale`, `range`, `disagree`, `returning` (healthy again, waiting 120 s), `error` |
| `extract_air_fallback` | `/api/controller/state` | `true` when a duct sensor is fitted but the Pi uses T3 (`extract_air_status` not `ok`/`not_configured`) |
| `extract_air_from_duct` | `/state.json`, history | 1 while the duct sensor is used, 0 otherwise |
| `extract_air_temperature` / `extract_air_temperature_source` | `/api/controller/state` | The extract temperature and its source (`onewire_extract_duct` or `t3`). **Home Assistant** should show `extract_air_temperature` as the extract temperature while `extract_air_temperature_source` is `onewire_extract_duct` (like `actual_supply_air_temperature` for the supply air), and otherwise the bus value without any offset; the raw RS485 stream (TCP mirror) only carries the unit's T3 |

The diagnostics alarm `extract_duct_fallback` (warning, after 5 minutes) says that the duct sensor is not used and why. The check that the unit's sensors do not stand still watches the unit's raw T3.

HAC1 (register 182, written by the Pi as bus master) still gets the unit's raw T3: the Pi reads that register back as T3, so anything else would replace `extract_temp_raw`, and the duct sensor would be compared with itself. The unit itself is never given a T3.

The heat balance keeps windows measured with the duct sensor apart from windows measured with the unit's T3 (`t3_source` per window, and `balance_learned.t3_source` / `balance_learned.pending`): the unit's T3 windows carry on until the duct sensor's own windows are confident (8 windows over 2 nights), so the change of sensor neither jumps the duct ratio nor makes it uncertain. A window in which the sensor changes is started again.

### Sensor status and how far T3 is off

| Field | Meaning |
| --- | --- |
| `extract_duct_onewire_temperature` | The duct sensor in °C, raw; `null` without a sensor or a reading older than 60 s |
| `extract_duct_onewire_age_seconds` | Age of its last reading |
| `extract_duct_onewire_status` | `ok`, `none` (no sensor with the role or no reading), `stale`, `range`, `disagree` (more than 5 K from the raw T3) |
| `extract_duct_t3_difference_k` | How far the unit's T3 is off: the median of (duct sensor − raw T3), sampled once a minute during calm running (no bypass, standby, unit frost protection, fireplace or fan change for 15 minutes, both readings within 0.4 K over 10 minutes). `null` until 120 samples (2 hours) or outside −3..3 K. Information only. `duct_t3_offset_suggested_k` is the same value under its beta.31 name |
| `duct_t3_offset_samples` / `duct_t3_offset_samples_needed` | Samples so far (the last 720 are kept, also over restarts) and how many are needed |
| `duct_t3_offset_learning` | `no_sensor`, `no_t3`, `standby`, `bypass`, `frost`, `fireplace`, `fan_change`, `settling`, `unsteady`, `learning`, `ready` |

The beta.31 action `{"duct_t3_offset_use_suggestion": true}` now answers 400, because T3 is no longer corrected (`false` is accepted and does nothing).

## Master rule

The user-facing temporary **OFF** control stops ventilation for a selected duration and then restores the prior operating state; it does not disable RS485 master arbitration. Pi becomes master automatically whenever the RS485 bus is healthy and HCP4 is absent. Any detected HCP4 FC06/FC16 activity immediately pauses Pi writes. During `unknown` arbitration state writes are blocked.

## Fan steps

`fan_step_count` is `4` (default, Dantherm HCP4/HRC 2) or `6` (free table). Posting `{"fan_step_count": 6}` switches at once and moves every stored step choice to the step with the nearest fan gears (nominal step 3 becomes step 4). Since 1.14.0-beta.28 a switch from four to six steps builds `six_step_profiles` from the commissioning, per fan `[L1, L2, ceil((L2+L3)/2), L3, ceil((L3+L4)/2), L4]` with supply clamped to extract; add `"six_step_source": "saved"` to the same patch to use the stored six-step table instead. Switching back to four steps uses `fan_settings`. An existing six-step table is never changed by an update.

With four steps the steps come from `fan_settings`: `{"supply": 46..92, "extract": 46..92, "offset": 10..30, "max_supply": supply..100, "max_extract": extract..100}` (partial objects are merged). Steps 1 and 2 are step 3 minus two and one offsets (at least gear 1); step 4 is the maximum. A `profiles` patch is still accepted for step 3 (commissioning) and step 4 (maximum). Manual step 4 returns to step 3 after four hours (`max_level_remaining_seconds`). With six steps `profiles` sets extract/supply per step as before. `profiles`, `fan_levels` and `max_level` in the state always describe the steps the unit runs.


## Fan commissioning

The house's own step-3 commissioning, which the HCP 4 holds in its two 16-position rotary switches (rear, left = extract, right = supply, printed 46, 49 .. 91) and which is lost when the panel is removed. Measured on one HCP 4 the panel writes the printed value + 1 (knob 73 -> gear 74). Step 4: the higher fan goes to gear 100 and the other keeps the step-3 difference (measured: knobs 85/73, offset 30 -> 14/26, 44/56, 74/86, 88/100 supply/extract). The state (also with `?compact=1`) carries `fan_commissioning`:

| Field | Meaning |
| --- | --- |
| `status` | `"pending"` (the WebUI guide asks on every load) or `"done"` |
| `pending` | `true` while `status` is `"pending"` |
| `source` | `"hcp4_bus"`, `"manual"`, `"confirmed_current"` or `null` |
| `supply_gear`, `extract_gear`, `offset` | What was saved (step 3 gear per fan, offset), `null` while pending |
| `at` | Epoch seconds of the save, `null` while pending |
| `text` | Plain Danish status line |
| `captured` | Steps fetched from the HCP 4 and not yet saved: `{"step3": {"supply", "extract", "at"}, "step2": …, "step1": …, "step4": …}` (memory only) |
| `derived_offset` | Offset from captured steps 2/1 against step 3, or `null` |
| `warnings` | Plain Danish warnings (steps disagree, offset outside 10..30, supply above extract, step 4 below step 3) |
| `bus` | Newest supply/extract gear a foreign master (HCP 4/HRC 2) wrote to registers 67/66 and its age: `{"supply", "supply_age", "extract", "extract_age", "stable_seconds", "previous"}`. `stable_seconds` is how long the pair has been unchanged, `previous` the pair before the last change (`{"supply", "extract"}` or `null`) |
| `capture_max_age_seconds` | How fresh a write must be to be fetched (180) |
| `capture_stable_seconds` | How long a pair must be unchanged before it is fetched (15) |
| `settle_seconds_left` | Seconds until the current pair may be fetched (0 = now). 45 s instead of 15 s when the last change was a soft-ramp step (both fans moved 10 the same way) |

New installations start `"pending"`. On update, a file without the record is marked `"done"` with source `"confirmed_current"` when `fan_settings` differ from the factory values (64/64, offset 25, step 4 = 100/100) or `fan_step_count` is 6; otherwise it is `"pending"`.

Actions on `POST /api/controller/config` (admin/technician only):

- `{"fan_commissioning_capture": "step3"}` takes the newest HCP 4 pair as step 3 (each fan 46..92) when it was written within 180 s and has been unchanged for 15 s (45 s after a soft-ramp step); the HCP 4 ramps 10 gear about every 30 s, so a pair from the middle of a ramp is not taken. `"step2"` / `"step1"` / `"step4"` capture those steps (the offset is derived from step 3 − step 2, checked against step 1; a captured step 4 is saved as it is); `"clear"` forgets the captures. Without a fresh HCP 4 write, or before the pair has settled, the answer is 400 with a plain Danish text (e.g. "Vent ca. 6 sekunder mere, og tryk Hent igen.").
- `{"fan_commissioning_save": {"source": "hcp4_bus"}}` saves the captured step 3 (values in the request are ignored) with `offset` from the request, else the derived offset, else 25. Step 4 is the captured step 4 when there is one (each fan from step 3 up to 100), else the rule above. Writes `fan_settings` and marks the record done.
- `{"fan_commissioning_save": {"source": "manual", "supply": 46..92, "extract": 46..92, "offset": 10..30}}` (offset optional, default 25) saves typed-in gear values. Step 4 follows the rule above (`max_supply`/`max_extract` are set accordingly).
- `{"fan_commissioning_save": {"source": "manual", "input": "knobs", "supply_knob": 73, "extract_knob": 85, "offset": 30}}` saves the numbers read at the rotary switches; each must be one of 46, 49 .. 91 and becomes gear value + 1 (here 74/86, steps 14/26, 44/56, 74/86, 88/100). `"input"` is `"gears"` (default) or `"knobs"`.
- `{"fan_commissioning_save": {"source": "confirmed_current"}}` keeps the current `fan_settings` and marks the record done.
- `"rebuild_six": true` in a `hcp4_bus` or `manual` save rebuilds `six_step_profiles` from the new values while six steps are active (default `false`: the six-step table is left as it is).

Supply above extract is refused by the normal step validation. `fan_commissioning.knob_to_gear(side, value)` returns `value + 1` for the 16 printed values and refuses anything else (measured on one HCP 4). The six-step table built from the commissioning uses the same step 4 (`max_supply`/`max_extract`) as its step 6.
