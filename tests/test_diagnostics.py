"""Diagnostic entities report the controller's hub settings through real platforms."""

from datetime import timedelta

import pytest
from homeassistant.const import EntityCategory
from homeassistant.helpers import entity_registry as er

# Values as read from Hub2 firmware 1.1.5; identifiers are anonymised.
HUB_SETTINGS = {
    "firmware": "1.1.5",
    "firmwareSpi": "1.2.1",
    "firmwareWifi": "3.3.9",
    "network": {"interface": "wifi-test", "preferred": "auto"},
    "timeZone": "-07:00",
    "dstActive": "true",
    "dstMode": "auto",
    "tcpEnabled": True,
}

FIRMWARE = "sensor.house_firmware"
SPI_FIRMWARE = "sensor.house_spi_firmware"
WIFI_FIRMWARE = "sensor.house_wi_fi_firmware"
INTERFACE = "sensor.house_network_interface"
PREFERENCE = "sensor.house_network_preference"
TIME_ZONE = "sensor.house_time_zone_offset"
LAST_READ = "sensor.house_settings_last_read"
LOCAL_COMMANDS = "binary_sensor.house_local_commands"
DST = "binary_sensor.house_daylight_saving_time"

# Everything here ships enabled except these.
DISABLED_BY_DEFAULT = {
    "hub_firmware_spi": SPI_FIRMWARE,
    "hub_firmware_wifi": WIFI_FIRMWARE,
    "hub_network_interface": INTERFACE,
    "hub_network_preference": PREFERENCE,
    "hub_time_zone": TIME_ZONE,
    "hub_settings_updated": LAST_READ,
    "hub_dst_active": DST,
}


@pytest.fixture
def every_diagnostic(enable_optional_entities):
    # Request this before loaded_entry so the optional entities are enabled when added.
    enable_optional_entities(
        *(
            (entity_id, unique_id)
            for unique_id, entity_id in DISABLED_BY_DEFAULT.items()
        )
    )


def state(hass, entity_id):
    return hass.states.get(entity_id).state


async def test_readings_come_from_the_controllers_hub_settings(
    hass, every_diagnostic, loaded_entry, vendor
):
    # Given a controller whose hub settings report firmware, network and clock details.
    vendor.settings = HUB_SETTINGS
    # When the integration polls it.
    await loaded_entry.async_refresh()
    # Then each reading is its own entity, with the DST text read as a real flag.
    assert [state(hass, e) for e in (FIRMWARE, SPI_FIRMWARE, WIFI_FIRMWARE)] == [
        "1.1.5",
        "1.2.1",
        "3.3.9",
    ]
    assert [state(hass, e) for e in (INTERFACE, PREFERENCE, TIME_ZONE)] == [
        "wifi-test",
        "auto",
        "-07:00",
    ]
    assert state(hass, LOCAL_COMMANDS) == "on"
    assert state(hass, DST) == "on"


@pytest.mark.parametrize(
    ("reported", "expected"),
    [("true", "on"), ("false", "off"), ("maybe", "unknown"), (None, "unknown")],
)
async def test_dst_flag_sent_as_text_is_read_by_its_meaning(
    hass, every_diagnostic, loaded_entry, vendor, reported, expected
):
    # Given firmware that reports daylight saving as text, as 1.1.5 does.
    vendor.settings = {**HUB_SETTINGS, "dstActive": reported}
    # When the integration polls the controller.
    await loaded_entry.async_refresh()
    # Then "false" reads as off (not as a truthy string) and unclear text as unknown.
    assert state(hass, DST) == expected


async def test_settings_a_controller_omits_read_as_unknown(
    hass, every_diagnostic, loaded_entry, vendor
):
    # Given a controller that reports only its firmware version.
    vendor.settings = {"firmware": "1.1.5"}
    # When the integration polls it.
    await loaded_entry.async_refresh()
    # Then the missing readings are unknown rather than empty or unavailable.
    assert state(hass, FIRMWARE) == "1.1.5"
    assert [
        state(hass, e) for e in (SPI_FIRMWARE, INTERFACE, PREFERENCE, TIME_ZONE, DST)
    ] == ["unknown"] * 5


async def test_a_failed_settings_read_keeps_the_readings_and_shows_their_age(
    hass, every_diagnostic, loaded_entry, vendor, freezer
):
    # Given settings were read once and the controller still answers state polls.
    vendor.settings = HUB_SETTINGS
    await loaded_entry.async_refresh()
    first_read = state(hass, LAST_READ)
    assert first_read != "unknown"
    # When only the settings request fails an hour later.
    freezer.tick(timedelta(hours=1))
    vendor.failures["/device-state/hub-settings"] = 503
    await loaded_entry.async_refresh()
    # Then the old readings stay and "last read" still shows when they were taken.
    assert state(hass, FIRMWARE) == "1.1.5"
    assert state(hass, LAST_READ) == first_read
    # And once settings can be read again the timestamp moves forward.
    del vendor.failures["/device-state/hub-settings"]
    await loaded_entry.async_refresh()
    assert state(hass, LAST_READ) != first_read


async def test_local_commands_reports_the_account_setting_while_lan_is_down(
    hass, every_diagnostic, loaded_entry, vendor
):
    # Given LAN reads fail and the Gemstone account now says local commands are off.
    vendor.failures["/device-state/currently-playing"] = 503
    vendor.devices[0]["hub"]["tcpEnabled"] = False
    loaded_entry._discovery_next = None
    # When the controller is next polled, falling back to the cloud.
    await loaded_entry.async_refresh()
    # Then the sensor shows off even though the last LAN settings said on.
    assert hass.states.get("sensor.house_now_playing").attributes["control"] == "cloud"
    assert state(hass, LOCAL_COMMANDS) == "off"


async def test_diagnostics_are_categorised_and_rarely_needed_ones_ship_disabled(
    hass, loaded_entry
):
    # Given a controller set up with the default entity settings.
    registry = er.async_get(hass)
    entries = {
        entry.unique_id: entry
        for entry in registry.entities.values()
        if entry.platform == "gemstone_lights"
    }
    # When the registry entries for the diagnostic readings are inspected.
    diagnostics = {
        "hub_firmware",
        "hub_local_commands",
        *DISABLED_BY_DEFAULT,
    }
    # Then all are diagnostic, and only firmware and local commands start enabled.
    assert {entries[key].entity_category for key in diagnostics} == {
        EntityCategory.DIAGNOSTIC
    }
    assert {key for key in diagnostics if entries[key].disabled_by is None} == {
        "hub_firmware",
        "hub_local_commands",
    }
