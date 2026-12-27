# Changelog

## Unreleased

### Ballu ONEAIR ASP-200S

- Added local UDP and cloud support for Hommyn device type 59, with fan speeds 1–8, PM2.5 and
  pre-filter sensors, and switches for the ionizer and UV lamp.
- The damper switch is available in manual mode (on = open). A separate sensor shows the damper
  position in every mode.
- Reset the filter and pre-filter counters separately after replacement. These buttons require
  cloud connectivity and are unavailable in Local only mode.

### Changes for existing users

- **Check speed automations:** `fan_mode` now reports a speed only in manual mode on both models.
  This prevents scene restoration from overriding presets or requesting an unsupported speed.
  To read the actual speed, use `current_fan_speed` (a number instead of a string). It includes
  speed 8 in ASP-100 turbo and speed 9 in ASP-200S auto and turbo.
- Added icons for climate presets, fan speeds, switches, sensors and buttons.

### Fixes

- Switching between local and cloud connections preserves the latest reading for each parameter.
  Retained MQTT messages cannot overwrite live readings.
- If the device ignores a power or preset change, the integration retries every 5 seconds for up to
  a minute. A reported mode change or a new mode or speed command stops pending retries.
- The target temperature stays available when the heater flag includes additional bits, as seen
  after a power loss on an ASP-200S.

### Thanks

Thank you [@shevchenko-i](https://github.com/shevchenko-i) for implementing and testing ASP-200S
support on three units ([#1](https://github.com/he110/ha-rusclimate/pull/1)) and contributing the
channel, mode retry and heater fixes ([#2](https://github.com/he110/ha-rusclimate/pull/2)).

## 0.2.0

- New: a Repairs warning when a device has not been reachable over the local network for more than
  30 minutes (in Auto it keeps working through the cloud, so a broken local path would otherwise go
  unnoticed). It clears itself once the local connection is back.
- A second local session (for example this integration and a script on another machine) works in
  parallel; verified live.
- CO₂ sensor uses `UnitOfRatio.PARTS_PER_MILLION` (the old constant is deprecated in HA 2026.9).

## 0.1.1

- Adding a device manually no longer fails with "already in progress" while the same device waits
  in Discovered; the discovery is closed when the entry is created.

## 0.1.0

First release.

- Ballu ONEAIR ASP-100 / Electrolux EASP-100 breezers (Hommyn device type 69).
- Two channels: local network (Syncleo UDP, via `pysyncleo`) and the vendor cloud (MQTT).
- Connection mode per device: Auto (local first, cloud as fallback), Local only, Cloud only.
- Added by the Hommyn "Share" link; devices on the network are discovered automatically.
- Climate entity with presets, fan speed 1–7 and heater set point; supply air temperature, CO₂
  (when the sensor is fitted), filter resource, turbo end time, Wi-Fi signal and connection sensors;
  sound select; button sound and backlight auto-off switches; problem sensor.
- Sends the Home Assistant time zone when syncing the device clock (pysyncleo sends UTC).
