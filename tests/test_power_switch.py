"""The power switch changes only whether the lights are on, never what they show."""

import pytest
from homeassistant.helpers import entity_registry as er

SWITCH = "switch.house_power"
PATTERN = {"colors": [255, 65280], "animation": "chase", "speed": 17, "direction": 1}


@pytest.fixture
def enabled_switch(enable_optional_entities):
    # Request this before loaded_entry so the switch is enabled when it is added.
    enable_optional_entities((SWITCH, "hub_power"))


async def test_switch_ships_disabled_so_domain_wide_exposure_stays_unchanged(
    hass, loaded_entry
):
    # Given a controller set up with the default entity settings.
    # When the entity registry is inspected after setup.
    registry = er.async_get(hass)
    entry = registry.async_get(
        registry.async_get_entity_id("switch", "gemstone_lights", "hub_power")
    )
    # Then the power switch is registered but disabled by the integration, so a
    # voice assistant or HomeKit bridge exposing whole domains lists no duplicate.
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(SWITCH) is None


async def test_turning_on_resumes_the_retained_pattern(
    hass, enabled_switch, loaded_entry, vendor
):
    # Given a controller that is off and retains a multi-color chase.
    vendor.states["hub"] = {"onState": False, "pattern": PATTERN}
    await loaded_entry.async_refresh()
    assert hass.states.get(SWITCH).state == "off"
    # When the switch is turned on through Home Assistant's service.
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    # Then only power is sent over LAN, so the chase carries on unchanged.
    assert [write[3] for write in vendor.writes] == [{"onState": True}]
    assert vendor.states["hub"]["pattern"] == PATTERN
    assert hass.states.get(SWITCH).state == "on"


async def test_turning_off_keeps_the_pattern_for_next_time(
    hass, enabled_switch, loaded_entry, vendor
):
    # Given a controller that is showing a native design and is switched on.
    design = {
        "name": "Roofline tree",
        "staticColors": [{"color": 65280, "lights": [1]}],
    }
    vendor.states["hub"] = {"onState": True, "architectural": design}
    await loaded_entry.async_refresh()
    assert hass.states.get(SWITCH).state == "on"
    # When the switch is turned off.
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )
    # Then only power is sent and the design stays stored on the controller.
    assert [write[3] for write in vendor.writes] == [{"onState": False}]
    assert vendor.states["hub"]["architectural"] == design
    assert hass.states.get(SWITCH).state == "off"


@pytest.mark.parametrize(("on", "state"), [(True, "on"), (False, "off")])
async def test_switch_follows_power_changes_made_in_the_gemstone_app(
    hass, enabled_switch, loaded_entry, vendor, on, state
):
    # Given the Gemstone app (not Home Assistant) changes the controller's power.
    vendor.states["hub"] = {"onState": on, "color": 255}
    # When the integration next polls the controller.
    await loaded_entry.async_refresh()
    # Then the switch reports the same power state without any command being sent.
    assert hass.states.get(SWITCH).state == state
    assert vendor.writes == []
