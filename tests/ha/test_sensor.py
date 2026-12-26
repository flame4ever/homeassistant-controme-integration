"""Sensors of the rooms and the scene list of the hub."""
import copy
import json

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.controme.const import DOMAIN

from .conftest import FIXTURES, TEMPS, outs, refresh, room, setup_entry

# unique_id -> entity_id of all entities that 2.3.0 created from snapshot_temps()
SNAPSHOT_230 = json.loads((FIXTURES / "entity_ids_2.3.0.json").read_text(encoding="utf-8"))
SENSOR_2 = "28_00_00_00_00_00_00_02"
SENSOR_3 = "28_00_00_00_00_00_00_03"
RETURN = "sensor.controme_room_10_return"
HUMIDITY_SENSOR = f"sensor.controme_room_10_sensor_{SENSOR_3}"
VALVE = "sensor.controme_room_10_valve"


def snapshot_temps() -> list:
    """The fixture plus return sensors, a further room sensor, umlauts and a floor without rooms."""
    data = copy.deepcopy(TEMPS)
    room_10 = room(data, 10)
    room_10["sensoren"][1]["beschreibung"] = "Rücklauf Room 10"
    room_10["sensoren"][2]["beschreibung"] = "LuftFeuchte Room 10"
    room_6 = room(data, 6)
    room_6["name"] = "Küche & Flur"
    room_6["sensoren"][1]["beschreibung"] = "Room 6 RL"
    data.append({"id": 9, "etagenname": "Dach", "temperatur": 20.0, "solltemperatur": 19.0, "raeume": []})
    return data


@pytest.fixture
def temps():
    return snapshot_temps()


@pytest.fixture
def controme(controme):
    """Room 10 has two outputs."""
    controme.set("outs", json=outs({(1, 10): {" 12": 99, "13": 0}}))
    return controme


def _state(hass, entity_id: str) -> str:
    return hass.states.get(entity_id).state


async def test_entity_ids_of_2_3_0_still_exist(hass, loaded_entry):
    """Every unique ID keeps its entity ID, new entities do not take an old one."""
    registry = er.async_get(hass)
    registered = {
        item.unique_id: item.entity_id
        for item in er.async_entries_for_config_entry(registry, loaded_entry.entry_id)
    }
    assert {unique_id: registered.get(unique_id) for unique_id in SNAPSHOT_230} == SNAPSHOT_230
    new = {entity_id for unique_id, entity_id in registered.items() if unique_id not in SNAPSHOT_230}
    assert not new & set(SNAPSHOT_230.values())
    for entity_id in registered.values():
        assert hass.states.get(entity_id) is not None, entity_id


async def test_every_sensor_is_enabled(hass, loaded_entry):
    registered = er.async_entries_for_config_entry(er.async_get(hass), loaded_entry.entry_id)
    assert len(registered) > len(SNAPSHOT_230)
    assert [item.entity_id for item in registered if item.disabled_by is not None] == []


async def test_room_values(hass, loaded_entry):
    assert _state(hass, "sensor.controme_room_10_temperature") == "21.94"
    assert _state(hass, "sensor.controme_room_10_target") == "22.0"
    assert _state(hass, "sensor.controme_room_10_humidity") == "59.3"
    assert float(_state(hass, "sensor.controme_room_10_offset")) == pytest.approx(0.2129)
    assert _state(hass, "sensor.controme_room_10_mode") == "Heating"
    # temperatur - solltemperatur + total_offset
    deviation = hass.states.get("sensor.controme_room_10_control_deviation")
    assert deviation.state == "0.15"
    assert deviation.attributes["unit_of_measurement"] == "K"
    assert deviation.attributes["device_class"] == "temperature_delta"

    temperature = hass.states.get("sensor.controme_room_10_temperature")
    assert temperature.attributes["unit_of_measurement"] == "°C"
    assert temperature.attributes["device_class"] == "temperature"
    assert temperature.attributes["state_class"] == "measurement"
    assert temperature.attributes["room_id"] == 10
    assert temperature.attributes["floor_id"] == 1
    assert temperature.attributes["house_id"] == "1"
    assert hass.states.get("sensor.controme_room_10_humidity").attributes["unit_of_measurement"] == "%"
    assert "unit_of_measurement" not in hass.states.get("sensor.controme_room_10_mode").attributes
    # The room with umlauts
    assert _state(hass, "sensor.controme_kuche_flur_temperature") == "22.44"


async def test_floor_without_rooms_has_only_what_it_reports(hass, loaded_entry):
    assert _state(hass, "sensor.controme_room_9_temperature") == "20.0"
    assert _state(hass, "sensor.controme_room_9_target") == "19.0"
    assert _state(hass, "sensor.controme_room_9_control_deviation") == "1.0"
    for missing in ("humidity", "offset", "mode", "valve"):
        assert hass.states.get(f"sensor.controme_room_9_{missing}") is None


async def test_values_follow_the_updates(hass, loaded_entry, temps):
    room(temps, 10).update(temperatur="19.5", solltemperatur=21, luftfeuchte=0, total_offset=-0.5,
                           betriebsart="Cooling")
    await refresh(hass, loaded_entry)
    assert _state(hass, "sensor.controme_room_10_temperature") == "19.5"
    assert _state(hass, "sensor.controme_room_10_target") == "21.0"
    # 0 and negative values are readings, not missing values
    assert _state(hass, "sensor.controme_room_10_humidity") == "0.0"
    assert _state(hass, "sensor.controme_room_10_offset") == "-0.5"
    assert _state(hass, "sensor.controme_room_10_mode") == "Cooling"
    assert _state(hass, "sensor.controme_room_10_control_deviation") == "-2.0"


@pytest.mark.parametrize("value", [None, "kein Sensor vorhanden", True])
async def test_values_that_are_no_readings(hass, loaded_entry, temps, value):
    room(temps, 10).update(temperatur=value, luftfeuchte=value, betriebsart=None)
    await refresh(hass, loaded_entry)
    assert _state(hass, "sensor.controme_room_10_temperature") == "unavailable"
    assert _state(hass, "sensor.controme_room_10_humidity") == "unavailable"
    assert _state(hass, "sensor.controme_room_10_control_deviation") == "unavailable"
    assert _state(hass, "sensor.controme_room_10_mode") == "unavailable"
    assert _state(hass, "sensor.controme_room_10_target") == "22.0"


@pytest.mark.parametrize("offset", ["n/a", "nan"])
async def test_control_deviation_needs_a_usable_offset(hass, loaded_entry, temps, offset):
    room(temps, 10)["total_offset"] = offset
    await refresh(hass, loaded_entry)
    assert _state(hass, "sensor.controme_room_10_control_deviation") == "unavailable"
    # A missing offset counts as 0
    del room(temps, 10)["total_offset"]
    await refresh(hass, loaded_entry)
    assert _state(hass, "sensor.controme_room_10_control_deviation") == "-0.06"


async def test_room_that_controme_no_longer_reports(hass, loaded_entry, temps):
    temps[0]["raeume"].pop(0)
    await refresh(hass, loaded_entry)
    for suffix in ("temperature", "target", "humidity", "offset", "mode", "control_deviation", "valve",
                   "return", "output_12", f"sensor_{SENSOR_3}"):
        assert _state(hass, f"sensor.controme_room_10_{suffix}") == "unavailable", suffix
    assert _state(hass, "sensor.controme_room_11_temperature") == "21.62"


# --- return sensors -------------------------------------------------------------------

async def test_return_sensor(hass, loaded_entry, temps):
    state = hass.states.get(RETURN)
    assert state.state == "30.56"
    assert "Rücklauf Room 10" in state.name
    assert state.attributes["device_class"] == "temperature"
    assert _state(hass, "sensor.controme_kuche_flur_return") == "32.69"
    assert er.async_get(hass).async_get(RETURN).unique_id == f"1_1_10_return_{SENSOR_2}"

    room(temps, 10)["sensoren"][1]["wert"] = "kein Sensor vorhanden"
    await refresh(hass, loaded_entry)
    assert _state(hass, RETURN) == "unavailable"

    room(temps, 10)["sensoren"][1]["wert"] = "28.5"
    await refresh(hass, loaded_entry)
    assert _state(hass, RETURN) == "28.5"

    del room(temps, 10)["sensoren"][1]
    await refresh(hass, loaded_entry)
    assert _state(hass, RETURN) == "unavailable"


@pytest.mark.parametrize(
    ("description", "is_return"),
    [("Rücklauf Bad", True), ("Galerie RL", True), ("Return kitchen", True), ("rücklauf", True),
     ("Hülsenfühler Room 11", True), ("Hülsenfühler Vorlauf", False),
     ("bathroom_rl", True), ("Rückläufe Bad", True), ("bad_rl_temp", False), ("Karl", False),
     ("Vorlauf", False), ("Girl", False), ("Returning", False), (None, False)],
)
async def test_return_sensor_by_description(hass, entry, controme, temps, description, is_return):
    room(temps, 11)["sensoren"][1]["beschreibung"] = description
    await setup_entry(hass, entry)
    assert (hass.states.get("sensor.controme_room_11_return") is not None) is is_return


# --- further sensors of a room --------------------------------------------------------

async def test_further_room_sensor(hass, loaded_entry, temps):
    state = hass.states.get(HUMIDITY_SENSOR)
    assert state.state == "59.3"
    assert "LuftFeuchte Room 10" in state.name
    assert state.attributes["unit_of_measurement"] == "%"
    assert state.attributes["device_class"] == "humidity"
    assert state.attributes["sensor_id"] == SENSOR_3
    assert state.attributes["last_transmission"].startswith("2026-10-30T15:10:00")
    assert er.async_get(hass).async_get(HUMIDITY_SENSOR).unique_id == f"1_1_10_sensor_{SENSOR_3}"

    room(temps, 10)["sensoren"][2].update(wert="61", letzte_uebertragung="never")
    await refresh(hass, loaded_entry)
    state = hass.states.get(HUMIDITY_SENSOR)
    assert state.state == "61.0"
    assert state.attributes["last_transmission"] is None

    room(temps, 10)["sensoren"][2]["wert"] = None
    await refresh(hass, loaded_entry)
    assert _state(hass, HUMIDITY_SENSOR) == "unavailable"

    del room(temps, 10)["sensoren"][2]
    await refresh(hass, loaded_entry)
    assert _state(hass, HUMIDITY_SENSOR) == "unavailable"


@pytest.mark.parametrize(
    ("sensor", "unit"),
    [
        ({"beschreibung": "Feuchte Keller"}, "%"),
        ({"beschreibung": "Humidity"}, "%"),
        ({"beschreibung": "Bodentemperatur"}, "°C"),
        ({"beschreibung": "Temp outside"}, "°C"),
        # Not clearly one of both, the room temperature sensor, or without a name
        ({"beschreibung": "Temperatur und Feuchte"}, None),
        ({"beschreibung": "Sensor 5"}, None),
        ({"beschreibung": None}, None),
        ({"beschreibung": "Feuchte", "raumtemperatursensor": True}, None),
        ({"beschreibung": "Feuchte", "raumtemperatursensor": " True "}, None),
        ({"beschreibung": "Feuchte", "name": " "}, None),
        ({"beschreibung": "Feuchte", "name": None}, None),
    ],
)
async def test_further_room_sensor_only_when_clearly_classified(hass, entry, controme, temps, sensor, unit):
    room(temps, 11)["sensoren"][1].update(sensor)
    await setup_entry(hass, entry)
    created = [
        entity_id for entity_id in hass.states.async_entity_ids("sensor")
        if entity_id.startswith("sensor.controme_room_11_sensor_")
    ]
    if unit is None:
        assert created == []
    else:
        assert created == ["sensor.controme_room_11_sensor_28_00_00_00_00_00_00_05"]
        assert hass.states.get(created[0]).attributes["unit_of_measurement"] == unit
        assert hass.states.get(created[0]).state == "34.31"


async def test_further_room_sensor_reported_twice_is_created_once(hass, entry, controme, temps):
    sensors = room(temps, 11)["sensoren"]
    sensors[1]["beschreibung"] = "Feuchte A"
    sensors.append({**sensors[1], "beschreibung": "Feuchte B", "wert": 1.0})
    await setup_entry(hass, entry)
    state = hass.states.get("sensor.controme_room_11_sensor_28_00_00_00_00_00_00_05")
    assert state.state == "34.31"
    assert "Feuchte A" in state.name


# --- outputs --------------------------------------------------------------------------

async def test_valve_and_output_sensors(hass, loaded_entry, controme):
    valve = hass.states.get(VALVE)
    # Mean of the outputs
    assert valve.state == "49.5"
    assert valve.attributes["unit_of_measurement"] == "%"
    assert valve.attributes["outputs"] == {"12": 99, "13": 0}
    assert _state(hass, "sensor.controme_room_10_output_12") == "99.0"
    assert _state(hass, "sensor.controme_room_10_output_13") == "0.0"
    assert "12" in hass.states.get("sensor.controme_room_10_output_12").name
    # Rooms without outputs have no valve sensor
    assert hass.states.get("sensor.controme_room_11_valve") is None

    controme.set("outs", json=outs({(1, 10): {"12": "40", "13": "open"}}))
    await refresh(hass, loaded_entry)
    assert _state(hass, VALVE) == "40.0"
    assert _state(hass, "sensor.controme_room_10_output_12") == "40.0"
    assert _state(hass, "sensor.controme_room_10_output_13") == "unavailable"

    # /outs/ does not answer: no value is better than an old one
    controme.set("outs", status=500)
    await refresh(hass, loaded_entry)
    assert _state(hass, VALVE) == "unavailable"
    assert _state(hass, "sensor.controme_room_10_output_12") == "unavailable"
    assert _state(hass, "sensor.controme_room_10_temperature") == "21.94"


async def test_output_without_a_key_gets_no_sensor(hass, entry, controme):
    controme.set("outs", json=outs({(1, 11): {" ": 10, "3": 30}}))
    await setup_entry(hass, entry)
    assert _state(hass, "sensor.controme_room_11_valve") == "20.0"
    assert _state(hass, "sensor.controme_room_11_output_3") == "30.0"
    outputs = [entity_id for entity_id in hass.states.async_entity_ids("sensor") if "room_11_output" in entity_id]
    assert outputs == ["sensor.controme_room_11_output_3"]


# --- what Controme reports later ------------------------------------------------------

async def test_sensors_reported_later_are_added(hass, loaded_entry, controme, temps):
    before = set(hass.states.async_entity_ids("sensor"))
    temps[0]["raeume"].append({"id": 77, "name": "Wintergarten", "temperatur": 18.0, "solltemperatur": 17.5})
    room(temps, 11)["sensoren"][1]["beschreibung"] = "Rücklauf Room 11"
    controme.set("outs", json=outs({(1, 10): {"12": 99, "13": 0, "14": 50}}))
    await refresh(hass, loaded_entry)
    assert set(hass.states.async_entity_ids("sensor")) - before == {
        "sensor.controme_wintergarten_temperature",
        "sensor.controme_wintergarten_target",
        "sensor.controme_wintergarten_control_deviation",
        "sensor.controme_room_11_return",
        "sensor.controme_room_10_output_14",
    }
    assert _state(hass, "sensor.controme_room_10_output_14") == "50.0"
    assert _state(hass, "sensor.controme_wintergarten_target") == "17.5"
    # The hub sensors exist once
    assert len([entity_id for entity_id in hass.states.async_entity_ids("sensor") if "scenes" in entity_id]) == 1


async def test_changed_structure_without_new_sensors(hass, loaded_entry, temps):
    before = set(hass.states.async_entity_ids("sensor"))
    del room(temps, 10)["luftfeuchte"]
    await refresh(hass, loaded_entry)
    assert set(hass.states.async_entity_ids("sensor")) == before
    assert _state(hass, "sensor.controme_room_10_humidity") == "unavailable"


async def test_no_rooms_no_sensors(hass, entry, controme, caplog):
    controme.set("temps", json=[])
    await setup_entry(hass, entry)
    assert hass.states.async_entity_ids("sensor") == []
    assert hass.states.async_entity_ids("climate") == []
    assert "No data received from coordinator" in caplog.text
    # The monitoring of the system is there anyway
    assert _state(hass, "binary_sensor.controme_transmission_problem") == "off"


# --- sensors that earlier versions created disabled -----------------------------------

async def test_sensors_disabled_by_the_integration_are_enabled(hass, entry, controme, caplog):
    registry = er.async_get(hass)

    def register(unique_id: str, object_id: str, disabled_by, domain: str = "sensor"):
        return registry.async_get_or_create(
            domain, DOMAIN, unique_id, config_entry=entry, suggested_object_id=object_id,
            disabled_by=disabled_by,
        ).entity_id

    by_integration = register("1_1_10_humidity", "controme_room_10_humidity", er.RegistryEntryDisabler.INTEGRATION)
    by_user = register("1_1_10_target", "controme_room_10_target", er.RegistryEntryDisabler.USER)
    gone_room = register("1_1_999_current", "controme_gone_temperature", er.RegistryEntryDisabler.INTEGRATION)
    no_sensor = register("1_1_11_climate", "controme_room_11", er.RegistryEntryDisabler.INTEGRATION, "climate")

    await setup_entry(hass, entry)
    # Enabled before the entities were added, so the sensor works in this very setup
    assert registry.async_get(by_integration).disabled_by is None
    assert _state(hass, by_integration) == "59.3"
    assert f"Enabled 1 sensors that were disabled by default: {by_integration}" in caplog.text
    # What the user switched off stays off, and a room that is gone would only be unavailable
    assert registry.async_get(by_user).disabled_by is er.RegistryEntryDisabler.USER
    assert hass.states.get(by_user) is None
    assert registry.async_get(gone_room).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert registry.async_get(no_sensor).disabled_by is er.RegistryEntryDisabler.INTEGRATION


# --- scene list -----------------------------------------------------------------------

async def test_scenes_sensor(hass, entry, controme):
    controme.set("temperaturszenen", json=[
        {"id": 3, "Name": "Eco", "raeume": [{"name": "Floor 1 / Room 10", "active": True}, "x", {"name": 5}]},
        {"id": 4, "name": "Away", "raeume": None},
        {"id": 7},
        "no scene",
    ])
    await setup_entry(hass, entry)
    state = hass.states.get("sensor.controme_scenes")
    assert state.state == "3"
    assert state.attributes["scenes"] == [
        {"id": 3, "name": "Eco", "rooms": ["Floor 1 / Room 10"]},
        {"id": 4, "name": "Away", "rooms": []},
        {"id": 7, "name": "7", "rooms": []},
    ]
    assert er.async_get(hass).async_get("sensor.controme_scenes").unique_id == "1_scenes"


async def test_scenes_sensor_while_the_list_was_never_read(hass, entry, controme):
    controme.set("temperaturszenen", status=500)
    await setup_entry(hass, entry)
    state = hass.states.get("sensor.controme_scenes")
    assert state.state == "unknown"
    assert state.attributes["scenes"] == []


async def test_sleeve_sensor_is_a_return_sensor(hass, entry, controme, temps):
    """Newer firmware describes the return sensors as "Hülsenfühler <room>" (issue 38)."""
    sensor = room(temps, 11)["sensoren"][1]
    sensor["beschreibung"] = "Hülsenfühler Room 11"
    await setup_entry(hass, entry)
    state = hass.states.get("sensor.controme_room_11_return")
    assert state.state == "34.31"
    assert "Hülsenfühler Room 11" in state.name
    assert state.attributes["device_class"] == "temperature"
    registered = er.async_get(hass).async_get("sensor.controme_room_11_return")
    assert registered.unique_id == f"1_1_11_return_{sensor['name']}"
    # Not a second time as further room sensor
    assert hass.states.get(f"sensor.controme_room_11_sensor_{sensor['name']}") is None


async def test_sleeve_sensor_with_a_quantity_stays_a_room_sensor(hass, entry, controme, temps):
    """Earlier versions created it as further room sensor; its entity and history stay."""
    sensor = room(temps, 11)["sensoren"][1]
    sensor["beschreibung"] = "Hülsenfühler Temperatur Room 11"
    await setup_entry(hass, entry)
    assert hass.states.get("sensor.controme_room_11_return") is None
    registered = er.async_get(hass).async_get(f"sensor.controme_room_11_sensor_{sensor['name']}")
    assert registered.unique_id == f"1_1_11_sensor_{sensor['name']}"


@pytest.mark.parametrize(
    ("options", "valve", "on", "off", "attribute"),
    [
        ({"relay_outputs": True}, "50.0", "100.0", "0.0", {"12": 100, "13": 0}),
        ({}, "0.5", "1.0", "0.0", {"12": 1, "13": 0}),
    ],
)
async def test_relay_outputs_option(hass, entry, controme, options, valve, on, off, attribute):
    controme.set("outs", json=outs({(1, 10): {" 12": 1, "13": 0}}))
    hass.config_entries.async_update_entry(entry, options=options)
    await setup_entry(hass, entry)
    assert _state(hass, VALVE) == valve
    assert hass.states.get(VALVE).attributes["outputs"] == attribute
    assert _state(hass, "sensor.controme_room_10_output_12") == on
    assert _state(hass, "sensor.controme_room_10_output_13") == off

    # Values in percent are not touched by the option
    controme.set("outs", json=outs({(1, 10): {" 12": 40, "13": 0}}))
    await refresh(hass, entry)
    assert _state(hass, VALVE) == "20.0"


# --- return sensors chosen in the options ---------------------------------------------

SENSOR_5 = "28_00_00_00_00_00_00_05"


def _registered(hass, entry) -> dict:
    return {
        item.unique_id: item.entity_id
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }


async def test_chosen_return_sensor_only_adds_its_entity(hass, loaded_entry):
    """The unique ID is built like that of a recognized one, all others stay the same."""
    before = _registered(hass, loaded_entry)
    # SENSOR_2 is recognized by its description already, choosing it changes nothing
    hass.config_entries.async_update_entry(loaded_entry, options={"return_sensors": [SENSOR_5, SENSOR_2]})
    await hass.config_entries.async_reload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert _registered(hass, loaded_entry) == {
        **before, f"1_1_11_return_{SENSOR_5}": "sensor.controme_room_11_return"}
    state = hass.states.get("sensor.controme_room_11_return")
    assert state.state == "34.31"
    assert "Sensor 5 Room 11" in state.name
    assert state.attributes["device_class"] == "temperature"


async def test_further_sensor_chosen_as_return_sensor_and_back(hass, entry, controme, temps):
    """There is only one active entity; the other one stays registered with its history."""
    room(temps, 11)["sensoren"][1]["beschreibung"] = "Temperatur Boden"
    further = f"sensor.controme_room_11_sensor_{SENSOR_5}"
    chosen = "sensor.controme_room_11_return"
    await setup_entry(hass, entry)
    assert _state(hass, further) == "34.31"
    assert hass.states.get(chosen) is None

    for options, active, inactive in (
        ({"return_sensors": [SENSOR_5]}, chosen, further), ({}, further, chosen),
    ):
        hass.config_entries.async_update_entry(entry, options=options)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert _state(hass, active) == "34.31"
        assert _state(hass, inactive) == "unavailable"
        registered = _registered(hass, entry)
        assert registered[f"1_1_11_sensor_{SENSOR_5}"] == further
        assert registered[f"1_1_11_return_{SENSOR_5}"] == chosen


async def test_room_temperature_sensor_is_never_a_chosen_return_sensor(hass, entry, controme):
    hass.config_entries.async_update_entry(entry, options={"return_sensors": ["28_00_00_00_00_00_00_04"]})
    await setup_entry(hass, entry)
    assert hass.states.get("sensor.controme_room_11_return") is None


@pytest.mark.parametrize("value", [None, {"a": 1}, "kein Sensor vorhanden"])
async def test_chosen_return_sensor_without_a_usable_value(hass, entry, controme, temps, value):
    """Malformed sensors do not stop the setup of the others."""
    sensors = room(temps, 11)["sensoren"]
    sensors[1]["wert"] = value
    sensors += [None, "text", {"beschreibung": {"a": 1}}, {"name": {"a": 1}, "beschreibung": 5}]
    hass.config_entries.async_update_entry(entry, options={"return_sensors": [SENSOR_5]})
    await setup_entry(hass, entry)
    assert _state(hass, "sensor.controme_room_11_return") == "unavailable"
    assert _state(hass, "sensor.controme_room_11_temperature") == "21.62"
    assert _state(hass, "sensor.controme_kuche_flur_return") == "32.69"
