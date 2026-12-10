"""Climate entities: what they show, what they send to Controme, how writes fail."""
from datetime import timedelta
import json

import aiohttp
import pytest
import voluptuous as vol
from homeassistant.components.climate import HVACMode
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.controme.api import ContromeAuthError
from custom_components.controme.const import DOMAIN

from .conftest import (
    ENTRY_DATA,
    PASSWORD,
    ROOM_10,
    ROOM_11,
    USER,
    Controme,
    entity,
    outs,
    refresh,
    room,
    setup_entry,
    write_url,
)

CREDENTIALS = {"user": USER, "password": PASSWORD}
ROOM_10_LABEL = "Floor 1 / Room 10"
SCENES = [
    {"id": 3, "Name": "Eco", "raeume": [{"name": ROOM_10_LABEL, "active": False}]},
    {"id": 4, "name": "Away", "raeume": [{"name": ROOM_10_LABEL}, {"name": "Floor 1 / Room 11"}]},
    {"id": "5", "raeume": [{"name": "floor 1  /  room 11"}]},
]


def _attributes(hass, entity_id: str = ROOM_10) -> dict:
    return hass.states.get(entity_id).attributes


async def _set_temperature(hass, temperature: float, entity_id: str = ROOM_10) -> None:
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": entity_id, "temperature": temperature}, blocking=True
    )


async def _raise(hass, temperature: float, duration: int | None = 60, entity_id: str = ROOM_10) -> None:
    data = {"entity_id": entity_id, "temperature": temperature}
    if duration is not None:
        data["duration"] = duration
    await hass.services.async_call(DOMAIN, "set_temporary_temperature", data, blocking=True)


async def _reset(hass, entity_id: str = ROOM_10) -> None:
    await hass.services.async_call(
        DOMAIN, "reset_temporary_temperature", {"entity_id": entity_id}, blocking=True
    )


async def _scene(hass, scene_id: int, duration: int | None = None, entity_id: str = ROOM_10) -> None:
    data = {"entity_id": entity_id, "scene_id": scene_id}
    if duration is not None:
        data["duration"] = duration
    await hass.services.async_call(DOMAIN, "activate_scene", data, blocking=True)


async def _pass(hass, freezer, seconds: float) -> None:
    """Let time pass and run what became due."""
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


# --- what a room shows ----------------------------------------------------------------

async def test_state_and_attributes(hass, loaded_entry):
    state = hass.states.get(ROOM_10)
    assert state.state == "heat"
    assert state.name == "Room 10"
    attributes = state.attributes
    assert attributes["current_temperature"] == 21.9
    assert attributes["temperature"] == 22.0
    assert attributes["current_humidity"] == 59.3
    assert attributes["min_temp"] == 5
    assert attributes["max_temp"] == 30
    assert attributes["target_temp_step"] == 0.5
    assert attributes["hvac_modes"] == ["heat"]
    assert attributes["floor_id"] == 1
    assert attributes["room_id"] == 10
    assert attributes["floor_index"] == 0
    assert attributes["floor_name"] == "Floor 1"
    assert attributes["scenes"] == []
    # Only reported by some firmwares or known later
    for missing in ("hvac_action", "temporary_mode", "temporary_until", "permanent_target_temperature",
                    "room_icon", "outputs", "raise_until", "schedule_enabled"):
        assert attributes.get(missing) is None
    assert _attributes(hass, "climate.controme_room_6")["floor_index"] == 1

    registered = er.async_get(hass).async_get(ROOM_10)
    assert registered.unique_id == "1_1_10_climate"
    assert len(hass.states.async_entity_ids("climate")) == 11


@pytest.mark.parametrize(
    ("betriebsart", "expected"),
    [
        ("heating", "heat"), ("Heating", "heat"), (" COOLING ", "cool"), ("off", "off"), ("on", "heat"),
        # The integers follow the IP-Symcon module: 0 = cooling, 1 = off, 2 = heating, 3 = on
        (0, "cool"), (1, "off"), (2, "heat"), (3, "heat"),
        ("0", "cool"), ("1", "off"), ("2", "heat"), ("3", "heat"),
        # Unknown values count as heating
        (4, "heat"), ("auto", "heat"), (True, "heat"), (False, "heat"), ([1], "heat"), (None, "heat"),
    ],
)
async def test_hvac_mode_follows_betriebsart(hass, entry, controme, temps, betriebsart, expected):
    room(temps, 10)["betriebsart"] = betriebsart
    await setup_entry(hass, entry)
    state = hass.states.get(ROOM_10)
    assert state.state == expected
    # The mode cannot be switched from Home Assistant, so only the current one is offered
    assert state.attributes["hvac_modes"] == [expected]


@pytest.mark.parametrize(
    ("betriebsart", "ausgang", "expected"),
    [
        ("heating", {"1": 0, "2": 35}, "heating"),
        ("heating", {"1": 0, "2": "0"}, "idle"),
        ("cooling", {"1": 1}, "cooling"),
        ("cooling", {"1": 0}, "idle"),
        ("off", {"1": 100}, "off"),
        ("heating", {"1": "n/a", "2": None}, None),
        ("heating", {}, None),
        ("heating", "broken", None),
    ],
)
async def test_hvac_action_from_outputs(hass, entry, controme, betriebsart, ausgang, expected, temps):
    room(temps, 10)["betriebsart"] = betriebsart
    controme.set("outs", json=outs({(1, 10): ausgang}))
    await setup_entry(hass, entry)
    assert _attributes(hass).get("hvac_action") == expected


async def test_outputs_and_icon_attributes(hass, entry, controme):
    controme.set("outs", json=outs({(1, 10): {" 6": 40, "7 ": 0}}))
    controme.set("rooms", json=[{"id": 1, "raeume": [{"id": 10, "icon": "sofa"}, {"id": 11, "icon": ""}]}])
    await setup_entry(hass, entry)
    assert _attributes(hass)["outputs"] == {"6": 40, "7": 0}
    assert _attributes(hass)["room_icon"] == "sofa"
    assert "outputs" not in _attributes(hass, ROOM_11)
    assert "room_icon" not in _attributes(hass, ROOM_11)


async def test_temporary_attributes_when_reported(hass, entry, controme, temps):
    room(temps, 10).update(
        is_temporary_mode="true", mode_end_datetime="2026-12-24 18:30:00", perm_solltemperatur="20.5"
    )
    room(temps, 11).update(is_temporary_mode=False, mode_end_datetime="", perm_solltemperatur=None)
    room(temps, 6).update(is_temporary_mode="no", mode_end_datetime="tomorrow")
    await setup_entry(hass, entry)

    attributes = _attributes(hass)
    assert attributes["temporary_mode"] is True
    assert attributes["permanent_target_temperature"] == 20.5
    until = attributes["temporary_until"]
    assert until.tzinfo is not None
    assert until.strftime("%Y-%m-%d %H:%M:%S") == "2026-12-24 18:30:00"
    assert until.utcoffset() == dt_util.now().tzinfo.utcoffset(until.replace(tzinfo=None))

    attributes = _attributes(hass, ROOM_11)
    assert attributes["temporary_mode"] is False
    assert attributes["temporary_until"] is None
    assert attributes["permanent_target_temperature"] is None
    attributes = _attributes(hass, "climate.controme_room_6")
    assert attributes["temporary_mode"] is False
    assert attributes["temporary_until"] is None


async def test_room_that_controme_no_longer_reports(hass, loaded_entry, controme, temps):
    gone = temps[0]["raeume"].pop(0)
    assert gone["id"] == 10
    await refresh(hass, loaded_entry)
    assert hass.states.get(ROOM_10).state == "unavailable"
    assert hass.states.get(ROOM_11).state == "heat"

    gone["solltemperatur"] = 19.0
    temps[0]["raeume"].insert(0, gone)
    await refresh(hass, loaded_entry)
    assert hass.states.get(ROOM_10).state == "heat"
    assert _attributes(hass)["temperature"] == 19.0


async def test_room_that_controme_reports_later(hass, loaded_entry, controme, temps):
    temps[0]["raeume"].append(
        {"id": 77, "name": "Wintergarten", "temperatur": 18.0, "solltemperatur": 17.5, "betriebsart": "off"}
    )
    await refresh(hass, loaded_entry)
    state = hass.states.get("climate.controme_wintergarten")
    assert state.state == "off"
    assert state.attributes["temperature"] == 17.5
    assert er.async_get(hass).async_get("climate.controme_wintergarten").unique_id == "1_1_77_climate"
    assert len(hass.states.async_entity_ids("climate")) == 12


async def test_update_fails_and_recovers(hass, loaded_entry, controme, temps):
    controme.set("temps", status=500)
    await refresh(hass, loaded_entry)
    assert hass.states.get(ROOM_10).state == "unavailable"
    controme.set("temps", json=temps)
    await refresh(hass, loaded_entry)
    assert hass.states.get(ROOM_10).state == "heat"


# --- target temperature ---------------------------------------------------------------

async def test_set_temperature(hass, loaded_entry, controme, temps):
    reads = controme.gets("temps")
    room(temps, 10)["solltemperatur"] = 20.5
    await _set_temperature(hass, 20.5)
    await hass.async_block_till_done()

    assert controme.posts == [(write_url("soll", 10), {"soll": "20.5", **CREDENTIALS})]
    headers = next(call[3] for call in controme.mock.mock_calls if call[0].lower() == "post")
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert _attributes(hass)["temperature"] == 20.5
    # The other entities get the new value with the refresh right after the write
    assert controme.gets("temps") == reads + 1
    assert hass.states.get("sensor.controme_room_10_target").state == "20.5"
    assert _attributes(hass, ROOM_11)["temperature"] == 22.0


async def test_set_temperature_whole_number_is_sent_as_float(hass, loaded_entry, controme):
    await _set_temperature(hass, 21)
    assert controme.posts[0][1]["soll"] == "21.0"


async def test_set_temperature_without_a_temperature_sends_nothing(hass, loaded_entry, controme):
    await entity(hass, ROOM_10).async_set_temperature()
    assert controme.posts == []


async def test_set_temperature_with_a_path_prefix(hass, aioclient_mock, temps):
    base = "https://controme.test:8443/heating"
    system = Controme(aioclient_mock, temps, base=base)
    entry = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "api_url": base})
    entry.add_to_hass(hass)
    await setup_entry(hass, entry)
    await _set_temperature(hass, 18.5)
    assert system.posts == [(f"{base}/set/json/v1/1/soll/10/", {"soll": "18.5", **CREDENTIALS})]


@pytest.mark.parametrize("status", [401, 403])
async def test_refused_credentials_start_reauth(hass, loaded_entry, controme, status):
    controme.set_write(status=status, text="forbidden")
    with pytest.raises(ContromeAuthError) as error:
        await _set_temperature(hass, 20.5)
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == "auth_failed"
    await hass.async_block_till_done()

    # The value in Home Assistant stays
    assert _attributes(hass)["temperature"] == 22.0
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == SOURCE_REAUTH
    assert flow["context"]["entry_id"] == loaded_entry.entry_id
    assert flow["step_id"] == "reauth_confirm"


@pytest.mark.parametrize(
    ("answer", "detail"),
    [
        ({"status": 500, "text": "boom"}, "HTTP 500"),
        ({"status": 400, "text": "bad"}, "HTTP 400"),
        ({"exc": aiohttp.ClientConnectionError("down")}, "ClientConnectionError"),
        ({"exc": TimeoutError()}, "TimeoutError"),
    ],
)
async def test_failed_write(hass, loaded_entry, controme, answer, detail):
    controme.set_write(**answer)
    with pytest.raises(HomeAssistantError) as error:
        await _set_temperature(hass, 20.5)
    assert not isinstance(error.value, ContromeAuthError)
    assert error.value.translation_key == "write_failed"
    assert error.value.translation_placeholders == {"error": detail}
    assert _attributes(hass)["temperature"] == 22.0
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_hvac_mode_cannot_be_switched(hass, loaded_entry, controme):
    # The current mode does nothing
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": ROOM_10, "hvac_mode": "heat"}, blocking=True
    )
    # Another mode is not offered, so Home Assistant refuses it
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "climate", "set_hvac_mode", {"entity_id": ROOM_10, "hvac_mode": "cool"}, blocking=True
        )
    # And the entity refuses it by itself, translated
    with pytest.raises(ServiceValidationError) as error:
        await entity(hass, ROOM_10).async_set_hvac_mode(HVACMode.COOL)
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == "hvac_mode_not_supported"
    assert error.value.translation_placeholders == {"mode": "cool"}
    assert controme.posts == []
    assert hass.states.get(ROOM_10).state == "heat"


async def test_floor_without_rooms_cannot_be_written(hass, entry, controme, temps):
    """A floor without rooms is shown like a room, but has no room ID to send to."""
    temps.append({"id": 9, "etagenname": "Dach", "temperatur": 20.0, "solltemperatur": 19.0, "raeume": []})
    temps[0]["raeume"].append({"name": "Ohne ID", "temperatur": 20.0, "solltemperatur": 19.0})
    await setup_entry(hass, entry)

    for entity_id, room_id in (("climate.controme_room_9", "9"), ("climate.controme_ohne_id", "1_2")):
        assert _attributes(hass, entity_id)["temperature"] == 19.0
        for call in (
            _set_temperature(hass, 21.0, entity_id),
            _raise(hass, 21.0, 30, entity_id),
            _reset(hass, entity_id),
            _scene(hass, 3, entity_id=entity_id),
        ):
            with pytest.raises(ServiceValidationError) as error:
                await call
            assert error.value.translation_key == "not_a_room"
            assert error.value.translation_placeholders == {"room_id": room_id}
    assert controme.posts == []


async def test_services_need_a_loaded_entry(hass, loaded_entry, controme):
    room_10 = entity(hass, ROOM_10)
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    for call in (
        room_10.async_set_temporary_temperature(21.0, 30),
        room_10.async_reset_temporary_temperature(),
        room_10.async_activate_scene(3),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await call
        assert error.value.translation_key == "service_config_entry_not_loaded"
    assert controme.posts == []


# --- temporary temperature ------------------------------------------------------------

async def test_temporary_temperature(hass, loaded_entry, controme, freezer):
    reads = controme.gets("temps")
    await _raise(hass, 24.5, 90)
    assert controme.posts == [
        (write_url("ziel", 10), {"ziel": "24.5", "duration": "90", **CREDENTIALS})
    ]
    attributes = _attributes(hass)
    assert attributes["temperature"] == 24.5
    assert attributes["raise_previous_target"] == 22.0
    assert attributes["raise_until"] == (dt_util.utcnow() + timedelta(minutes=90)).isoformat()
    # Controme reports the value only after some seconds, so the refresh waits
    assert controme.gets("temps") == reads
    await _pass(hass, freezer, 11)
    assert controme.gets("temps") == reads + 1
    # Not reported yet: the value of the raise stays
    assert _attributes(hass)["temperature"] == 24.5


async def test_temporary_temperature_without_duration(hass, loaded_entry, controme):
    await _raise(hass, 24.0, None)
    assert controme.posts == [
        (write_url("ziel", 10), {"ziel": "24.0", "duration": "default", **CREDENTIALS})
    ]
    attributes = _attributes(hass)
    assert attributes["temperature"] == 24.0
    # The end is unknown, so nothing is remembered
    assert "raise_until" not in attributes
    assert "raise_previous_target" not in attributes


async def test_second_raise_keeps_the_value_before_the_first(hass, loaded_entry, controme, freezer):
    await _raise(hass, 24.0, 60)
    first_until = _attributes(hass)["raise_until"]
    await _pass(hass, freezer, 5)
    await _raise(hass, 25.0, 120)
    attributes = _attributes(hass)
    assert attributes["temperature"] == 25.0
    assert attributes["raise_previous_target"] == 22.0
    assert attributes["raise_until"] == (dt_util.utcnow() + timedelta(minutes=120)).isoformat()

    # Without a duration the end of the running raise is kept
    await _raise(hass, 26.0, None)
    attributes = _attributes(hass)
    assert attributes["temperature"] == 26.0
    assert attributes["raise_previous_target"] == 22.0
    assert attributes["raise_until"] != first_until
    assert attributes["raise_until"] == (dt_util.utcnow() + timedelta(minutes=120)).isoformat()


async def test_pending_refresh_is_replaced_and_cancelled_on_unload(hass, loaded_entry, controme, freezer):
    reads = controme.gets("temps")
    await _raise(hass, 24.0, 60)
    await _raise(hass, 24.5, 60)
    # The second raise replaced the refresh of the first one
    await _pass(hass, freezer, 11)
    assert controme.gets("temps") == reads + 1

    await _raise(hass, 25.0, 60)
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await _pass(hass, freezer, 30)
    assert controme.gets("temps") == reads + 1


async def test_raise_is_forgotten_when_controme_reports_another_value(hass, loaded_entry, controme, freezer):
    await _raise(hass, 24.0, 60)
    # Controme had no time to report the raise yet
    await _pass(hass, freezer, 20)
    await refresh(hass, loaded_entry)
    assert _attributes(hass)["temperature"] == 24.0
    assert "raise_until" in _attributes(hass)

    await _pass(hass, freezer, 15)
    await refresh(hass, loaded_entry)
    attributes = _attributes(hass)
    assert attributes["temperature"] == 22.0
    assert "raise_until" not in attributes
    assert "raise_previous_target" not in attributes


async def test_raise_stays_while_controme_reports_its_value(hass, loaded_entry, controme, temps, freezer):
    await _raise(hass, 24.0, 1)
    room(temps, 10)["solltemperatur"] = 24.0
    await _pass(hass, freezer, 180)
    await refresh(hass, loaded_entry)
    attributes = _attributes(hass)
    assert attributes["temperature"] == 24.0
    # Also after its end, until Controme reports the value it returned to
    assert attributes["raise_previous_target"] == 22.0


async def test_new_target_ends_a_raise(hass, loaded_entry, controme, temps):
    await _raise(hass, 24.0, 60)
    room(temps, 10)["solltemperatur"] = 21.0
    await _set_temperature(hass, 21.0)
    attributes = _attributes(hass)
    assert attributes["temperature"] == 21.0
    assert "raise_until" not in attributes


# --- end of a temporary temperature ---------------------------------------------------

async def test_reset_sends_the_permanent_target(hass, entry, controme, temps, freezer):
    room(temps, 10).update(is_temporary_mode=True, solltemperatur=25.0, perm_solltemperatur=20.5)
    await setup_entry(hass, entry)
    reads = controme.gets("temps")
    await _reset(hass)
    assert controme.posts == [(write_url("soll", 10), {"soll": "20.5", **CREDENTIALS})]
    assert _attributes(hass)["temperature"] == 20.5
    assert controme.gets("temps") == reads
    await _pass(hass, freezer, 11)
    assert controme.gets("temps") == reads + 1


async def test_reset_uses_the_data_of_the_last_update(hass, entry, controme, temps):
    room(temps, 10).update(is_temporary_mode=True, perm_solltemperatur=20.5)
    await setup_entry(hass, entry)
    room(temps, 10)["perm_solltemperatur"] = "19.0"
    await refresh(hass, entry)
    await _reset(hass)
    assert controme.posts[0][1]["soll"] == "19.0"


async def test_reset_without_a_temporary_temperature_sends_nothing(hass, entry, controme, temps):
    room(temps, 10).update(is_temporary_mode="false", perm_solltemperatur=20.5)
    await setup_entry(hass, entry)
    await _reset(hass)
    assert controme.posts == []
    assert _attributes(hass)["temperature"] == 22.0


@pytest.mark.parametrize("permanent", [None, "nan", "inf", "unknown"])
async def test_reset_without_a_value_to_return_to(hass, entry, controme, temps, permanent):
    if permanent is not None:
        room(temps, 10)["perm_solltemperatur"] = permanent
    await setup_entry(hass, entry)
    with pytest.raises(ServiceValidationError) as error:
        await _reset(hass)
    assert error.value.translation_key == "temporary_reset_unavailable"
    assert error.value.translation_placeholders == {"room_id": "10"}
    assert controme.posts == []


async def test_reset_of_a_raise_sends_the_value_before_it(hass, loaded_entry, controme):
    await _raise(hass, 24.0, 60)
    await _reset(hass)
    assert controme.posts[-1] == (write_url("soll", 10), {"soll": "22.0", **CREDENTIALS})
    attributes = _attributes(hass)
    assert attributes["temperature"] == 22.0
    assert "raise_until" not in attributes


async def test_reset_passes_write_errors_on(hass, loaded_entry, controme):
    await _raise(hass, 24.0, 60)
    controme.set_write(status=503)
    with pytest.raises(HomeAssistantError) as error:
        await _reset(hass)
    assert error.value.translation_key == "write_failed"
    # The raise is still remembered
    assert _attributes(hass)["temperature"] == 24.0
    assert _attributes(hass)["raise_previous_target"] == 22.0


# --- scenes ---------------------------------------------------------------------------

async def test_scenes_attribute_lists_the_scenes_of_the_room_only(hass, entry, controme):
    controme.set("temperaturszenen", json=SCENES)
    await setup_entry(hass, entry)
    assert _attributes(hass)["scenes"] == [{"id": 3, "name": "Eco"}]
    assert _attributes(hass, ROOM_11)["scenes"] == [{"id": 5, "name": "5"}]
    assert _attributes(hass, "climate.controme_room_6")["scenes"] == []


async def test_scenes_attribute_missing_while_the_list_is_unknown(hass, entry, controme):
    controme.set("temperaturszenen", status=404)
    await setup_entry(hass, entry)
    assert "scenes" not in _attributes(hass)


@pytest.mark.parametrize(
    ("duration", "expected"),
    [(None, {"room_id": "10"}), (45, {"room_id": "10", "duration": "45"})],
)
async def test_activate_scene(hass, entry, controme, freezer, duration, expected):
    controme.set("temperaturszenen", json=SCENES)
    controme.set_write(text=json.dumps({"roomlist": {"10": 19.0}, "time": 45}))
    await setup_entry(hass, entry)
    scene_reads = controme.gets("temperaturszenen")

    await _scene(hass, 3, duration)
    assert controme.posts == [(write_url("temperaturszenen", 3), {**expected, **CREDENTIALS})]
    # The list is read fresh before the write, and again with the delayed refresh
    assert controme.gets("temperaturszenen") == scene_reads + 1
    await _pass(hass, freezer, 11)
    assert controme.gets("temperaturszenen") == scene_reads + 2


@pytest.mark.parametrize("response", ["OK", "[1, 2]", "{}", '{"roomlist": [10]}', ""])
async def test_activate_scene_answer_without_room_list(hass, entry, controme, response):
    controme.set("temperaturszenen", json=SCENES)
    controme.set_write(text=response)
    await setup_entry(hass, entry)
    await _scene(hass, 3)
    assert len(controme.posts) == 1


async def test_activate_scene_applied_to_other_rooms(hass, entry, controme):
    controme.set("temperaturszenen", json=SCENES)
    controme.set_write(text=json.dumps({"roomlist": {"10": 19.0, "11": 19.0, "99": 19.0}}))
    await setup_entry(hass, entry)
    with pytest.raises(HomeAssistantError) as error:
        await _scene(hass, 3)
    assert error.value.translation_key == "scene_applied_to_other_rooms"
    assert error.value.translation_placeholders == {
        "scene_id": "3", "rooms": "Floor 1 / Room 11, Room 99",
    }


@pytest.mark.parametrize(
    ("scene_id", "key", "placeholders"),
    [
        (4, "scene_not_single_room",
         {"scene_id": "4", "scene": "Away", "rooms": f"{ROOM_10_LABEL}, Floor 1 / Room 11"}),
        (5, "scene_not_single_room", {"scene_id": "5", "scene": "5", "rooms": "floor 1  /  room 11"}),
        (6, "scene_not_single_room", {"scene_id": "6", "scene": "Empty", "rooms": "-"}),
        (99, "unknown_scene", {"scene_id": "99"}),
    ],
)
async def test_activate_scene_refused_sends_nothing(hass, entry, controme, scene_id, key, placeholders):
    controme.set("temperaturszenen", json=[*SCENES, {"id": 6, "Name": "Empty", "raeume": []}])
    await setup_entry(hass, entry)
    with pytest.raises(ServiceValidationError) as error:
        await _scene(hass, scene_id)
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == key
    assert error.value.translation_placeholders == placeholders
    assert controme.posts == []


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500},
        {"exc": TimeoutError()},
        {"text": "no json"},
        {"json": {"id": 3}},
        {"json": [SCENES[0], SCENES[0]]},
        {"json": [{"id": 3, "raeume": "all"}]},
        {"json": [{"id": 3, "raeume": [{"name": None}]}]},
        {"json": [True, {"id": True}, {"id": "x"}, {"id": 3, "raeume": [ROOM_10_LABEL]}]},
    ],
    ids=["http-500", "timeout", "not-json", "not-a-list", "id-twice", "rooms-no-list", "room-without-name",
         "odd-entries"],
)
async def test_activate_scene_with_unreadable_scene_list(hass, loaded_entry, controme, answer):
    """A list that cannot be read is a Controme problem, not a wrong input."""
    controme.set("temperaturszenen", **answer)
    with pytest.raises(HomeAssistantError) as error:
        await _scene(hass, 3)
    assert not isinstance(error.value, ServiceValidationError)
    assert error.value.translation_key == "scene_list_unavailable"
    assert controme.posts == []


async def test_activate_scene_room_name_twice(hass, entry, controme, temps):
    """Controme names the rooms of a scene, so a name that exists twice is refused."""
    room(temps, 11)["name"] = "Room 10"
    controme.set("temperaturszenen", json=SCENES)
    await setup_entry(hass, entry)
    registry = er.async_get(hass)
    for unique_id in ("1_1_10_climate", "1_1_11_climate"):
        entity_id = registry.async_get_entity_id("climate", DOMAIN, unique_id)
        assert _attributes(hass, entity_id)["scenes"] == []
        with pytest.raises(ServiceValidationError) as error:
            await _scene(hass, 3, entity_id=entity_id)
        assert error.value.translation_key == "scene_room_ambiguous"
        assert error.value.translation_placeholders == {"room": ROOM_10_LABEL}
    assert controme.posts == []


async def test_activate_scene_refused_credentials(hass, entry, controme):
    controme.set("temperaturszenen", json=SCENES)
    controme.set_write(status=403)
    await setup_entry(hass, entry)
    with pytest.raises(ContromeAuthError):
        await _scene(hass, 3)
    await hass.async_block_till_done()
    assert len(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == 1


# --- restart --------------------------------------------------------------------------

def _stored(extra: dict):
    return [(State(ROOM_10, "heat"), extra)]


async def test_raise_is_restored_after_a_restart(hass, entry, controme, temps):
    until = "2026-12-24T18:30:00+00:00"
    room(temps, 10)["solltemperatur"] = 24.0
    mock_restore_cache_with_extra_data(
        hass, _stored({"temperature": 24.0, "previous": 21.0, "until": until})
    )
    await setup_entry(hass, entry)
    attributes = _attributes(hass)
    assert attributes["raise_until"] == until
    assert attributes["raise_previous_target"] == 21.0
    assert entity(hass, ROOM_10).extra_restore_state_data.as_dict() == {
        "temperature": 24.0, "previous": 21.0, "until": until,
    }
    assert entity(hass, ROOM_11).extra_restore_state_data is None

    # The value before the raise is still known for the reset
    await _reset(hass)
    assert controme.posts[0][1]["soll"] == "21.0"


@pytest.mark.parametrize(
    "extra",
    [
        # Controme reports another value: the raise ended while Home Assistant was off
        {"temperature": 24.0, "previous": 21.0, "until": "2026-12-24T18:30:00+00:00"},
        {"temperature": 22.0, "previous": None, "until": "2026-12-24T18:30:00+00:00"},
        {"temperature": "x", "previous": 21.0, "until": "2026-12-24T18:30:00+00:00"},
        {"temperature": 22.0, "previous": 21.0, "until": "soon"},
        {"temperature": 22.0, "previous": 21.0},
        {},
    ],
)
async def test_raise_is_not_restored(hass, entry, controme, extra):
    mock_restore_cache_with_extra_data(hass, _stored(extra))
    await setup_entry(hass, entry)
    attributes = _attributes(hass)
    assert attributes["temperature"] == 22.0
    assert "raise_until" not in attributes
    assert "raise_previous_target" not in attributes
    assert entity(hass, ROOM_10).extra_restore_state_data is None


# --- options: temporary targets on the thermostat, relay outputs ---------------------

async def _setup_with_options(hass, entry, options: dict) -> None:
    hass.config_entries.async_update_entry(entry, options=options)
    await setup_entry(hass, entry)


@pytest.mark.parametrize(
    ("options", "duration"),
    [
        ({"set_temperature_mode": "temporary", "temporary_duration": 90}, "90"),
        # Without a duration Controme uses its own default duration
        ({"set_temperature_mode": "temporary"}, "default"),
    ],
)
async def test_set_temperature_sets_a_temporary_target_with_the_option(hass, entry, controme, options, duration):
    await _setup_with_options(hass, entry, options)
    await _set_temperature(hass, 23.5)

    assert controme.posts == [(write_url("ziel", 10), {"ziel": "23.5", "duration": duration, **CREDENTIALS})]
    attributes = _attributes(hass)
    assert attributes["temperature"] == 23.5
    # Only with a duration the end and the value to return to are known
    assert ("raise_until" in attributes) is (duration != "default")
    if duration != "default":
        assert attributes["raise_previous_target"] == 22.0


@pytest.mark.parametrize("options", [{}, {"set_temperature_mode": "permanent", "temporary_duration": 90}])
async def test_set_temperature_stays_permanent_without_the_option(hass, entry, controme, options):
    await _setup_with_options(hass, entry, options)
    await _set_temperature(hass, 20.5)
    assert controme.posts == [(write_url("soll", 10), {"soll": "20.5", **CREDENTIALS})]


@pytest.mark.parametrize("options", [{}, {"set_temperature_mode": "temporary", "temporary_duration": 90}])
async def test_set_permanent_temperature_service(hass, entry, controme, temps, options):
    await _setup_with_options(hass, entry, options)
    await _raise(hass, 24, 60)
    room(temps, 10)["solltemperatur"] = 20.3
    # Like climate.set_temperature it takes values off the 0.5 grid
    await hass.services.async_call(
        DOMAIN, "set_permanent_temperature", {"entity_id": ROOM_10, "temperature": 20.3}, blocking=True
    )
    await hass.async_block_till_done()

    assert controme.posts[-1] == (write_url("soll", 10), {"soll": "20.3", **CREDENTIALS})
    attributes = _attributes(hass)
    assert attributes["temperature"] == 20.3
    assert "raise_until" not in attributes
    assert _attributes(hass, ROOM_11)["temperature"] == 22.0


@pytest.mark.parametrize("temperature", [4.5, 30.5, "warm"])
async def test_set_permanent_temperature_refuses_values_out_of_range(hass, loaded_entry, controme, temperature):
    with pytest.raises(vol.Invalid, match="temperature must be"):
        await hass.services.async_call(
            DOMAIN, "set_permanent_temperature", {"entity_id": ROOM_10, "temperature": temperature}, blocking=True
        )
    assert controme.posts == []


async def test_set_permanent_temperature_needs_a_real_room(hass, entry, controme, temps):
    temps.append({"id": 9, "etagenname": "Dach", "temperatur": 20.0, "solltemperatur": 19.0, "raeume": []})
    await setup_entry(hass, entry)
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "set_permanent_temperature",
            {"entity_id": "climate.controme_room_9", "temperature": 20}, blocking=True,
        )
    assert raised.value.translation_key == "not_a_room"
    assert controme.posts == []


async def test_schedule_sets_the_permanent_target_with_the_temporary_option(hass, entry, controme):
    await _setup_with_options(hass, entry, {"set_temperature_mode": "temporary", "temporary_duration": 90})
    await entity(hass, ROOM_10).async_apply_schedule(18.0)
    await hass.async_block_till_done()
    assert controme.posts == [(write_url("soll", 10), {"soll": "18.0", **CREDENTIALS})]


@pytest.mark.parametrize(
    ("options", "expected"),
    [({"relay_outputs": True}, {"12": 100, "13": 0}), ({}, {"12": 1, "13": 0})],
)
async def test_relay_outputs_are_shown_in_percent(hass, entry, controme, options, expected):
    controme.set("outs", json=outs({(1, 10): {" 12": 1, "13": 0}}))
    await _setup_with_options(hass, entry, options)
    attributes = _attributes(hass)
    assert attributes["outputs"] == expected
    assert attributes["hvac_action"] == "heating"


# --- temperature attributes of Home Assistant 2026.11 ----------------------------------

async def test_no_deprecated_temperature_attributes(hass, loaded_entry, caplog):
    """The entity provides the names its Home Assistant version reads, never both."""
    from custom_components.controme import climate

    members = vars(climate.ContromeClimate)
    assert members["_attr_native_temperature_unit"] == "°C"
    old_names = {"_attr_temperature_unit", "current_temperature", "target_temperature"}
    if climate.NATIVE_TEMPERATURES:
        assert not old_names & set(members)
    else:
        assert old_names <= set(members)
    room_entity = entity(hass, ROOM_10)
    assert room_entity._attr_native_current_temperature == 21.94
    assert room_entity._attr_native_target_temperature == 22.0
    attributes = _attributes(hass)
    assert (attributes["current_temperature"], attributes["temperature"]) == (21.9, 22.0)
    assert "deprecated" not in caplog.text.lower()
