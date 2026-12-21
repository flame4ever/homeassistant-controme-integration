"""The WebSocket commands of the panel: its configuration and its checked write paths."""
import copy

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.controme.const import DOMAIN
from custom_components.controme.websocket import allowed_entities, hidden_entities, reset_target

from .conftest import (
    ENTRY_DATA,
    PASSWORD,
    ROOM_10,
    ROOM_11,
    USER,
    Controme,
    refresh,
    room,
    setup_entry,
    write_url,
)

CREDENTIALS = {"user": USER, "password": PASSWORD}
ROOMS = "panel_write_entities"
HIDDEN = "panel_hidden_entities"
HIDDEN_FLOORS = "panel_hidden_floors"
EMPTY_WEEK = [[] for _ in range(7)]
WEEK = [[{"time": "06:00", "temperature": 21.0}], *EMPTY_WEEK[1:]]


@pytest.fixture
async def client(hass, hass_ws_client):
    return await hass_ws_client(hass)


async def _send(client, command: str, **data) -> dict:
    await client.send_json_auto_id({"type": f"controme/panel/{command}", **data})
    return await client.receive_json()


def _refused(message: dict, key: str) -> None:
    assert message["success"] is False
    # Raised outside of a service call, Home Assistant reports it with this code
    assert message["error"]["code"] == "home_assistant_error"
    assert message["error"]["translation_domain"] == DOMAIN
    assert message["error"]["translation_key"] == key


def _registry_id(hass, entity_id: str) -> str:
    return er.async_get(hass).async_get(entity_id).id


async def _allow(hass, entry, rooms: list[str]) -> None:
    """Store the rooms the panel may change, before the entry is set up or with a reload."""
    hass.config_entries.async_update_entry(entry, options={ROOMS: rooms})
    await hass.async_block_till_done()


# --- configuration --------------------------------------------------------------------

async def test_config_without_a_choice_allows_every_room(hass, loaded_entry, client):
    message = await _send(client, "config")
    assert message["success"] is True
    assert message["result"] == {"write_entities": sorted(hass.states.async_entity_ids("climate")), "hidden_entities": []}
    assert len(message["result"]["write_entities"]) == 11


async def test_config_without_entries(hass, client):
    assert await async_setup_component(hass, DOMAIN, {})
    assert (await _send(client, "config"))["result"] == {"write_entities": [], "hidden_entities": []}
    assert (await _send(client, "schedules"))["result"] == {"schedules": {}}


async def test_config_with_a_stored_choice(hass, loaded_entry, client):
    foreign = er.async_get(hass).async_get_or_create("climate", "other", "x1")
    sensor_id = _registry_id(hass, "sensor.controme_room_10_target")
    await _allow(hass, loaded_entry, [
        _registry_id(hass, ROOM_10),
        # A choice of an earlier version by entity ID
        ROOM_11,
        # Not a room of this entry
        foreign.id, foreign.entity_id, sensor_id, "climate.gone", "0123456789abcdef",
    ])
    assert (await _send(client, "config"))["result"] == {"write_entities": [ROOM_10, ROOM_11], "hidden_entities": []}

    await _allow(hass, loaded_entry, [])
    assert (await _send(client, "config"))["result"] == {"write_entities": [], "hidden_entities": []}


async def test_config_follows_a_renamed_entity(hass, loaded_entry, client):
    await _allow(hass, loaded_entry, [_registry_id(hass, ROOM_10)])
    er.async_get(hass).async_update_entity(ROOM_10, new_entity_id="climate.bad")
    await hass.async_block_till_done()
    assert (await _send(client, "config"))["result"] == {"write_entities": ["climate.bad"], "hidden_entities": []}


async def test_config_of_several_entries_only_loaded_ones(hass, loaded_entry, client, aioclient_mock):
    Controme(aioclient_mock, [{"id": 1, "etagenname": "Floor 1", "raeume": [
        {"id": 10, "name": "Second house", "temperatur": 20.0, "solltemperatur": 19.0},
    ]}], house="2")
    second = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "haus_id": "2"})
    second.add_to_hass(hass)
    await setup_entry(hass, second)
    # A room of the other entry in the choice of this one does not count
    await _allow(hass, loaded_entry, [_registry_id(hass, ROOM_10), _registry_id(hass, "climate.controme_second_house")])

    both = (await _send(client, "config"))["result"]["write_entities"]
    assert both == [ROOM_10, "climate.controme_second_house"]
    assert allowed_entities(hass, loaded_entry) == [ROOM_10]

    assert await hass.config_entries.async_unload(second.entry_id)
    await hass.async_block_till_done()
    assert (await _send(client, "config"))["result"] == {"write_entities": [ROOM_10], "hidden_entities": []}
    assert (await _send(client, "schedules"))["result"] == {"schedules": {}}


# --- hidden rooms and floors ----------------------------------------------------------

async def _hide(hass, entry, rooms=(), floors=()) -> None:
    options = {}
    if rooms:
        options[HIDDEN] = list(rooms)
    if floors:
        options[HIDDEN_FLOORS] = list(floors)
    hass.config_entries.async_update_entry(entry, options=options)
    await hass.async_block_till_done()


async def test_config_lists_hidden_rooms(hass, loaded_entry, client):
    foreign = er.async_get(hass).async_get_or_create("climate", "other", "x1")
    await _hide(hass, loaded_entry, rooms=[
        _registry_id(hass, ROOM_11),
        # Not a room of this entry
        foreign.id, foreign.entity_id, _registry_id(hass, "sensor.controme_room_10_target"), "gone",
    ])
    result = (await _send(client, "config"))["result"]
    assert result["hidden_entities"] == [ROOM_11]
    # Hiding changes nothing about what the panel may write to
    assert len(result["write_entities"]) == 11
    assert ROOM_11 in result["write_entities"]

    # A renamed entity stays hidden
    er.async_get(hass).async_update_entity(ROOM_11, new_entity_id="climate.renamed")
    await hass.async_block_till_done()
    assert (await _send(client, "config"))["result"]["hidden_entities"] == ["climate.renamed"]


async def test_config_lists_the_rooms_of_hidden_floors(hass, loaded_entry, client, controme):
    # Floor IDs are stored as text; an unknown floor hides nothing
    await _hide(hass, loaded_entry, rooms=[_registry_id(hass, ROOM_10)], floors=["3", "99"])
    hidden = (await _send(client, "config"))["result"]["hidden_entities"]
    assert hidden == sorted([ROOM_10, *(f"climate.controme_room_{number}" for number in (2, 3, 4, 5))])

    # A room that is added to a hidden floor later is hidden too
    temps = copy.deepcopy(controme.reads["temps"]["json"])
    floor_3 = next(floor for floor in temps if floor["id"] == 3)
    floor_3["raeume"].append({"id": 77, "name": "Room 77", "temperatur": 20.0, "solltemperatur": 19.0})
    controme.set("temps", json=temps)
    await refresh(hass, loaded_entry)
    assert hass.states.get("climate.controme_room_77") is not None
    assert "climate.controme_room_77" in hidden_entities(hass, loaded_entry)


async def test_hidden_rooms_of_several_entries(hass, loaded_entry, client, aioclient_mock):
    Controme(aioclient_mock, [{"id": 1, "etagenname": "Floor 1", "raeume": [
        {"id": 10, "name": "Second house", "temperatur": 20.0, "solltemperatur": 19.0},
    ]}], house="2")
    second = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "haus_id": "2"})
    second.add_to_hass(hass)
    await setup_entry(hass, second)
    # Floor 1 of the second house only, the floor 1 of the first house stays
    await _hide(hass, second, floors=["1"])
    assert (await _send(client, "config"))["result"]["hidden_entities"] == ["climate.controme_second_house"]
    assert hidden_entities(hass, loaded_entry) == []


# --- temporary temperature ------------------------------------------------------------

async def test_set_temporary_temperature(hass, loaded_entry, controme, client):
    message = await _send(client, "set_temporary_temperature", entity_id=ROOM_10, temperature=24.5, duration=120)
    assert message["success"] is True
    assert controme.posts == [(write_url("ziel", 10), {"ziel": "24.5", "duration": "120", **CREDENTIALS})]
    attributes = hass.states.get(ROOM_10).attributes
    assert attributes["temperature"] == 24.5
    assert attributes["raise_previous_target"] == 22.0


@pytest.mark.parametrize(
    "data",
    [
        {"temperature": 31, "duration": 60},
        {"temperature": 21.3, "duration": 60},
        {"temperature": "warm", "duration": 60},
        {"temperature": 21, "duration": 0},
        {"temperature": 21, "duration": 1441},
        {"temperature": 21},
        {"duration": 60},
        {"temperature": 21, "duration": 60, "extra": 1},
    ],
)
async def test_set_temporary_temperature_invalid_message(hass, loaded_entry, controme, client, data):
    message = await _send(client, "set_temporary_temperature", entity_id=ROOM_10, **data)
    assert message["success"] is False
    assert message["error"]["code"] == "invalid_format"
    assert controme.posts == []


async def test_writes_are_refused_for_everything_but_an_allowed_room(hass, loaded_entry, controme, client):
    foreign = er.async_get(hass).async_get_or_create("climate", "other", "x1").entity_id
    hass.states.async_set(foreign, "heat", {"temperature": 20})
    await _allow(hass, loaded_entry, [_registry_id(hass, ROOM_10)])

    for entity_id, key in (
        (foreign, "panel_not_a_room"),
        ("climate.unknown", "panel_not_a_room"),
        ("sensor.controme_room_10_target", "panel_not_a_room"),
        (ROOM_11, "panel_write_not_allowed"),
    ):
        for command, data in (
            ("set_temporary_temperature", {"temperature": 24, "duration": 60}),
            ("reset_temporary_temperature", {"temperature": 22}),
            ("keep_temporary_temperature", {"temperature": 22}),
            ("save_schedule", {"enabled": True, "days": WEEK}),
        ):
            _refused(await _send(client, command, entity_id=entity_id, **data), key)
    assert controme.posts == []
    assert (await _send(client, "schedules"))["result"] == {"schedules": {}}

    # The allowed room works
    message = await _send(client, "set_temporary_temperature", entity_id=ROOM_10, temperature=24, duration=60)
    assert message["success"] is True
    assert len(controme.posts) == 1


async def test_write_is_refused_while_the_room_is_unavailable(hass, loaded_entry, controme, client):
    """An entity service skips unavailable entities silently, that would look like a success."""
    controme.set("temps", status=500)
    await refresh(hass, loaded_entry)
    assert hass.states.get(ROOM_10).state == "unavailable"
    message = await _send(client, "set_temporary_temperature", entity_id=ROOM_10, temperature=24, duration=60)
    _refused(message, "panel_room_unavailable")
    assert controme.posts == []


async def test_write_is_refused_while_the_entry_is_not_loaded(hass, loaded_entry, controme, client):
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    message = await _send(client, "set_temporary_temperature", entity_id=ROOM_10, temperature=24, duration=60)
    _refused(message, "panel_entry_not_loaded")
    _refused(await _send(client, "save_schedule", entity_id=ROOM_10, enabled=True, days=WEEK), "panel_entry_not_loaded")
    assert controme.posts == []


async def test_write_errors_reach_the_panel(hass, loaded_entry, controme, client):
    controme.set_write(status=500)
    message = await _send(client, "set_temporary_temperature", entity_id=ROOM_10, temperature=24, duration=60)
    assert message["success"] is False
    assert message["error"]["code"] == "home_assistant_error"
    assert message["error"]["translation_key"] == "write_failed"
    assert message["error"]["translation_placeholders"] == {"error": "HTTP 500"}


# --- end of a temporary temperature ---------------------------------------------------

async def test_reset_temporary_temperature(hass, loaded_entry, controme, client):
    await _send(client, "set_temporary_temperature", entity_id=ROOM_10, temperature=24, duration=60)
    # The panel confirms the value to return to; another value means the state changed meanwhile
    _refused(await _send(client, "reset_temporary_temperature", entity_id=ROOM_10, temperature=21.5), "panel_value_changed")
    assert len(controme.posts) == 1

    message = await _send(client, "reset_temporary_temperature", entity_id=ROOM_10, temperature=22)
    assert message["success"] is True
    assert controme.posts[-1] == (write_url("soll", 10), {"soll": "22.0", **CREDENTIALS})
    attributes = hass.states.get(ROOM_10).attributes
    assert attributes["temperature"] == 22.0
    assert "raise_until" not in attributes


async def test_reset_to_the_permanent_target_off_the_grid(hass, entry, controme, temps, hass_ws_client):
    """Controme may report a permanent target that no input of the panel could hold."""
    room(temps, 10).update(is_temporary_mode=True, solltemperatur=25.0, perm_solltemperatur=20.37)
    await setup_entry(hass, entry)
    # The client only after the setup: its start freezes the routes of the test server
    client = await hass_ws_client(hass)
    message = await _send(client, "reset_temporary_temperature", entity_id=ROOM_10, temperature="20.37")
    assert message["success"] is True
    assert controme.posts == [(write_url("soll", 10), {"soll": "20.37", **CREDENTIALS})]


async def test_reset_without_anything_to_return_to(hass, loaded_entry, controme, client):
    _refused(await _send(client, "reset_temporary_temperature", entity_id=ROOM_10, temperature=22), "panel_value_changed")
    message = await _send(client, "reset_temporary_temperature", entity_id=ROOM_10, temperature="warm")
    assert message["error"]["code"] == "invalid_format"
    assert controme.posts == []


def test_reset_target_order():
    assert reset_target({"schedule_return_target": 19.0, "permanent_target_temperature": 20.0,
                         "raise_previous_target": 21.0}) == 19.0
    assert reset_target({"schedule_return_target": None, "permanent_target_temperature": 20.0,
                         "raise_previous_target": 21.0}) == 20.0
    assert reset_target({"raise_previous_target": 21.0}) == 21.0
    assert reset_target({}) is None


# --- keeping a temporary temperature --------------------------------------------------

async def test_keep_temporary_temperature_of_a_raise(hass, loaded_entry, controme, temps, client):
    await _send(client, "set_temporary_temperature", entity_id=ROOM_10, temperature=24, duration=60)
    _refused(await _send(client, "keep_temporary_temperature", entity_id=ROOM_10, temperature=23.5), "panel_value_changed")
    assert len(controme.posts) == 1

    room(temps, 10)["solltemperatur"] = 24.0
    message = await _send(client, "keep_temporary_temperature", entity_id=ROOM_10, temperature=24)
    assert message["success"] is True
    # The running value becomes the permanent target
    assert controme.posts[-1] == (write_url("soll", 10), {"soll": "24.0", **CREDENTIALS})
    attributes = hass.states.get(ROOM_10).attributes
    assert attributes["temperature"] == 24.0
    assert "raise_until" not in attributes


async def test_keep_temporary_temperature_reported_by_controme(hass, entry, controme, temps, hass_ws_client):
    room(temps, 10).update(is_temporary_mode=True, solltemperatur=25.0, perm_solltemperatur=20.0)
    await setup_entry(hass, entry)
    # The client only after the setup: its start freezes the routes of the test server
    client = await hass_ws_client(hass)
    message = await _send(client, "keep_temporary_temperature", entity_id=ROOM_10, temperature=25)
    assert message["success"] is True
    assert controme.posts == [(write_url("soll", 10), {"soll": "25.0", **CREDENTIALS})]


async def test_keep_without_a_temporary_temperature(hass, entry, controme, temps, hass_ws_client):
    room(temps, 11)["solltemperatur"] = None
    await setup_entry(hass, entry)
    # The client only after the setup: its start freezes the routes of the test server
    client = await hass_ws_client(hass)
    _refused(await _send(client, "keep_temporary_temperature", entity_id=ROOM_10, temperature=22), "panel_no_temporary")
    # A room without any target
    _refused(await _send(client, "keep_temporary_temperature", entity_id=ROOM_11, temperature=22), "panel_no_temporary")
    assert controme.posts == []


# --- schedules ------------------------------------------------------------------------

async def test_save_and_read_schedules(hass, loaded_entry, controme, client, hass_storage):
    days = [
        [{"time": "22:00", "temperature": "18"}, {"time": "06:00", "temperature": 21}],
        *EMPTY_WEEK[1:],
    ]
    message = await _send(client, "save_schedule", entity_id=ROOM_10, enabled=True, days=days)
    assert message["success"] is True
    stored = {
        "enabled": True,
        # Sorted by time, temperatures as numbers
        "days": [[{"time": "06:00", "temperature": 21.0}, {"time": "22:00", "temperature": 18.0}], *EMPTY_WEEK[1:]],
    }
    assert (await _send(client, "schedules"))["result"] == {"schedules": {ROOM_10: stored}}
    assert hass_storage[f"controme.schedules.{loaded_entry.entry_id}"]["data"] == {
        "rooms": {"1_1_10_climate": stored}
    }
    # Saving sends nothing to Controme
    assert controme.posts == []
    assert hass.states.get(ROOM_10).attributes["schedule_enabled"] is True

    assert (await _send(client, "save_schedule", entity_id=ROOM_10, enabled=False, days=days))["success"] is True
    assert (await _send(client, "schedules"))["result"]["schedules"][ROOM_10]["enabled"] is False
    assert hass.states.get(ROOM_10).attributes["schedule_enabled"] is False

    # A week without switching points removes the schedule
    assert (await _send(client, "save_schedule", entity_id=ROOM_10, enabled=True, days=EMPTY_WEEK))["success"] is True
    assert (await _send(client, "schedules"))["result"] == {"schedules": {}}
    assert hass_storage[f"controme.schedules.{loaded_entry.entry_id}"]["data"] == {"rooms": {}}
    assert "schedule_enabled" not in hass.states.get(ROOM_10).attributes


@pytest.mark.parametrize(
    "data",
    [
        {"enabled": "yes", "days": WEEK},
        {"enabled": 1, "days": WEEK},
        {"days": WEEK},
        {"enabled": True},
        {"enabled": True, "days": WEEK[:6]},
        {"enabled": True, "days": "monday"},
        {"enabled": True, "days": [None, *EMPTY_WEEK[1:]]},
        {"enabled": True, "days": [[{"time": "6:00", "temperature": 21}], *EMPTY_WEEK[1:]]},
        {"enabled": True, "days": [[{"time": "24:00", "temperature": 21}], *EMPTY_WEEK[1:]]},
        {"enabled": True, "days": [[{"time": 600, "temperature": 21}], *EMPTY_WEEK[1:]]},
        {"enabled": True, "days": [[{"time": "06:00", "temperature": 31}], *EMPTY_WEEK[1:]]},
        {"enabled": True, "days": [[{"time": "06:00"}], *EMPTY_WEEK[1:]]},
        {"enabled": True, "days": [["06:00"], *EMPTY_WEEK[1:]]},
        {"enabled": True, "days": [[{"time": "06:00", "temperature": 21, "scene": 3}], *EMPTY_WEEK[1:]]},
        {"enabled": True, "days": [[{"time": "06:00", "temperature": 21}] * 2, *EMPTY_WEEK[1:]]},
        {"enabled": True, "days": [[{"time": f"{hour:02d}:00", "temperature": 21} for hour in range(13)], *EMPTY_WEEK[1:]]},
    ],
)
async def test_save_schedule_invalid_message(hass, loaded_entry, client, data):
    message = await _send(client, "save_schedule", entity_id=ROOM_10, **data)
    assert message["success"] is False
    assert message["error"]["code"] == "invalid_format"
    assert (await _send(client, "schedules"))["result"] == {"schedules": {}}


async def test_save_schedule_without_a_schedule_manager(hass, loaded_entry, client):
    """Refused instead of failing if the entry holds no schedules."""
    loaded_entry.runtime_data.schedule_manager = None
    _refused(await _send(client, "save_schedule", entity_id=ROOM_10, enabled=True, days=WEEK), "panel_entry_not_loaded")
    assert (await _send(client, "schedules"))["result"] == {"schedules": {}}


async def test_keep_sets_the_permanent_target_with_the_temporary_option(hass, entry, controme, temps, hass_ws_client):
    """climate.set_temperature would start a new temporary value here, "keep" must not."""
    hass.config_entries.async_update_entry(entry, options={"set_temperature_mode": "temporary", "temporary_duration": 30})
    await setup_entry(hass, entry)
    client = await hass_ws_client(hass)
    await _send(client, "set_temporary_temperature", entity_id=ROOM_10, temperature=24, duration=60)
    room(temps, 10)["solltemperatur"] = 24.0
    message = await _send(client, "keep_temporary_temperature", entity_id=ROOM_10, temperature=24)
    assert message["success"] is True
    assert controme.posts[-1] == (write_url("soll", 10), {"soll": "24.0", **CREDENTIALS})
    assert "raise_until" not in hass.states.get(ROOM_10).attributes
