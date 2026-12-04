"""Execute shipped blueprints with HA's script and automation engines."""

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.components.blueprint import BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.sun import get_astral_event_next
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml_dict
from pytest_homeassistant_custom_component.common import async_fire_time_changed


@pytest.fixture(autouse=True)
async def automations_off(hass):
    """Detach automation triggers after each test so no timers are left running."""
    yield
    if hass.services.has_service("automation", "turn_off"):
        await hass.services.async_call(
            "automation", "turn_off", {"entity_id": "all"}, blocking=True
        )


def configured_blueprint(path, inputs):
    blueprint = Blueprint(
        load_yaml_dict(Path("blueprints") / path), schema=BLUEPRINT_SCHEMA
    )
    instance = BlueprintInputs(blueprint, {"use_blueprint": {"input": inputs}})
    instance.validate()
    return instance.async_substitute()


async def test_playlist_advances_palettes_and_stops_after_one_pass(
    hass, loaded_entry, vendor
):
    # Given the shipped playlist blueprint with two different patterns and one pass.
    light = er.async_get(hass).async_get_entity_id(
        "light", "gemstone_lights", "hub_light"
    )
    config = configured_blueprint(
        "script/gemstone_lights/local_playlist.yaml",
        {
            "controller": light,
            "loops": 1,
            "steps": [
                {
                    "kind": "pattern",
                    "content": {"colors": [255, 0], "animation": "chase"},
                    "seconds": 2,
                },
                {
                    "kind": "pattern",
                    "content": {"colors": [65280, 0], "animation": "chase"},
                    "seconds": 2,
                },
            ],
        },
    )
    await async_setup_component(hass, "script", {"script": {"local_playlist": config}})
    # When HA runs the playlist to completion.
    await hass.services.async_call("script", "local_playlist", {}, blocking=True)
    # Then both palettes reach the LAN controller in order and the script stops advancing.
    assert [write[3]["pattern"]["colors"] for write in vendor.writes] == [
        [255, 0],
        [65280, 0],
    ]
    assert all(write[0] == "local" for write in vendor.writes)
    assert hass.states.get("script.local_playlist").state == "off"


@pytest.mark.parametrize(
    ("blueprint", "source", "off", "on", "extra"),
    [
        (
            "local_schedule",
            "schedule.lights",
            "off",
            "on",
            {"schedule": "schedule.lights"},
        ),
        ("local_sun", "sun.sun", "above_horizon", "below_horizon", {}),
    ],
)
async def test_schedule_applies_content_then_turns_off(
    hass, loaded_entry, vendor, blueprint, source, off, on, extra
):
    # Given a shipped schedule blueprint whose local input is initially inactive.
    light = er.async_get(hass).async_get_entity_id(
        "light", "gemstone_lights", "hub_light"
    )
    hass.states.async_set(source, off)
    config = configured_blueprint(
        f"automation/gemstone_lights/{blueprint}.yaml",
        {
            "controller": light,
            "kind": "pattern",
            "content": {"colors": [4278190080]},
            **extra,
        },
    )
    config["id"] = blueprint
    await async_setup_component(hass, "automation", {"automation": config})
    await hass.async_block_till_done()
    # When the schedule becomes active and subsequently ends.
    hass.states.async_set(source, on)
    await hass.async_block_till_done()
    lit = vendor.states["hub"].copy()
    hass.states.async_set(source, off)
    await hass.async_block_till_done()
    # Then HA plays the white palette locally and switches power off at the end.
    assert lit["pattern"]["colors"] == [4278190080]
    assert vendor.states["hub"]["onState"] is False
    assert [write[0] for write in vendor.writes] == ["local", "local"]


# --- Seasonal schedule -------------------------------------------------------

SEASONAL = "automation/gemstone_lights/local_seasonal.yaml"
DESIGN = {"name": "Tree", "staticColors": [{"color": 65280, "lights": [1, 2]}]}
EVENING = {
    "on_at": "time",
    "on_time": "17:00:00",
    "off_at": "time",
    "off_time": "21:00:00",
}
OVERNIGHT = {**EVENING, "off_time": "01:00:00"}
NEW_YEAR = {"start_month": "12", "start_day": 20, "end_month": "1", "end_day": 5}
SUN_BELOW = {"on_at": "sunset", "off_at": "sunrise"}


def local(when):
    """Return a local wall-clock time such as "2026-12-10 17:00" as an aware datetime."""
    return dt_util.parse_datetime(when).replace(tzinfo=dt_util.get_default_time_zone())


async def show(loaded_entry, vendor, *, on):
    """Put the controller on or off, keeping a native design, and forget the setup."""
    vendor.states["hub"] = {"onState": on, "architectural": DESIGN}
    await loaded_entry.async_refresh()
    vendor.writes.clear()


async def set_up_seasonal(hass, **sections):
    """Use the blueprint; inputs are given per section but stored flat, as HA does."""
    light = er.async_get(hass).async_get_entity_id(
        "light", "gemstone_lights", "hub_light"
    )
    inputs = {"controller": light}
    for values in sections.values():
        inputs.update(values)
    config = configured_blueprint(SEASONAL, inputs)
    config["id"] = "seasonal"
    await async_setup_component(hass, "automation", {"automation": config})
    await hass.async_block_till_done()


async def let_time_arrive(hass, freezer, moment, **sections):
    """Set the automation up half an hour early, then let the moment arrive."""
    freezer.move_to(moment - timedelta(minutes=30))
    await set_up_seasonal(hass, **sections)
    freezer.move_to(moment)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def start_home_assistant(hass, freezer, moment, **sections):
    """Set the automation up, then finish starting Home Assistant at a local time."""
    freezer.move_to(moment)
    await set_up_seasonal(hass, **sections)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()


def set_sun(hass, state, next_rising):
    rising = dt_util.as_utc(local(next_rising)).isoformat()
    hass.states.async_set("sun.sun", state, {"next_rising": rising})


def power(vendor):
    return [write[3] for write in vendor.writes]


@pytest.mark.parametrize(
    ("day", "lit"),
    [
        ("2026-11-30", False),
        ("2026-12-01", True),
        ("2026-12-25", True),
        ("2026-12-26", False),
    ],
)
async def test_lights_resume_their_last_look_only_inside_the_season(
    hass, loaded_entry, vendor, freezer, day, lit
):
    # Given an off controller that retains a native design and the default season
    # (December 1 to 25) with a 5 PM turn-on.
    await show(loaded_entry, vendor, on=False)
    # When 5 PM arrives on a given day.
    await let_time_arrive(hass, freezer, local(f"{day} 17:00"), schedule=EVENING)
    # Then inside the season only power is sent, so the design resumes; outside the
    # season nothing is sent.
    assert power(vendor) == ([{"onState": True}] if lit else [])
    assert vendor.states["hub"]["architectural"] == DESIGN


@pytest.mark.parametrize(("day", "off"), [("2026-12-25", True), ("2026-12-26", False)])
async def test_lights_go_off_each_evening_but_only_inside_the_season(
    hass, loaded_entry, vendor, freezer, day, off
):
    # Given lights that are on, for example because someone switched them on.
    await show(loaded_entry, vendor, on=True)
    # When the 9 PM turn-off arrives on the last day of the season or the day after.
    await let_time_arrive(hass, freezer, local(f"{day} 21:00"), schedule=EVENING)
    # Then they go off inside the season and are left alone after it.
    assert power(vendor) == ([{"onState": False}] if off else [])


async def test_an_off_controller_is_not_sent_another_off_command(
    hass, loaded_entry, vendor, freezer
):
    # Given lights that are already off.
    await show(loaded_entry, vendor, on=False)
    # When the turn-off time arrives inside the season.
    await let_time_arrive(hass, freezer, local("2026-12-10 21:00"), schedule=EVENING)
    # Then nothing is sent.
    assert power(vendor) == []


@pytest.mark.parametrize(
    ("day", "lit"),
    [
        ("2026-12-19", False),
        ("2026-12-20", True),
        ("2026-12-31", True),
        ("2027-01-01", True),
        ("2027-01-05", True),
        ("2027-01-06", False),
    ],
)
async def test_a_season_can_run_across_new_year(
    hass, loaded_entry, vendor, freezer, day, lit
):
    # Given a season from December 20 to January 5.
    await show(loaded_entry, vendor, on=False)
    # When the evening turn-on arrives around New Year.
    await let_time_arrive(
        hass, freezer, local(f"{day} 17:00"), season=NEW_YEAR, schedule=EVENING
    )
    # Then the lights come on exactly from December 20 through January 5.
    assert power(vendor) == ([{"onState": True}] if lit else [])


@pytest.mark.parametrize(
    ("moment", "lights_on", "expected"),
    [
        ("2026-12-26 01:00", True, {"onState": False}),
        ("2026-12-01 01:00", True, None),
        ("2026-12-25 17:00", False, {"onState": True}),
        ("2026-12-26 17:00", False, None),
    ],
)
async def test_a_night_ends_in_the_season_that_started_it(
    hass, loaded_entry, vendor, freezer, moment, lights_on, expected
):
    # Given a December 1 to 25 season whose lights run from 5 PM to 1 AM.
    await show(loaded_entry, vendor, on=lights_on)
    # When the turn-off at 1 AM or the turn-on at 5 PM arrives near either end.
    await let_time_arrive(hass, freezer, local(moment), schedule=OVERNIGHT)
    # Then the 1 AM turn-off after December 25 still ends that night and the one
    # after November 30 does not, while turn-ons follow the date they happen on.
    assert power(vendor) == ([expected] if expected else [])


@pytest.mark.parametrize(
    ("event", "day", "expected"),
    [
        ("sunset", "2026-12-10", {"onState": True}),
        ("sunset", "2026-12-26", None),
    ],
)
async def test_lights_come_on_at_sunset(
    hass, loaded_entry, vendor, freezer, event, day, expected
):
    # Given an off controller and a turn-on set to sunset (the default).
    await show(loaded_entry, vendor, on=False)
    freezer.move_to(local(f"{day} 12:00"))
    sunset = get_astral_event_next(hass, "sunset")
    # When the sun sets.
    await let_time_arrive(hass, freezer, sunset, schedule=SUN_BELOW)
    # Then the lights resume inside the season only.
    assert power(vendor) == ([expected] if expected else [])


@pytest.mark.parametrize(
    ("after", "expected"),
    [("2026-12-26 00:30", {"onState": False}), ("2026-12-27 00:30", None)],
)
async def test_the_sunrise_after_the_last_night_still_turns_lights_off(
    hass, loaded_entry, vendor, freezer, after, expected
):
    # Given lights left on overnight and a sunset-to-sunrise schedule.
    await show(loaded_entry, vendor, on=True)
    freezer.move_to(local(after))
    sunrise = get_astral_event_next(hass, "sunrise")
    # When the sun rises on December 26, after the last night of the season,
    # or a day later.
    await let_time_arrive(hass, freezer, sunrise, schedule=SUN_BELOW)
    # Then the first sunrise belongs to the December 25 night and turns them off.
    assert power(vendor) == ([expected] if expected else [])


async def test_a_fixed_turn_on_ignores_sunset(hass, loaded_entry, vendor, freezer):
    # Given a turn-on at a fixed time, so sunset is not used.
    await show(loaded_entry, vendor, on=False)
    freezer.move_to(local("2026-12-10 12:00"))
    sunset = get_astral_event_next(hass, "sunset")
    # When the sun sets, before the fixed time of 11 PM.
    await let_time_arrive(
        hass,
        freezer,
        sunset,
        schedule={"on_at": "time", "on_time": "23:00:00", "off_at": "time"},
    )
    # Then nothing is sent.
    assert power(vendor) == []


@pytest.mark.parametrize(
    ("moment", "lights_on", "lit"),
    [
        ("2026-12-10 19:00", False, True),
        ("2026-12-10 19:00", True, False),
        ("2026-12-10 16:59", False, False),
        ("2026-12-10 21:00", False, False),
        ("2026-11-30 19:00", False, False),
    ],
)
async def test_a_restart_during_the_evening_turns_off_lights_back_on(
    hass, loaded_entry, vendor, freezer, moment, lights_on, lit
):
    # Given a 5 PM to 9 PM schedule and Home Assistant restarting at some time.
    await show(loaded_entry, vendor, on=lights_on)
    # When it finishes starting.
    await start_home_assistant(hass, freezer, local(moment), schedule=EVENING)
    # Then lights that are off come back inside the evening of the season, and
    # lights that are already on are not touched.
    assert power(vendor) == ([{"onState": True}] if lit else [])


async def test_a_restart_catch_up_can_be_switched_off(
    hass, loaded_entry, vendor, freezer
):
    # Given catch-up is turned off and the lights are off during the evening.
    await show(loaded_entry, vendor, on=False)
    # When Home Assistant restarts.
    await start_home_assistant(
        hass,
        freezer,
        local("2026-12-10 19:00"),
        schedule={**EVENING, "catch_up": False},
    )
    # Then nothing is sent.
    assert power(vendor) == []


@pytest.mark.parametrize(
    ("moment", "sun", "next_rising", "lit"),
    [
        ("2026-12-10 19:00", "below_horizon", "2026-12-11 07:05", True),
        ("2026-12-26 03:00", "below_horizon", "2026-12-26 07:05", True),
        ("2026-12-01 03:00", "below_horizon", "2026-12-01 07:05", False),
        ("2026-12-10 12:00", "above_horizon", "2026-12-11 07:05", False),
    ],
)
async def test_a_sunset_to_sunrise_restart_uses_the_night_it_belongs_to(
    hass, loaded_entry, vendor, freezer, moment, sun, next_rising, lit
):
    # Given a sunset-to-sunrise schedule and the sun's position at restart time.
    await show(loaded_entry, vendor, on=False)
    set_sun(hass, sun, next_rising)
    # When Home Assistant finishes starting in the evening, before dawn after the
    # last night, before dawn on the first day, or in daylight.
    await start_home_assistant(hass, freezer, local(moment), schedule=SUN_BELOW)
    # Then lights come on during the nights that belong to the season only.
    assert power(vendor) == ([{"onState": True}] if lit else [])


async def test_a_restart_waits_for_an_unavailable_controller(
    hass, loaded_entry, vendor, freezer
):
    # Given a controller that is unreachable while Home Assistant restarts.
    await show(loaded_entry, vendor, on=False)
    vendor.cloud_offline = True
    vendor.failures["/device-state/currently-playing"] = 503
    await loaded_entry.async_refresh()
    assert hass.states.get("light.house").state == "unavailable"
    freezer.move_to(local("2026-12-10 19:00"))
    await set_up_seasonal(hass, schedule=EVENING)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    # The run now waits for the light, so do not wait for it to finish.
    for _ in range(10):
        await asyncio.sleep(0)
    assert power(vendor) == []
    # When it becomes reachable within the three-minute wait.
    vendor.cloud_offline = False
    vendor.failures.clear()
    freezer.tick(timedelta(seconds=30))
    await loaded_entry.async_refresh()
    await hass.async_block_till_done()
    # Then the lights are turned on after all.
    assert power(vendor) == [{"onState": True}]


async def test_lights_can_show_a_library_pattern(hass, loaded_entry, vendor, freezer):
    # Given a turn-on that shows a library pattern, from a library refreshed today
    # so the integration's daily library refresh is not due when the clock moves.
    await show(loaded_entry, vendor, on=False)
    freezer.move_to(local("2026-12-10 12:00"))
    loaded_entry._library_refreshed = dt_util.utcnow()
    # When the turn-on time arrives.
    await let_time_arrive(
        hass,
        freezer,
        local("2026-12-10 17:00"),
        schedule=EVENING,
        look={"look": "library", "library_pattern": "Holiday"},
    )
    # Then the library pattern's palette reaches the controller.
    assert vendor.writes[-1][3]["pattern"]["colors"] == [255, 65280]


async def test_lights_can_show_a_saved_pattern(hass, loaded_entry, vendor, freezer):
    # Given a locally saved pattern and its Pattern dropdown.
    light = er.async_get(hass).async_get_entity_id(
        "light", "gemstone_lights", "hub_light"
    )
    await hass.services.async_call(
        "gemstone_lights",
        "save_content",
        {
            "controller": light,
            "kind": "pattern",
            "name": "Candy cane",
            "content": {"colors": [255, 4278190080], "animation": "chase"},
        },
        blocking=True,
    )
    await show(loaded_entry, vendor, on=False)
    pattern_select = er.async_get(hass).async_get_entity_id(
        "select", "gemstone_lights", "hub_pattern"
    )
    # When the turn-on time arrives with the saved pattern chosen.
    await let_time_arrive(
        hass,
        freezer,
        local("2026-12-10 17:00"),
        schedule=EVENING,
        look={
            "look": "saved",
            "saved_select": pattern_select,
            "saved_option": "Candy cane",
        },
    )
    # Then that pattern is played.
    assert vendor.writes[-1][3]["pattern"]["colors"] == [255, 4278190080]


async def test_lights_can_show_custom_content(hass, loaded_entry, vendor, freezer):
    # Given a turn-on that shows custom pattern content.
    await show(loaded_entry, vendor, on=False)
    # When the turn-on time arrives.
    await let_time_arrive(
        hass,
        freezer,
        local("2026-12-10 17:00"),
        schedule=EVENING,
        look={
            "look": "content",
            "content_kind": "pattern",
            "content": {"colors": [65280], "animation": "chase"},
        },
    )
    # Then that content is played, as the other shipped blueprints do.
    assert vendor.writes[-1][3]["pattern"]["colors"] == [65280]
