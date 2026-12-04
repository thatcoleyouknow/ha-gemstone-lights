"""Sensor platform for Gemstone Lights."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util

from . import GemstoneConfigEntry
from .color_util import unpack
from .coordinator import GemstoneCoordinator
from .entity import GemstoneEntity, async_add_discovered_entities
from .hub_settings import as_text, nested
from .playback import playlist_step, timer_has_no_content


@dataclass(frozen=True, kw_only=True)
class GemstoneSensorDescription(SensorEntityDescription):
    """Describe a diagnostic reading taken from the controller's hub settings."""

    value_fn: Callable[[GemstoneCoordinator, str], StateType | datetime]


def _setting(key: str) -> Callable[[GemstoneCoordinator, str], str | None]:
    """Return a reader for one top-level hub setting."""
    return lambda coordinator, device_id: as_text(
        coordinator.settings(device_id).get(key)
    )


# Hub settings are read over LAN or Bluetooth, so these show unknown for a
# controller that has only ever been reached through the cloud. The readings
# that most people never need are disabled by default.
DIAGNOSTIC_SENSORS: tuple[GemstoneSensorDescription, ...] = (
    GemstoneSensorDescription(
        key="firmware",
        translation_key="firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:chip",
        value_fn=lambda coordinator, device_id: (
            as_text(coordinator.settings(device_id).get("firmware"))
            or as_text(coordinator.device_info_raw(device_id).get("firmware"))
        ),
    ),
    GemstoneSensorDescription(
        key="firmware_spi",
        translation_key="firmware_spi",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:chip",
        value_fn=_setting("firmwareSpi"),
    ),
    GemstoneSensorDescription(
        key="firmware_wifi",
        translation_key="firmware_wifi",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:chip",
        value_fn=_setting("firmwareWifi"),
    ),
    GemstoneSensorDescription(
        key="network_interface",
        translation_key="network_interface",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:lan",
        value_fn=lambda coordinator, device_id: as_text(
            nested(coordinator.settings(device_id), "network", "interface")
        ),
    ),
    GemstoneSensorDescription(
        key="network_preference",
        translation_key="network_preference",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:lan",
        value_fn=lambda coordinator, device_id: as_text(
            nested(coordinator.settings(device_id), "network", "preferred")
        ),
    ),
    GemstoneSensorDescription(
        key="time_zone",
        translation_key="time_zone",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        icon="mdi:map-clock",
        # An offset such as "-06:00", not an IANA zone name.
        value_fn=_setting("timeZone"),
    ),
    GemstoneSensorDescription(
        key="settings_updated",
        translation_key="settings_updated",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        # Settings keep their last values when a read fails, so this shows how
        # old the other readings are.
        value_fn=lambda coordinator, device_id: coordinator.settings_updated(device_id),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GemstoneConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the "now playing" and diagnostic sensors per controller."""
    async_add_discovered_entities(
        entry,
        async_add_entities,
        lambda coordinator, device_id: [
            GemstoneNowPlaying(coordinator, device_id),
            *(
                GemstoneDiagnosticSensor(coordinator, device_id, description)
                for description in DIAGNOSTIC_SENSORS
            ),
        ],
    )


class GemstoneDiagnosticSensor(GemstoneEntity, SensorEntity):
    """Report one reading from the controller's hub settings."""

    entity_description: GemstoneSensorDescription

    def __init__(
        self,
        coordinator: GemstoneCoordinator,
        device_id: str,
        description: GemstoneSensorDescription,
    ) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"{device_id}_{description.key}"

    @property
    def native_value(self) -> StateType | datetime:
        """Return the reading, or None while the controller has not reported it."""
        return self.entity_description.value_fn(self.coordinator, self._device_id)


class GemstoneNowPlaying(GemstoneEntity, SensorEntity):
    """Report what the controller is showing right now."""

    _attr_translation_key = "now_playing"
    _attr_icon = "mdi:lightbulb-on-outline"

    def __init__(self, coordinator: GemstoneCoordinator, device_id: str) -> None:
        """Initialise the sensor."""
        super().__init__(coordinator, device_id)
        self._attr_unique_id = f"{device_id}_now_playing"
        self._playlist_pattern: str | None = None
        self._cancel_transition: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._clear_transition)
        self._update_playlist()

    @callback
    def _clear_transition(self) -> None:
        if self._cancel_transition:
            self._cancel_transition()
            self._cancel_transition = None

    @callback
    def _update_playlist(self) -> None:
        self._clear_transition()
        self._playlist_pattern = None
        if self.available and self._state.get("onState"):
            playlist = self.coordinator.playing_playlist(self._device_id)
            self._playlist_pattern, delay = playlist_step(
                playlist, dt_util.utcnow().timestamp()
            )
            if delay is not None:
                self._cancel_transition = async_call_later(
                    self.hass, delay, self._next_step
                )

    @callback
    def _next_step(self, _now: datetime) -> None:
        self._cancel_transition = None
        self._update_playlist()
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_playlist()
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> str:
        """Return a short description of the current output."""
        state = self._state
        if not state.get("onState"):
            return "Off"
        if design := (state.get("architectural") or {}).get("name"):
            return design
        if pattern := (state.get("pattern") or {}).get("name"):
            return pattern
        if playlist := self.coordinator.playing_playlist(self._device_id):
            return self._playlist_pattern or playlist.get("name") or "Playlist"
        if timer_has_no_content(state):
            return "Timer active"
        color = state.get("color")
        if isinstance(color_b := state.get("colorB"), dict):
            color = color_b.get("value")
        if color is not None:
            red, green, blue, white = unpack(color) or (0, 0, 0, 0)
            return f"#{red:02X}{green:02X}{blue:02X}" + (f"+W{white}" if white else "")
        return "On"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the underlying detail."""
        state = self._state
        info = self._info
        hub = info.get("hub") or {}
        settings = self.coordinator.settings(self._device_id)
        color = state.get("color")
        if isinstance(color_b := state.get("colorB"), dict):
            color = color_b.get("value")
        return {
            "on_state": state.get("onState"),
            "design": (state.get("architectural") or {}).get("name"),
            "pattern": (state.get("pattern") or {}).get("name")
            or self._playlist_pattern,
            "playlist": (
                self.coordinator.playing_playlist(self._device_id).get("name")
                if state.get("onState")
                else None
            ),
            "color": color,
            "control": self.coordinator.control_transport(self._device_id),
            "local_ip": self.coordinator.local_host(self._device_id)
            or hub.get("localIp"),
            "firmware": settings.get("firmware") or info.get("firmware"),
            "outputs": settings.get("pixelOutputNames") or hub.get("outputNames"),
            "pixel_count": settings.get("pixelCount") or hub.get("pixelCount"),
            "rgbw_sequence": settings.get("rgbwSequence") or hub.get("rgbwSequence"),
            **self.coordinator.recovery_details(self._device_id),
        }
