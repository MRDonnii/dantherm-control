# HCH5 Control

**Modern local ventilation control for Dantherm HCH5 MK1 / HAC1 — with a live WebUI and Home Assistant integration.**

HCH5 Control turns a Raspberry Pi and a USB-RS485 adapter into a local controller for older HCH5 installations. The Pi reads the unit, runs the ventilation logic itself and shows everything in a responsive WebUI. Home Assistant is optional: it can follow along, send room sensors into Smart Auto and show the unit on a dashboard — but the Pi keeps running on its own when Home Assistant is offline.

> **Unofficial community project.** HCH5 Control is not developed, approved, certified or supported by Dantherm Group. Installation changes the control path of the ventilation system and is performed entirely at your own risk. Keep the original HCP4 controller so the installation can be returned to its original configuration.

![Dantherm Control Studio v3 overview in dark theme](docs/images/studio-v3/overview-dark.png)

*Screenshots show Dantherm Control Studio v3 with example values, not measurements from a real installation.*

**Why this matters:** HCH5 Control gives an older HCH5 a local, understandable controller: see why a fan level was chosen, adapt ventilation to rooms and routines, document air balancing, and receive actionable fault information. The Raspberry Pi continues controlling locally if Home Assistant or the internet is unavailable. [Explore the complete feature list](docs/FEATURES.md).

**Danish step-by-step guide for new users:** [Kom godt i gang](docs/kom-godt-i-gang.da.md)

## Contents

- [What you get](#what-you-get)
- [Complete feature list](docs/FEATURES.md)
- [Modbus register list (Danish)](docs/REGISTERS.md)
- [How the pieces fit together](#how-the-pieces-fit-together)
- [Hardware](#hardware)
- [HCH5 MKII (beta)](#hch5-mkii-beta)
- [Quick start](#quick-start)
- [Before you disconnect the HCP 4: read the commissioning](#before-you-disconnect-the-hcp-4-read-the-commissioning)
- [A tour of the WebUI](#a-tour-of-the-webui)
- [Bringing Home Assistant into the control](#bringing-home-assistant-into-the-control)
- [Energy and kr values](#energy-and-kr-values)
- [Updating](#updating)
- [Safety model](#safety-model)
- [Troubleshooting](#troubleshooting)
- [Development](#development)

## What you get

- **Dantherm Control Studio v3 (Light, Dark & Mobile):** Fast WebUI served via a single `/api/live` ETag endpoint, organized into 6 clear main views (*Overblik*, *Historik*, *Ugeplan*, *Indstillinger*, *Teknik & Styring*, *System & Adgang*) with sub-tabs and a 6-button mobile dock.
- **Interactive mechanical unit cutaway & 24h pop-up charts:** Live cross-flow exchanger animation with F7/G4 filters, counter-rotating scroll fans, condensate drain, bypass damper, HAC 1 0–10 V copper coil, and 1-Wire water loop (plus a dedicated 2-card layout on mobile). Click any measurement pill to open an interactive `6h / 24h / 7d / 30d` chart pop-up.
- **Control that explains itself:** Local Auto, room-aware Smart Auto and Manual; six fan levels; dynamic winter dry-air protection with gradual CO₂ step release (`dry_release_steps_enabled`); live decision and reason on the overview.
- **Smart afterheat control (MPC / PID / TPI):** Selectable regulator algorithms (including predictive MPC), learned coil step model, 1h/24h/7d performance comparison and 72h/168h step-scale analysis.
- **Filter & heat-recovery trend guard:** Load-based filter saturation (`0–100 %` from power/RPM with scaled clean-filter reference under air balancing) alongside 7-day vs 30-day heat-recovery trend monitoring.
- **Automation for real routines:** Visual week planner, timed holidays, night mode, shower drying, Quick Boost, free cooling, fireplace mode and temporary Standby/OFF.
- **Airflow you can commission:** Room-by-room BR18 design and measured airflow, valve settings, and printable/saved balancing reports on the Pi.
- **Complete service & ownership:** 7-day health reports, alarm history, safe diagnostics, separate administrator/technician/user accounts, SMTP fault notifications, API keys, Kontrolrum SSO, Stable/Beta updates with rollback backups, and optional Home Assistant integration.

The [complete feature list](docs/FEATURES.md) covers every controller area, required sensors and measurement limits.

## How the pieces fit together

```text
                    ┌──────────────── Raspberry Pi ────────────────┐
HCH5 / HAC1 ──RS485─┤ HCH5 Control: gateway + controller + WebUI   │── WebUI  http://PI:8080
                    │   ├─ raw data mirror (read-only)   TCP 4196  │── Home Assistant integration (data)
                    │   └─ controller API (token)        TCP 8080  │── Home Assistant integration (control, rooms, energy)
                    └──────────────────────────────────────────────┘
```

- The **Pi is the source of truth.** Modes, levels, schedules, rooms and setpoints live on the Pi and are shown both in the WebUI and in Home Assistant.
- **Home Assistant never writes Modbus.** It sends *intent* (mode, level, setpoint) and *observations* (room CO₂/humidity/temperature, optional weather, power, energy, prices) to the controller API. The Pi decides and performs only verified RS485 writes.
- Everything Home Assistant sends is **leased**: if Home Assistant stops, its room data expires and the Pi falls back to Local Auto.

## Weather that can inform control

The WebUI top bar displays **T1 measured by the HCH5**, so the outdoor temperature does not depend on a browser location lookup or a forecast model. Optionally, select a Home Assistant `weather.*` entity under **HCH5 Control → Configure → Sensors sent to the controller**. Its current condition appears beside T1, and the detail panel names the source and shows its temperature and humidity. A weather entity such as [Met.no](https://www.home-assistant.io/integrations/met) can provide those attributes without a separate browser API key.

To let weather humidity inform ventilation, also enable humidity smart control and select **Vejr fra Home Assistant (med T1-kontrol)** as *Udeluftens fugt* in the Pi's moisture settings. The controller derives relative humidity at measured T1 from the weather entity's dew point, or from its temperature and humidity. It ignores unavailable data, data older than two hours in HA, a stopped HA feed, stale T1, and weather temperatures more than 6 °C from T1. In those cases the normal local humidity rule continues. This option does not use a forecast to set the fan level directly.

## Hardware

- Dantherm HCH5 MK1 with or without a HAC1 afterheat controller (see [Units without a HAC1](#units-without-a-hac1)), or an **HCH5 MKII** (beta, see [HCH5 MKII](#hch5-mkii-beta));
- Raspberry Pi 2B or newer with Raspberry Pi OS Bookworm, Debian 12 or Ubuntu 22.04/24.04;
- a Linux-supported USB-RS485 adapter (preferably galvanically isolated), bus settings `19200 8E1`;
- optional DS18B20 1-Wire sensors on the Pi's GPIO4 (T2, afterheat water, loft);
- optional (beta, off by default): a Sensirion SDP3x/SDP8xx pressure meter indoor/outdoor on the Pi's I2C pins, for the house pressure and a controlled overpressure while the fireplace mode runs (see [Trykmåler inde/ude](docs/trykmaaler.da.md));
- optional power meter on the unit's supply (for example a Shelly) in Home Assistant;
- optional (beta, off by default): a Shelly Dimmer 0/1-10V PM Gen3 and a changeover relay, so the Pi drives the afterheat valve steplessly (see [Stepless afterheat valve](#stepless-afterheat-valve-through-a-shelly-beta)).

Turn off the ventilation unit and the adapter before changing RS485 wiring. Connect A to A and B to B, do not add termination blindly and never use an M-Bus adapter. The Danish page [Tilslutning af RS485](docs/rs485-tilslutning.da.md) has the full wiring and mounting guide. On an HCH5 MK1 the bus is the green 6-pole terminal on the outside of the cabinet (`12V 0V ⏚ D+ D- T`): A goes into `D+`, B into `D-`, see the [wiring illustration](docs/rs485-terminal.svg).

For **active control**, disconnect the original HCP4 from the RS485 control path so the Pi can become master. If an HCP4 is connected and writes to the bus, the Pi yields immediately and blocks its own writes.

## Units without a HAC1

Not every HCH5 has the HAC1 afterheat controller (Modbus slave `0x40`). Without it there is no afterheat coil, no T2AH or coil frost sensor and no valve level, and usually no 1-Wire water sensors or Shelly valve. HCH5 Control finds this out by itself (1.14.0-beta.29):

- **Auto (default):** a HAC1 that has answered once on this installation is remembered as installed. If it later stops answering it is shown as a **fault** (alarm `hac1_lost`), never hidden. If it has never answered during 10 minutes of a healthy bus, the installation is treated as having no afterheat. That decision is saved, so a restart does not search again, and slave `0x40` is then only probed once every 10 minutes (one try, kept out of the bus statistics), so a HAC1 fitted later is found by itself.
- **Override:** under **Indstillinger → Anlæggets udstyr** an installer can choose *Find selv* (auto), *Ja* or *Nej* (setting `afterheat_installed`: `auto`/`yes`/`no`). With *Nej* slave `0x40` is never polled.
- **Without afterheat** the gateway does not poll or write the HAC1 (no T1..T5 block, no setpoint, no T2 feed), and the controller runs no afterheat control, model, Shelly valve or frost lock and raises no afterheat or coil-frost alarms. Fans, bypass, filter, Smart Auto, free cooling and the unit's own frost reduction work as before; room temperature falls back to the comfort rooms, Home Assistant or T3, never the HAC1.
- **The WebUI** hides the afterheat thermostat, valve gauge, model line, the HAC1 part of the plant view, afterheat history, the *Eftervarmens styring* tab and the afterheat settings. 1-Wire water sensors and the Shelly valve are only hidden when they were never set up.
- The profile is in the state as `hw_afterheat`, `hw_hac1`, `hw_water_sensors`, `hw_afterheat_valve`, each with a Danish `*_text`, and `hw_profile_text` (see [docs/CONTROLLER_API.md](docs/CONTROLLER_API.md#hardware-profile)).

## HCH5 MKII (beta)

An HCH5 MKII has its own controller and a Modbus interface (the Dantherm Residential register map, the same as the HCV/RCV units and Pluggit iFlow). HCH5 Control can run on top of it: Local Auto, Smart Auto with rooms, the week planner, holidays, quick boost, bathroom drying and the WebUI work as on an MK1. The Pi does not listen to a bus; it polls the unit and sends it commands:

| HCH5 Control asks for | The MKII does |
|---|---|
| a fan step (four or six steps) | its own step 1–4 (six steps are spread over the four) |
| OFF | step 0 |
| fireplace | its own fireplace mode |
| bypass open / auto | manual bypass on / off (the unit's own bypass logic otherwise) |
| afterheat setpoint | not available over Modbus – the afterheat card is hidden |

Add a `unit` block to `/etc/dantherm-passivelink-webui/config.yaml`:

```yaml
unit:
  generation: mk2
  transport: rtu      # the Pi's USB-RS485 adapter (uses the serial: settings), or tcp
  unit_id: 1          # the unit's Modbus address
  # host: 192.168.1.50  # transport: tcp
  # port: 502
  proxy_port: 5020    # optional: read-only Modbus TCP for Home Assistant
```

Set `serial:` baudrate and parity to the unit's Modbus settings. With `proxy_port`, add the Home Assistant integration as **HCH5 MKII – Modbus TCP** pointing at the Pi and that port for the readings, and enable the controller API for the controls. An MKII on the network can also be added to Home Assistant directly (no Pi): you then get its readings and its own controls (operation mode, step, bypass, filter and alarm reset).

MKII support is tested against a simulator of the register map, not yet on a real MKII. Please report how it works on yours.

## Quick start

1. **Find the adapter's stable path** on the Pi:

   ```bash
   ls -l /dev/serial/by-id/
   ```

2. **Install** (replace the adapter path; omit `--enable-onewire` without DS18B20 sensors):

   ```bash
   curl -fsSL https://raw.githubusercontent.com/MRDonnii/dantherm-control/main/install.sh \
     | sudo bash -s -- \
         --device /dev/serial/by-id/usb-YOUR_ADAPTER \
         --enable-onewire
   ```

   This installs the latest stable release. Add `--beta` to install the newest beta instead. Re-running the command on an existing installation updates it and keeps login, tokens and settings.

3. **Open** `http://RASPBERRY-PI-IP:8080/` and create the owner account. There is no default password.

   <img src="docs/images/1.3.3/first-user-setup.png" alt="First-user setup" width="300">

4. **Check the bus:** the overview should show *Bus: Sund* and live temperatures within a few seconds.
5. **Choose a mode** under *Drift og styring* and adjust the house and air-quality settings under **Indstillinger**.
6. **Give the Pi the house's own fan values** with the guide that opens by itself, see [below](#before-you-disconnect-the-hcp-4-read-the-commissioning).
7. Optional: [connect Home Assistant](#bringing-home-assistant-into-the-control).

## Before you disconnect the HCP 4: read the commissioning

The installer commissions an HCH 5 with two 16-position rotary switches on the rear of the HCP 4 panel: the left one (label "Exhaust / Udblæsning") is the extract fan, the right one ("Supply / Indblæsning") the supply fan, printed 46, 49 … 91. They set **step 3 only** (nominal airflow), each fan on its own. Measured on one HCP 4, the panel sends the printed value + 1 (knob 73 → gear 74). Steps 2 and 1 are step 3 minus one and two offsets; the offset is 25 from the factory, is not on the HCP 4 and can only be changed with an HRC 2 remote (10–30). On step 4 the higher fan runs at gear 100 and the other keeps the step-3 difference (measured with knobs 85/73 and offset 30: 14/26, 44/56, 74/86, 88/100 supply/extract). Supply airflow must never exceed extract airflow.

That commissioning lives in the HCP 4. Once the panel is removed the Pi only knows the factory values (step 3 = 64/64, steps 14/39/64/100), which rarely fit a house. So the WebUI asks for the house's own values:

- The guide **Husets indregulering** opens the first time Dantherm Control is opened after installation and again on every load until the values are saved (or the owner keeps the current ones). *Jeg skriver tallene ind senere* hides it for the rest of the browser session. *Indstillinger → Indregulering* shows the status and reopens the guide.
- **A. Read the knobs:** pick the number each switch's arrow points at (a drawing of the rear turns with your choice), and the offset if an HRC 2 changed it. The guide shows the four steps before saving. Gear values from an installer's report (46–92) can be typed instead.
- **B. Connect the HCP 4 temporarily while the Pi runs:** the Pi reads the values from the bus. With a plugged HCP 4 this is done while everything runs (the HCP 4 takes over, the Pi yields and takes over again when it is unplugged). Only loose wires in the screw terminal need the unit switched off. The HCP 4 has one button that cycles the steps (lamps show which) and ramps softly (10 gear about every 30 s): press until the step-3 lamp lights, wait 15 seconds and press *Hent*; the Pi only takes a pair that has settled. Optionally fetch steps 2, 1 and 4 the same way (offset from step 3 − step 2, a fetched step 4 is used as it is), save, disconnect the HCP 4 again and watch the guide show that the Pi controls the unit again.
- Switching from four to six steps builds the six-step table from the commissioning (the four points kept exactly, one step added between steps 2 and 3 and one between 3 and 4, so nominal becomes step 4); the table is shown before saving and a stored table can be chosen instead. Saving new values while six steps run asks whether to rebuild the six steps (default no). An update never changes a six-step table in use.
- Installations that already had tuned values (anything other than the factory values) or run the six-step table are marked done on update and are not asked.

Step-by-step guide with pictures (Danish): [docs/hcp4-indregulering.da.md](docs/hcp4-indregulering.da.md). API fields and actions: [docs/CONTROLLER_API.md](docs/CONTROLLER_API.md#fan-commissioning).

## A tour of the WebUI

### Overblik (Dark, Light & Mobile)

The overview shows the HCH 5 MK1 + HAC 1 + 1-Wire system as a detailed mechanical cutaway: outdoor air (T1) through the F7 filter diagonally across the counter-flow exchanger to the supply scroll fan and HAC 1 afterheat coil (T2 → T2AH), while extract air (T3) passes the G4 filter diagonally to the extract scroll fan and exhaust (T4). Next to it are the direct ventilation & afterheat controls, quick modes and room comfort rings.

![Studio v3 Overview in light theme](docs/images/studio-v3/overview-light.png)

Click any temperature, recovery or fan pill in the drawing to open a centered `6h / 24h / 7d / 30d` pop-up chart with min/avg/max statistics and comparison lines:

![Clickable 24h sensor chart pop-up](docs/images/studio-v3/chart-popup-dark.png)

On mobile screens (`<= 720px`), the unit cutaway automatically splits into two large, touch-friendly cards (**HCH 5 MK1 Veksler** and **HAC 1 Eftervarme & Vandkreds**):

<p>
  <img src="docs/images/studio-v3/mobile-dark.png" alt="Two-card mobile view in Studio v3" width="320">
</p>

### Historik

Temperatures, afterheat water, fans, CO₂, heat recovery and decision timeline over 1 hour to 30 days.

![History view in Studio v3](docs/images/studio-v3/history-dark.png)

### Indstillinger (`Komfort & Luft`, `Rum & Følere`, `Indregulering`, `Konto, Brugere & E-mail`)

Every setting is grouped into four clean tabs: daily comfort & winter dry-air protection, full Home Assistant room/sensor mapping, 4-step BR18 air balancing with saved PDF/Pi reports, and user accounts, roles & SMTP mail alerts.

![Settings view in light theme](docs/images/studio-v3/settings-light.png)

### Teknik & Styring (`Eftervarmens styring`, `Controller & Hardware`, `Diagnostik & Alarmer`)

Dedicated technician workspace for afterheat regulator selection (MPC, simple MPC, PID, TPI, power) with 72h/168h step-scale analysis, frost lock, fan step calibration, live system tests, alarm history and diagnostic report downloads.

### Stepless afterheat valve through a Shelly (beta)

Under **Controller & Hardware → Ventilstyring med Shelly** the Pi can drive the afterheat valve itself, in 0.1 % steps, through a Shelly Dimmer 0/1-10V PM Gen3 whose output pulls a changeover relay. With the Shelly off the relay drops and HAC1 drives the valve exactly as before. It ships off (`afterheat_actuator: hac1`) and only works with Pi control of the afterheat.

- The supply air is kept at the target without dips, and never above 30 °C.
- HAC1 takes over by itself when the Shelly does not answer or obey, the relay does not pull (coil power under `afterheat_shelly_relay_min_w`, 0.8 W by default), readings are old, the frost sensor or the air after the coil is cold, cooling is on, the Pi is not master, or the Pi stops. If the Pi dies, the Shelly's own off-timer turns it off.
- While the Shelly drives, HAC1 always holds a sensible setpoint near the Shelly's opening, so a takeover lands softly.
- Optional Bluetooth reserve (`afterheat_shelly_ble`): when WiFi fails, the same call goes over Bluetooth. Setup is in the [Danish installation guide](docs/installation.da.md).
- The valve opening is shown with one decimal in the WebUI and history, and `actual_afterheat_valve_percent` carries it to Home Assistant. Settings and state fields: [CONTROLLER_API.md](docs/CONTROLLER_API.md#afterheat-valve-through-a-shelly-beta-off-by-default).

### Ugeplan

A 24-hour timeline for each weekday. Click to add a period, drag to move or resize it, and set its level. A *Grundtrin* period replaces the base level (CO₂ and humidity can still lift it); a *Mindst* period is a floor. Periods can run past midnight, be copied to weekdays or the weekend, and start from templates. The same page plans holidays with a start and end date.

### System & Adgang (`Sundhed & Ugerapport`, `Opdateringer`, `Home Assistant & API`, `Pi, Services & Genstart`)

Monitors filter saturation, 7-day/30-day heat-recovery trend, weekly health metrics, Stable/Beta updates with before/after comparisons, API keys, Kontrolrum SSO, and Raspberry Pi service status/restarts.

![System and health view in Studio v3](docs/images/studio-v3/system-dark.png)

### Alarm history and PM2.5

*Historik* logs every alarm when it starts and clears. Smart Auto can optionally use PM2.5 from Home Assistant room sensors (for example IKEA sensors that also report CO₂); it only raises the level and each room can be left out.

### Users, technicians and mail

The first account created on `/setup` is the **administrator**. Under *Indstillinger → Brugere* the administrator can add more logins, each with a role:

| Role | Can do |
| --- | --- |
| **Administrator** | Everything, including users, mail and whether login is required. |
| **Tekniker** | Everything technical: advanced settings, sensors, Teknik, System, Diagnostik, sniffer, updates, restart/reboot and mail. Cannot manage users. |
| **Bruger** | Daily use: mode, level, Quick Boost, bypass, free cooling, fireplace and afterheat, plus history. |

A technician account can be given an expiry date, so access ends by itself after a service visit. Role changes, disabling and deletion take effect immediately, including for sessions that are already open. The server enforces every rule; the WebUI only hides what a role cannot use. Existing single-owner installations keep working and the owner becomes the administrator.

Under *Indstillinger → Mail* an administrator or technician can set up an SMTP server (presets for Gmail, Outlook.com, Microsoft 365, iCloud and one.com) and send a test mail. When mail is on:

- **Fault notifications** are sent to the listed recipients for the same alarms as the Diagnostik page (no RS485 connection, frost risk, low heat recovery, bypass not closing, afterheat without effect, missing 1-Wire sensor, clogged filter) and when the HCP4 panel takes over. You choose the minimum severity, whether to repeat a mail while an alarm stays active, and whether to mail when it clears.
- **Password reset:** the login page shows *Glemt adgangskode?*. Users with an e-mail on their account receive a single-use link that is valid for 30 minutes. The administrator can also send a reset link from the user list.

The SMTP password is stored only on the Pi (`/var/lib/dantherm-hch5-ha/webui-mail.json`, mode 0600) and is never sent back to the browser.

### System and Opdateringer

*System* shows the Pi's CPU, temperature, memory, disk, services and network, power profile and Wi-Fi setup. *Opdateringer* installs new versions and links straight to the Home Assistant integration and dashboard card in HACS.

## Bringing Home Assistant into the control

Three parts work together. The first is enough to see the unit in Home Assistant; the second lets Home Assistant take part in the control; the third is the dashboard.

### 1. Install the integration and read data

[![Open the integration in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MRDonnii&repository=dantherm-control-ha&category=integration)

1. Install **Dantherm HCH5 Control** from HACS and restart Home Assistant.
2. **Settings → Devices & services → Add integration → Dantherm HCH5 Control.**
3. Choose **RS485 over TCP**, enter the Pi's IP address and port **4196**.

Home Assistant now has temperatures, fans, CO₂, humidity, bypass, filter and alarms. This data path is read-only.

### 2. Connect the controller API

1. Make an API key: in the WebUI open **Opsætning → Adgang for programmer** (administrator) and choose **Ny API-nøgle**, give it the name *Home Assistant* and the scope **Læse og styre**. The key is shown once; copy it straight into Home Assistant. The controller address is on **Home Assistant → Forbindelse fra Home Assistant**.

   Keys are stored only as a SHA-256 hash, so a lost key cannot be shown again: make a new one and delete the old. A key made before 1.9.0 was moved in as *Home Assistant* and keeps working unchanged. Keep keys secret: store them only in Home Assistant, never in dashboard YAML or Git.
2. In Home Assistant open the integration → **Configure**, keep **Connect to the Raspberry Pi controller API** on and continue.
3. Enter the Pi's address, port **8080** and the API key. Optional fields in the same step:
   - **Use Home Assistant sensors in Smart Auto** — turn on to send room sensors;
   - **Power meter on the unit** — live W, used for SFP and the filter power check;
   - **Unit energy today**, **Electricity price**, **Heat price** — see [Energy and kr values](#energy-and-kr-values).
4. **Gem integrationsindstillinger** in the menu that follows. Home Assistant now sends all its areas with temperature, humidity, CO₂ and PM2.5 sensors to the Pi.
   Rooms and every ventilation setting are set up in one place, the WebUI: **Opsætning → Rum** (press **Tilføj alle rum fra HA**, check the types – a garage becomes *Ikke ventileret* – and save) and **Opsætning → Indstillinger** for mode limits, steps, humidity/CO₂, afterheat, night and free cooling. Rooms set up in older versions of the integration are moved to the Pi once.
5. Set the mode to **Smart Auto** (in the WebUI or Home Assistant).

The Pi now combines its own CO₂/humidity with the Home Assistant rooms and ventilates for the worst relevant room. Rooms named with *bad*, *bath* or *brus* get the bathroom humidity policy. Rooms with *use for control* off are shown but do not steer. The **Home Assistant** page in the WebUI shows each room's values and whether the input is fresh:

![Home Assistant page in the WebUI](docs/images/1.3.3/home-assistant.png)

If Home Assistant stops, the room data expires after the configured validity (default 180 s) and the Pi continues in Local Auto. Changes made in the WebUI appear in Home Assistant on the next poll, and vice versa.

### 3. Add the dashboard card

[![Open Smart Home Cards in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MRDonnii&repository=ha-smart-home-cards&category=plugin)

Install **Smart Home Cards** from HACS and add the **HCH5 Live Card** (`custom:ha-hch5-live-card`). It shows the same drawing, controls, afterheat thermostat and energy tiles as the WebUI. The entity options are listed in the [card's README](https://github.com/MRDonnii/ha-smart-home-cards/tree/main/src/cards/ha-hch5-live-card).

## Energy and kr values

| Figure | Source | Measured or estimated |
| --- | --- | --- |
| Electricity today | A daily **Utility Meter** in Home Assistant on the unit's kWh meter, sent via the integration | Measured |
| Electricity today (fallback) | The Pi integrates the live power in W while it is online | Estimated |
| Afterheat today | Airflow × air heat capacity × temperature rise over the coil | Estimated |
| Recovered heat today | The same, over the heat exchanger | Estimated |
| kr | kWh × the current electricity or heat price from Home Assistant | Approximate |

Recovered heat × heat price is a **theoretical** value of reused heat, not a saving on the bill. Afterheat is air-side: without a water-flow meter it is not the district-heating consumption. Prices must be in kr/kWh; øre/kWh and DKK/MWh sensors are converted by the integration. The [Danish energy guide](docs/energy-and-ha.da.md) explains the setup, including an optional YAML alternative for other systems.

## Updating

Open **Opdateringer** in the WebUI.

- **Stable** is the default channel; enable **Brug beta-kanal** only for prerelease features.
- **Søg efter opdatering** compares the installed version with the channel; **Installer opdatering** backs up, replaces program files, restarts and runs a live health check.
- Settings in `/etc/dantherm-passivelink-webui/` and controller state in `/var/lib/dantherm-hch5-ha/` are kept.
- The Home Assistant integration and card are updated in HACS; the page links to both.

## Safety model

1. HCP4 has priority whenever foreign control writes are observed.
2. `UNKNOWN` or an unhealthy bus means **zero Pi control writes**.
3. Only the central controller boundary transmits, and only physically verified frames.
4. Home Assistant sends intent and observations over an authenticated API; it never writes Modbus.
5. Data from Home Assistant is leased and expires; the Pi falls back to Local Auto.
6. Fireplace mode prevents automatic bypass requests.
7. Updates keep configuration and create rollback backups.
8. The optional Shelly valve actuator always fails back to HAC1: any fault turns the Shelly off, and its own off-timer does so if the Pi dies.

This software cannot make an altered HVAC installation risk-free. Check frost protection, afterheat, airflow and bypass on the actual installation after changes. If behaviour is unexpected, stop the Pi controller and restore the original HCP4.

The verified bypass request is FC06 to slave `0x01`, register `0x0044` (68): `0x0000` = AUTO, `0x00FF` = ON. The physical bypass readback is separate and drives the drawing; AUTO can coexist with an open bypass when the HCH5 itself calls for it.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| *Bus* not healthy, no temperatures | `19200 8E1`, A/B swapped (power off, swap only A/B), correct `/dev/serial/by-id/...` path, no other process on the port |
| Pi never becomes master | HCP4 still connected and writing (see **Teknik → Master-arbitrering**) |
| Smart inputs *stale* | Home Assistant controller API not configured, wrong or deleted API key (see *Sidst afvist* under **Adgang for programmer**), or room sensors unavailable |
| Energy tiles show `—` | No power meter/energy sensor selected in the integration, or price sensors not in kr/kWh |
| WebUI unreachable | `systemctl status dantherm-webui-gateway.service dantherm-webui-admin.service` and `ss -ltn | grep -E ':(4196|8080) '` |

**Diagnostik → Download rapport** creates a single text file with state, service logs and Pi health; secrets are masked, but review it before sharing because it contains local host names and addresses.

## Development

```bash
python3 -m py_compile gateway/*.py
pytest -q
cd frontend-v3 && npm run typecheck && npm run build
bash -n install.sh install-hch5-control.sh update.sh uninstall.sh
```

## Credits

The HCH5 MKII register map follows [Tvalley71/dantherm](https://github.com/Tvalley71/dantherm) (Apache License 2.0); see [NOTICE](NOTICE).

## License

MIT — see [LICENSE](LICENSE).
