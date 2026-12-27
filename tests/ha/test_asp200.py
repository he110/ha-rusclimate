"""Ballu ONEAIR ASP-200S (device type 59): local and cloud, speeds 1–8, PM2.5, pre-filter, purifier switches."""

import asyncio
from typing import Any

import pytest
from homeassistant import config_entries
from homeassistant.components.climate import HVACMode
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.state import async_reproduce_state
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.rusclimate.api import params as p
from custom_components.rusclimate.api.router import ConnMode
from custom_components.rusclimate.const import CONF_CONN_MODE, DOMAIN

from .conftest import LINK, MAC, TOKEN
from .test_config_flow import _no_setup

CLIMATE = "climate.office_breezer"
RESET_FILTER = "button.office_breezer_reset_filter"
RESET_PREFILTER = "button.office_breezer_reset_pre_filter"

# Retained snapshot from a live ASP-200S (module firmware 1.21), decoded.
LIVE_STATE_59: dict[str, Any] = {
    p.MODE: 2,
    p.SPEED: 1,
    p.TARGET_TEMPERATURE: 18.0,
    p.CURRENT_TEMPERATURE: 15.0,
    p.CO2: 395,
    p.PM25: 4,
    p.EXPENDABLES: [98, 69],
    p.MELODY: 0,
    p.BUTTON_SOUND: False,
    p.BACKLIGHT_AUTO_OFF: True,
    p.IONIZER: False,
    p.UV_LAMP: False,
    p.DAMPER: False,
    p.TURBO_TIME: 0,
    p.PROGRAM_DATA_0: b"\x01\x01",
    p.PROGRAM_DATA_1: b"\x00\x01\x00\x01",
    p.ERROR_CODE: 0,
    p.FIRMWARE: "1.21",
}


def make_entry_59(mode: ConnMode = ConnMode.AUTO) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Office",
        unique_id=MAC,
        data={"mac": MAC, "device_type": 59, "token": TOKEN, "room": "Office"},
        options={CONF_CONN_MODE: mode.value},
    )


@pytest.fixture
async def loaded59(hass, channels):
    entry = make_entry_59()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    cloud = channels["cloud"]
    cloud.push(dict(LIVE_STATE_59))
    cloud.set_up(True)
    await hass.async_block_till_done()
    return entry, channels


@pytest.mark.parametrize(
    ("mode", "kinds"),
    [(ConnMode.AUTO, {"local", "cloud"}), (ConnMode.LOCAL, {"local"}), (ConnMode.CLOUD, {"cloud"})],
)
async def test_type_59_opens_the_channels_its_mode_asks_for(hass, channels, mode, kinds):
    # The local UDP channel was proven on live ASP-200S units while the vendor broker was down.
    entry = make_entry_59(mode)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert set(channels) == kinds
    breezer = entry.runtime_data.breezer
    assert (breezer.local is not None) == ("local" in kinds)
    assert (breezer.cloud is not None) == ("cloud" in kinds)


async def test_climate_speeds_one_to_eight(hass, loaded59):
    _, ch = loaded59
    state = hass.states.get(CLIMATE)
    assert state.state == HVACMode.FAN_ONLY
    assert state.attributes["preset_mode"] == "auto"
    assert state.attributes["fan_modes"] == [str(s) for s in range(1, 9)]
    await hass.services.async_call(
        "climate", "set_fan_mode", {"entity_id": CLIMATE, "fan_mode": "8"}, blocking=True
    )
    await hass.async_block_till_done()  # let the echo land before the next push
    assert ch["cloud"].sent == [(p.SPEED, 8)]
    ch["cloud"].push({p.MODE: 1})  # The device switches to manual on a speed command.
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["fan_mode"] == "8"
    assert hass.states.get(CLIMATE).attributes["current_fan_speed"] == 8


@pytest.mark.parametrize(
    ("updates", "preset", "speed"),
    [
        ({}, "auto", 1),  # live snapshot: setting even a valid speed exits auto
        ({p.SPEED: 9}, "auto", 9),
        ({p.MODE: 4, p.SPEED: 9}, "turbo", 9),
        ({p.MODE: 4}, "turbo", 1),  # mode may arrive before the speed update
    ],
)
async def test_restore_preset_scene_without_setting_speed(hass, loaded59, updates, preset, speed):
    _, ch = loaded59
    cloud = ch["cloud"]
    cloud.push(updates)
    await hass.async_block_till_done()
    saved = hass.states.get(CLIMATE)
    cloud.push({p.MODE: 1, p.SPEED: 2})
    await hass.async_block_till_done()
    await async_reproduce_state(hass, saved)
    await hass.async_block_till_done()
    assert all(key != p.SPEED for key, _ in cloud.sent)
    assert hass.states.get(CLIMATE).attributes["preset_mode"] == preset
    assert saved.attributes["fan_mode"] is None
    assert saved.attributes["current_fan_speed"] == speed
    assert "9" not in saved.attributes["fan_modes"]


@pytest.mark.parametrize("updates", [{p.MODE: 0}, {p.MODE: 5}, {p.SPEED: 0}])
async def test_stopped_fan_clears_speed(hass, loaded59, updates):
    _, ch = loaded59
    ch["cloud"].push(updates)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["fan_mode"] is None
    assert hass.states.get(CLIMATE).attributes["current_fan_speed"] is None


async def test_purifier_sensors(hass, loaded59):
    assert hass.states.get("sensor.office_breezer_pm2_5").state == "4"
    assert hass.states.get("sensor.office_breezer_filter").state == "98"
    assert hass.states.get("sensor.office_breezer_pre_filter").state == "69"
    assert hass.states.get("sensor.office_breezer_carbon_dioxide").state == "395"
    assert hass.states.get("select.office_breezer_sound") is None  # melody not verified on 59


async def test_ionizer_and_uv_switches(hass, loaded59):
    _, ch = loaded59
    assert hass.states.get("switch.office_breezer_ionizer").state == "off"
    assert hass.states.get("switch.office_breezer_uv_lamp").state == "off"
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.office_breezer_ionizer"}, blocking=True
    )
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.office_breezer_uv_lamp"}, blocking=True
    )
    await hass.async_block_till_done()
    assert ch["cloud"].sent == [(p.IONIZER, True), (p.UV_LAMP, True)]
    assert hass.states.get("switch.office_breezer_ionizer").state == "on"


async def test_damper_only_in_manual_mode(hass, loaded59):
    _, ch = loaded59
    damper = "switch.office_breezer_damper"
    assert hass.states.get(damper).state == STATE_UNAVAILABLE  # auto: the device drives it
    ch["cloud"].push({p.MODE: 1})
    await hass.async_block_till_done()
    # The fixture's damper is False on the wire, which the device means as open.
    assert hass.states.get(damper).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": damper}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(damper).state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": damper}, blocking=True)
    await hass.async_block_till_done()
    assert ch["cloud"].sent == [(p.DAMPER, True), (p.DAMPER, False)]
    assert hass.states.get(damper).state == "on"


async def test_damper_reads_true_as_closed(hass, loaded59):
    # Owner, 2026-10-01: HA showed the damper open while the Hommyn app showed it closed,
    # and opening it in the app turned the HA switch off. "true" on the wire is closed.
    _, ch = loaded59
    damper = "switch.office_breezer_damper"
    ch["cloud"].push({p.MODE: 1, p.DAMPER: True})
    await hass.async_block_till_done()
    assert hass.states.get(damper).state == "off"
    ch["cloud"].push({p.DAMPER: False})
    await hass.async_block_till_done()
    assert hass.states.get(damper).state == "on"


def test_bools_go_out_as_digits():
    # control/damper "true" is ignored by the device; "1"/"0" work for every switch.
    for key in (p.IONIZER, p.UV_LAMP, p.DAMPER):
        assert p.encode_cloud(key, True) == "1"
        assert p.encode_cloud(key, False) == "0"


async def test_user_flow_accepts_asp200_link(hass):
    link = LINK.replace("/69/", "/59/")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    with _no_setup():
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"share_link": link, CONF_CONN_MODE: ConnMode.AUTO.value}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["device_type"] == 59


async def test_damper_position_is_known_in_every_mode(hass, loaded59):
    # Owner, 2026-10-01: open vs closed (recirculation) matters whatever the mode, and the
    # damper switch is unavailable outside manual. The sensor reads the same inverted flag.
    _, ch = loaded59
    position = "binary_sensor.office_breezer_damper_position"
    assert hass.states.get("switch.office_breezer_damper").state == STATE_UNAVAILABLE  # auto
    assert hass.states.get(position).state == "on"  # fixture: damper False on the wire = open
    ch["cloud"].push({p.DAMPER: True})
    await hass.async_block_till_done()
    assert hass.states.get(position).state == "off"


async def test_reset_buttons_unavailable_in_local_mode(hass, channels):
    entry = make_entry_59(ConnMode.LOCAL)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    channels["local"].push(dict(LIVE_STATE_59))
    channels["local"].set_up(True)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == HVACMode.FAN_ONLY
    for entity in (RESET_FILTER, RESET_PREFILTER):
        assert hass.states.get(entity).state == STATE_UNAVAILABLE


async def test_reset_buttons_follow_cloud_while_local_stays_active(hass, loaded59):
    _, ch = loaded59
    ch["local"].push(dict(LIVE_STATE_59))
    ch["local"].set_up(True)
    await hass.async_block_till_done()
    for online in (False, True):
        ch["cloud"].set_up(online)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.office_breezer_connection").state == "local"
        for entity in (RESET_FILTER, RESET_PREFILTER):
            assert (hass.states.get(entity).state != STATE_UNAVAILABLE) == online


async def test_reset_buttons_send_one_command_and_do_not_wait_for_an_echo(hass, loaded59):
    _, ch = loaded59
    ch["cloud"].echo = False
    # Resets have no guaranteed echo. Finish well before the router's 3 s timeout.
    async with asyncio.timeout(1):
        for entity in (RESET_FILTER, RESET_PREFILTER):
            await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
    assert ch["cloud"].sent == [(p.EXPENDABLES, [0, 100]), (p.EXPENDABLES, [100, 0])]
