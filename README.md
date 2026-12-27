# Rusclimate (Hommyn) for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)
[![Validate](https://github.com/he110/ha-rusclimate/actions/workflows/validate.yaml/badge.svg)](https://github.com/he110/ha-rusclimate/actions/workflows/validate.yaml)
[![Tests](https://github.com/he110/ha-rusclimate/actions/workflows/tests.yaml/badge.svg)](https://github.com/he110/ha-rusclimate/actions/workflows/tests.yaml)
[![Release](https://img.shields.io/github/v/release/he110/ha-rusclimate)](https://github.com/he110/ha-rusclimate/releases)

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=he110&repository=ha-rusclimate&category=integration)
[![Open your Home Assistant instance and start setting up Rusclimate.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=rusclimate)

Control Rusclimate devices managed by the **Hommyn** app (Ballu, Electrolux and others sold by
Rusclimate) directly from Home Assistant: over your **local network**, through the **vendor cloud**,
or both with automatic fallback.

Supported devices:

- **Ballu ONEAIR ASP-100 / Electrolux EASP-100** breezer (Hommyn device type 69) — local and cloud.
- **Ballu ONEAIR ASP-200S** breezer (Hommyn device type 59) — local and cloud, see
  [Entities (ASP-200S)](#entities-asp-200s).

[Русская версия](README.ru.md)

## Features

- **Two channels, one device.** Local UDP (the same encrypted protocol the app uses on your Wi-Fi)
  and the vendor's MQTT cloud. Both deliver changes within a fraction of a second.
- **Connection mode per device:**
  - **Auto** (default) — local first; if the local session drops, commands and state switch to the
    cloud at once and come back when the local channel recovers. If the device does not confirm a
    change within 3 seconds, the integration tries the other channel once if available.
  - **Local only** — never talks to the cloud; works without internet.
  - **Cloud only** — for devices on another network.
- Some breezers briefly ignore power or preset commands after a power change. In all connection
  modes, the integration retries an unconfirmed mode change every 5 seconds for up to a minute.
  A mode change reported by the device or a new mode or speed command stops these retries.
- The Hommyn app keeps working alongside Home Assistant.
- Devices on your network are discovered automatically.
- If a device has not been reachable over the local network for 30 minutes, a warning appears in
  **Settings → Repairs** and clears itself once the local connection is back.

## Entities (ASP-100)

| Entity | What it does |
|---|---|
| Climate | On/off, presets (manual, night, turbo, ventilation; auto only when a CO₂ sensor is fitted), fan speed 1–7, heater set point 5–25 °C. The read-only `current_fan_speed` attribute also shows 8 in turbo. Switching on restores the last mode, like the app. |
| Supply air temperature | Air temperature after the heater |
| CO₂ | Only available when the optional sensor is fitted |
| Filter | Remaining filter resource, % |
| Turbo ends | When the 15-minute turbo run finishes |
| Sound | Built-in ambient sounds: rain, sea, forest, birds, fireplace |
| Button sound, Backlight auto-off | Device settings |
| Problem | On when the device reports an error code |
| Connection | Which channel carries the device now: local, cloud or offline (diagnostic) |
| Signal strength | Wi-Fi RSSI (diagnostic, disabled by default) |

## Entities (ASP-200S)

The same climate, supply air temperature, CO₂, filter, turbo, button sound, backlight, problem,
connection and signal entities as the ASP-100, with these differences:

| Entity | What it does |
|---|---|
| Climate | Fan speed 1–8. The read-only `current_fan_speed` attribute also shows 9 in turbo and auto. Setting a speed in auto switches the device to manual. |
| PM2.5 | Particulate matter, µg/m³ |
| Pre-filter | Remaining pre-filter resource, % (the main filter is **Filter**) |
| Ionizer, UV lamp | Air purification switches |
| Damper | On = open (the device's own flag is the inverse); available **in manual mode only** — in the other modes the device drives the damper itself and ignores the command |
| Damper position | Open / closed (recirculation), in **every** mode — including the ones where the device drives the damper |
| Reset filter, Reset pre-filter | Reset the wear counter after a filter change. Available only when the device is online in the cloud (Auto or Cloud mode). |

There is no Sound select: the ambient sounds are not verified on this model.

**Upgrading from 0.2.0:** On both models, `fan_mode` reports a speed only in manual mode. This keeps
Home Assistant from overriding a preset when restoring a scene. If an automation reads the speed in
other modes, use `current_fan_speed` (a number) instead of `fan_mode` (a string).

## Requirements

- Home Assistant 2026.9 or newer.
- For the local channel: Home Assistant and the device on the same network segment (mDNS must reach
  Home Assistant).

## Installation

HACS → ⋮ → Custom repositories → add this repository as an *Integration* → install
**Rusclimate (Hommyn)** → restart Home Assistant.

## Setup

1. In the Hommyn app open the device → **Settings → Access control → Share** and press **Share**
   under the QR code. Copy the link — it looks like
   `rusklimat://device-share/rusclimate/69/<mac>?token=…`.
2. In Home Assistant: **Settings → Devices & services**. A discovered device shows up there — press
   **Add** and paste its link. Or use **Add integration → Rusclimate (Hommyn)**.
3. Choose the connection mode.

One share link per device. The room from the link becomes the device's suggested area.

## Options

**Configure** on the integration entry changes the connection mode. **Reconfigure** accepts a new share
link for the same device (for example after the device was re-added in the app).

## Using it

```yaml
automation:
  - alias: "Breezer: night mode at 23:00"
    triggers:
      - trigger: time
        at: "23:00:00"
    actions:
      - action: climate.set_preset_mode
        target:
          entity_id: climate.bedroom_breezer
        data:
          preset_mode: night
```

## Security and privacy

- **The share link is a password.** Its token alone lets anyone control the device through the vendor
  cloud. Home Assistant stores it in the config entry; diagnostics redact it.
- The cloud channel logs in with the Hommyn app's built-in credentials (the same for every app user)
  and a unique client id, exactly as the app does. The local channel needs no internet.
- Commands are never sent as retained MQTT messages.

## Troubleshooting

- **Connection shows "cloud" in Auto** — Home Assistant does not see the device's mDNS announcement
  (`_syncleo._udp`). Check that both are on the same network segment and multicast is not filtered.
- **Device unavailable in Cloud only after an HA restart** — the vendor broker keeps a stale "offline"
  flag for some devices until the device sends a fresh update; change anything on the device or use
  Auto.
- Download diagnostics from the device page when reporting an issue.

## Known limitations

- **ASP-200S, local channel:** the handshake, the state dump and pushed changes are verified on
  module firmware 1.21, and one write (button sound); writes of mode, speed, ionizer, UV and damper
  over UDP are not verified yet — in Auto an unechoed write is retried through the cloud. Over the
  cloud: speed, modes, ionizer and damper verified; the UV lamp command and the ventilation preset
  are not. The filter reset buttons always go through the cloud.

- Night mode always runs at speed 1, as in the Hommyn app: the device has no separate night speed
  setting (checked on ASP-100, module firmware 1.38). Setting any speed leaves night mode.

## How it works

The device announces itself over mDNS; its UDP port and X25519 key change on every reboot, so the
integration follows the announcements and reconnects. The local session (X25519 + AES-CBC, built on
[pysyncleo](https://github.com/DeKaN/pysyncleo)) and the cloud MQTT session both push state. In Auto,
the second channel can fill gaps and confirm a pending mode change. When switching channels, the
integration compares reports for each parameter. A retained MQTT message cannot replace a live reading.

Thanks to [@shevchenko-i](https://github.com/shevchenko-i) for adding ASP-200S support, testing it
on three units and improving how the integration handles connection and power changes.

Thanks to the community in [Hommyn/local_mqtt#1](https://github.com/Hommyn/local_mqtt/issues/1),
[DeKaN/pysyncleo](https://github.com/DeKaN/pysyncleo), [DeKaN/ha-syncleo](https://github.com/DeKaN/ha-syncleo)
and [alimp01/hass-hommyn](https://github.com/alimp01/hass-hommyn), who mapped the protocols.

## Development

```bash
python3.14 -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest tests -q
```

`custom_components/rusclimate/api/` has no Home Assistant imports and is tested on its own in
`tests/pure`.

## License

MIT
