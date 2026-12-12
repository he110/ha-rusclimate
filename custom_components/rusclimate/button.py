"""Buttons: reset the filter and the pre-filter wear counters (ASP-200S)."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import params as p
from .const import CONF_DEVICE_TYPE, PROFILES
from .entity import RusclimateEntity
from .runtime import RusclimateConfigEntry

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class RusclimateButtonDescription(ButtonEntityDescription):
    # Index into the ``expendables`` list **of the command**. It runs the other way round from the state list
    # (state: filter, pre-filter; command: pre-filter, filter) — proved on the live breezers, 2026-10-09.
    slot: int


PURIFIER_BUTTONS = (
    RusclimateButtonDescription(key="reset_filter", translation_key="reset_filter", slot=1),
    RusclimateButtonDescription(key="reset_prefilter", translation_key="reset_prefilter", slot=0),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: RusclimateConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    if PROFILES[entry.data[CONF_DEVICE_TYPE]].purifier:
        async_add_entities(RusclimateButton(entry, d) for d in PURIFIER_BUTTONS)


class RusclimateButton(RusclimateEntity, ButtonEntity):
    entity_description: RusclimateButtonDescription

    def __init__(self, entry: RusclimateConfigEntry, description: RusclimateButtonDescription) -> None:
        super().__init__(entry, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        await self._send(p.EXPENDABLES, p.expendables_reset(self.entity_description.slot), command=True)
