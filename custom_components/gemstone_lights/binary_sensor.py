"""Binary sensor platform for Gemstone Lights."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import GemstoneConfigEntry
from .coordinator import GemstoneCoordinator
from .entity import GemstoneEntity, async_add_discovered_entities
from .hub_settings import as_bool


@dataclass(frozen=True, kw_only=True)
class GemstoneBinarySensorDescription(BinarySensorEntityDescription):
    """Describe a diagnostic flag taken from the controller's settings."""

    value_fn: Callable[[GemstoneCoordinator, str], bool | None]


def _local_commands(coordinator: GemstoneCoordinator, device_id: str) -> bool | None:
    """Return whether Allow Local Commands is on.

    An account's controller record knows this even while LAN control is
    failing, which is exactly when it is worth checking. The settings read from
    the controller itself can only be fresh while LAN control works.
    """
    hub = coordinator.device_info_raw(device_id).get("hub") or {}
    flag = as_bool(hub.get("tcpEnabled"))
    if flag is None:
        flag = as_bool(coordinator.settings(device_id).get("tcpEnabled"))
    return flag


DIAGNOSTIC_BINARY_SENSORS: tuple[GemstoneBinarySensorDescription, ...] = (
    GemstoneBinarySensorDescription(
        key="local_commands",
        translation_key="local_commands",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:lan-connect",
        value_fn=_local_commands,
    ),
    GemstoneBinarySensorDescription(
        key="dst_active",
        translation_key="dst_active",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:weather-sunset",
        # Hub2 firmware 1.1.5 sends this flag as the text "true" or "false".
        value_fn=lambda coordinator, device_id: as_bool(
            coordinator.settings(device_id).get("dstActive")
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GemstoneConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the diagnostic binary sensors per controller."""
    async_add_discovered_entities(
        entry,
        async_add_entities,
        lambda coordinator, device_id: [
            GemstoneDiagnosticBinarySensor(coordinator, device_id, description)
            for description in DIAGNOSTIC_BINARY_SENSORS
        ],
    )


class GemstoneDiagnosticBinarySensor(GemstoneEntity, BinarySensorEntity):
    """Report one flag from the controller's settings."""

    entity_description: GemstoneBinarySensorDescription

    def __init__(
        self,
        coordinator: GemstoneCoordinator,
        device_id: str,
        description: GemstoneBinarySensorDescription,
    ) -> None:
        """Initialise the binary sensor."""
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"{device_id}_{description.key}"

    @property
    def is_on(self) -> bool | None:
        """Return the flag, or None while the controller has not reported it."""
        return self.entity_description.value_fn(self.coordinator, self._device_id)
