# Changelog

## Unreleased

- New: **Ballu ONEAIR ASP-200S** (Hommyn device type 59), local and cloud. Fan speed 1–8, PM2.5 and
  pre-filter sensors, ionizer, UV lamp and damper switches; the damper is available in manual mode
  only, where the device accepts it. The Sound select is not created for this model.
- Device types are described by a per-type profile (`const.PROFILES`).
- Fix: the ASP-200S damper switch was inverted — the device reports `damper: true` when the damper is
  closed. The switch now reads on = open and sends accordingly.
- New: **Damper position** binary sensor (ASP-200S), open or closed in every mode; the damper switch
  stays available in manual only.
- New: **Reset filter** / **Reset pre-filter** buttons (ASP-200S), as in the Hommyn app.
- The read-only `current_fan_speed` climate attribute includes turbo speed 8 on ASP-100 and
  speed 9 in auto and turbo on ASP-200S. Both models report `fan_mode` only in manual mode
  so that restoring a scene preserves the selected preset.
- Entity icons (`icons.json`): presets, fan speeds, switches and sensors.
- Fix: when the local session dropped, the cloud's older state was shown as current. Each channel
  now stamps what it reports, and a channel switch takes only what is newer.
- Fix: a mode write the device did not echo (it ignores them for a while after a power change) is
  resent every 5 s for up to a minute.
- Fix: the heater flag is read as the low bit of `program_data/0`; a breezer reporting `0x51` there
  lost its target temperature.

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
