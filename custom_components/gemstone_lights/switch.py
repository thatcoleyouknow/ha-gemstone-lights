"""Switch platform for Gemstone Lights."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import GemstoneConfigEntry
from .coordinator import GemstoneCoordinator
from .entity import GemstoneEntity, async_add_discovered_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GemstoneConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a power switch per controller."""
    async_add_discovered_entities(
        entry,
        async_add_entities,
        lambda coordinator, device_id: [GemstonePowerSwitch(coordinator, device_id)],
    )


class GemstonePowerSwitch(GemstoneEntity, SwitchEntity):
    """Turn a controller on or off without choosing what it shows.

    Only the power state is sent, so the controller carries on with whatever it
    last showed, including a native design with zones or a running playlist.
    A light entity can't promise that: voice assistants, HomeKit and scenes
    send a colour along with "on", which replaces the pattern with a solid
    colour. Use this switch there instead.

    It is disabled by default because it duplicates the light's on/off, and
    exposing both to a voice assistant or HomeKit bridge by domain would list
    every controller twice.
    """

    _attr_translation_key = "power"
    _attr_icon = "mdi:power"
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: GemstoneCoordinator, device_id: str) -> None:
        """Initialise the switch."""
        super().__init__(coordinator, device_id)
        self._attr_unique_id = f"{device_id}_power"

    @property
    def is_on(self) -> bool:
        """Return True when the lights are lit."""
        return bool(self._state.get("onState"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on and resume whatever the controller last showed."""
        await self.coordinator.async_set_power(self._device_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off, keeping the current pattern or design for next time."""
        await self.coordinator.async_set_power(self._device_id, False)
