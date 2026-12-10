"""Binary sensors: transmission monitoring on the hub (entity.py) and "valve open" per room."""
from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from homeassistant.helpers import entity_registry as er

from .conftest import outs, refresh, room, set_transmissions, setup_entry, stamp

PROBLEM = "binary_sensor.controme_transmission_problem"
STALE = "sensor.controme_stale_sensors"
LAST = "sensor.controme_last_transmission"


def _minute(when):
    """Controme reports whole minutes."""
    return dt_util.as_utc(when).replace(second=0, microsecond=0)


async def _pass(hass, freezer, minutes: float) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _sensor_count(temps) -> int:
    return sum(len(candidate["sensoren"]) for floor in temps for candidate in floor["raeume"])


async def test_fresh_transmissions(hass, entry, controme, temps, freezer):
    sent = dt_util.utcnow() - timedelta(minutes=3)
    set_transmissions(temps, sent)
    await setup_entry(hass, entry)

    problem = hass.states.get(PROBLEM)
    assert problem.state == "off"
    assert problem.attributes["threshold_minutes"] == 15
    assert problem.attributes["stale_sensors"] == []
    assert problem.attributes["device_class"] == "problem"
    assert hass.states.get(STALE).state == "0"
    assert hass.states.get(LAST).state == _minute(sent).isoformat()
    assert hass.states.get(LAST).attributes["device_class"] == "timestamp"


async def test_transmissions_age_without_new_data(hass, entry, controme, temps, freezer):
    """The age is calculated again every minute, the sensors turn stale without an update."""
    sent = dt_util.utcnow() - timedelta(minutes=3)
    set_transmissions(temps, sent)
    await setup_entry(hass, entry)
    count = _sensor_count(temps)
    assert count > 20

    await _pass(hass, freezer, 11)
    assert hass.states.get(PROBLEM).state == "off"
    await _pass(hass, freezer, 3)
    problem = hass.states.get(PROBLEM)
    assert problem.state == "on"
    assert hass.states.get(STALE).state == str(count)
    # Only the 20 oldest are listed
    listed = problem.attributes["stale_sensors"]
    assert len(listed) == 20
    assert listed[0] == {
        "room": "Room 10",
        "sensor": "RaumTemp Room 10",
        "name": "28_00_00_00_00_00_00_01",
        "last_transmission": dt_util.as_local(_minute(sent)).isoformat(),
    }
    assert hass.states.get(LAST).state == _minute(sent).isoformat()


async def test_single_stale_sensor_and_recovery(hass, entry, controme, temps, freezer):
    now = dt_util.utcnow()
    set_transmissions(temps, now - timedelta(minutes=1))
    late = room(temps, 11)["sensoren"][1]
    late["letzte_uebertragung"] = stamp(now - timedelta(minutes=45))
    older = room(temps, 6)["sensoren"][0]
    older["letzte_uebertragung"] = stamp(now - timedelta(hours=30))
    await setup_entry(hass, entry)

    problem = hass.states.get(PROBLEM)
    assert problem.state == "on"
    assert hass.states.get(STALE).state == "2"
    # Oldest first
    assert [(item["room"], item["name"]) for item in problem.attributes["stale_sensors"]] == [
        ("Room 6", older["name"]), ("Room 11", late["name"]),
    ]
    assert hass.states.get(LAST).state == _minute(now - timedelta(minutes=1)).isoformat()

    set_transmissions(temps, now)
    await refresh(hass, entry)
    assert hass.states.get(PROBLEM).state == "off"
    assert hass.states.get(STALE).state == "0"
    assert hass.states.get(PROBLEM).attributes["stale_sensors"] == []


@pytest.mark.parametrize(
    ("threshold", "expected"),
    [(None, "on"), (15, "on"), (20, "on"), (25, "off"), (1440, "off"), (2, "on"), (100000, "off")],
)
async def test_threshold_option(hass, entry, controme, temps, freezer, threshold, expected):
    set_transmissions(temps, dt_util.utcnow() - timedelta(minutes=22))
    if threshold is not None:
        hass.config_entries.async_update_entry(entry, options={"stale_threshold": threshold})
    await setup_entry(hass, entry)
    problem = hass.states.get(PROBLEM)
    assert problem.state == expected
    # Stored values outside the limits are used within them
    assert problem.attributes["threshold_minutes"] == min(max(threshold or 15, 5), 1440)


async def test_timestamps_that_cannot_be_stale(hass, entry, controme, temps, freezer):
    """Unreadable, missing and future timestamps never count as stale."""
    now = dt_util.utcnow()
    set_transmissions(temps, now + timedelta(hours=2))
    sensors = room(temps, 10)["sensoren"]
    sensors[0]["letzte_uebertragung"] = "gestern"
    sensors[1]["letzte_uebertragung"] = ""
    del sensors[2]["letzte_uebertragung"]
    sensors.append({"name": "x", "letzte_uebertragung": 12345})
    temps.append({"id": 9, "temperatur": 20.0, "solltemperatur": 19.0, "raeume": []})
    await setup_entry(hass, entry)
    assert hass.states.get(PROBLEM).state == "off"
    assert hass.states.get(STALE).state == "0"
    assert hass.states.get(LAST).state == _minute(now + timedelta(hours=2)).isoformat()


@pytest.mark.parametrize(
    "time_format", ["%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S", "%H:%M:%S %d.%m.%Y", "%H:%M %d.%m.%Y"]
)
async def test_timestamp_formats(hass, entry, controme, temps, freezer, time_format):
    sent = (dt_util.utcnow() - timedelta(minutes=50)).replace(second=0, microsecond=0)
    for floor in temps:
        for candidate in floor["raeume"]:
            candidate["sensoren"] = []
    room(temps, 10)["sensoren"] = [
        {"name": "a", "beschreibung": "A", "letzte_uebertragung": f" {dt_util.as_local(sent).strftime(time_format)} "}
    ]
    await setup_entry(hass, entry)
    assert hass.states.get(LAST).state == sent.isoformat()
    assert hass.states.get(STALE).state == "1"
    assert hass.states.get(PROBLEM).attributes["stale_sensors"][0]["sensor"] == "A"


async def test_without_any_timestamp(hass, entry, controme, temps):
    for floor in temps:
        for candidate in floor["raeume"]:
            del candidate["sensoren"]
    await setup_entry(hass, entry)
    assert hass.states.get(LAST).state == "unknown"
    assert hass.states.get(STALE).state == "0"
    assert hass.states.get(PROBLEM).state == "off"


async def test_stays_available_and_ages_while_controme_does_not_answer(hass, entry, controme, temps, freezer):
    set_transmissions(temps, dt_util.utcnow() - timedelta(minutes=10))
    await setup_entry(hass, entry)
    assert hass.states.get(PROBLEM).state == "off"

    controme.set("temps", status=500)
    await refresh(hass, entry)
    assert hass.states.get("climate.controme_room_10").state == "unavailable"
    assert hass.states.get(PROBLEM).state == "off"

    # The last known transmissions keep aging, so the failure shows as a problem
    await _pass(hass, freezer, 6)
    assert hass.states.get(PROBLEM).state == "on"
    assert hass.states.get(STALE).state == str(_sensor_count(temps))


# --- valve open -----------------------------------------------------------------------

VALVE_OPEN = "binary_sensor.controme_room_10_valve_open"


async def test_valve_open(hass, entry, controme):
    controme.set("outs", json=outs({(1, 10): {" 12": 1, "13": 0}}))
    await setup_entry(hass, entry)

    state = hass.states.get(VALVE_OPEN)
    assert state.state == "on"
    assert state.attributes["device_class"] == "opening"
    registered = er.async_get(hass).async_get(VALVE_OPEN)
    assert registered.unique_id == "1_1_10_valve_open"
    assert registered.disabled_by is None
    # On the device of its room, next to the climate entity
    assert registered.device_id == er.async_get(hass).async_get("climate.controme_room_10").device_id
    # Rooms without outputs have none
    assert hass.states.get("binary_sensor.controme_room_11_valve_open") is None

    controme.set("outs", json=outs({(1, 10): {" 12": 0, "13": 0}}))
    await refresh(hass, entry)
    assert hass.states.get(VALVE_OPEN).state == "off"

    # A valve position in percent counts as open too
    controme.set("outs", json=outs({(1, 10): {" 12": 0, "13": 37}}))
    await refresh(hass, entry)
    assert hass.states.get(VALVE_OPEN).state == "on"


@pytest.mark.parametrize("answer", [{"status": 500}, {"json": outs({(1, 10): {"12": "open"}})}])
async def test_valve_open_without_a_value(hass, entry, controme, answer):
    controme.set("outs", json=outs({(1, 10): {"12": 1}}))
    await setup_entry(hass, entry)
    controme.set("outs", **answer)
    await refresh(hass, entry)
    assert hass.states.get(VALVE_OPEN).state == "unavailable"


async def test_valve_open_for_outputs_that_come_later(hass, loaded_entry, controme):
    assert hass.states.get(VALVE_OPEN) is None
    controme.set("outs", json=outs({(1, 10): {"12": 0}, (1, 11): {"3": 1}}))
    await refresh(hass, loaded_entry)
    assert hass.states.get(VALVE_OPEN).state == "off"
    assert hass.states.get("binary_sensor.controme_room_11_valve_open").state == "on"
    # Another update adds nothing twice
    await refresh(hass, loaded_entry)
    assert len(hass.states.async_entity_ids("binary_sensor")) == 3


async def test_valve_open_room_that_is_no_longer_reported(hass, entry, controme, temps):
    controme.set("outs", json=outs({(1, 10): {"12": 1}}))
    await setup_entry(hass, entry)
    temps[:] = [floor for floor in temps if all(candidate.get("id") != 10 for candidate in floor["raeume"])]
    controme.set("temps", json=temps)
    await refresh(hass, entry)
    assert hass.states.get(VALVE_OPEN).state == "unavailable"
