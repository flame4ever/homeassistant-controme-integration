"""The polling of Controme: room data, outputs, scenes and room icons."""
import asyncio
from unittest.mock import patch

import aiohttp
import pytest

from .conftest import ROOM_10, ROOM_11, refresh, room, setup_entry

SCENES = [{"id": 3, "Name": "Eco", "raeume": [{"name": "Floor 1 / Room 10"}]}]
THROTTLES = "custom_components.controme.coordinator"


async def test_one_poll_reads_rooms_and_outputs(hass, loaded_entry, controme):
    assert {kind: controme.gets(kind) for kind in controme.reads} == {
        "temps": 1, "outs": 1, "temperaturszenen": 1, "rooms": 1, "info": 1,
    }
    await refresh(hass, loaded_entry)
    # Scenes and icons change rarely, the info is only read at the start
    assert {kind: controme.gets(kind) for kind in controme.reads} == {
        "temps": 2, "outs": 2, "temperaturszenen": 1, "rooms": 1, "info": 1,
    }
    coordinator = loaded_entry.runtime_data
    assert coordinator.last_update_success is True
    assert coordinator.update_interval.total_seconds() == 60
    assert room(coordinator.data, 10)["temperatur"] == 21.94


async def test_setup_and_polling_write_nothing(hass, loaded_entry, controme):
    """The credentials are only checked in the config flow."""
    for _ in range(3):
        await refresh(hass, loaded_entry)
    assert controme.gets("temps") == 4
    assert controme.posts == []


@pytest.mark.parametrize(
    ("answer", "detail"),
    [
        ({"status": 503}, "HTTP 503"),
        ({"exc": aiohttp.ClientConnectionError("connection lost")}, "connection lost"),
        ({"exc": TimeoutError()}, "TimeoutError"),
        ({"text": "<html>"}, None),
        ({"json": {"detail": "no floors"}}, "no list of floors"),
        ({"json": "text"}, "no list of floors"),
    ],
    ids=["http-503", "connection-error", "timeout", "not-json", "dict", "string"],
)
async def test_failed_update_keeps_the_last_data(hass, loaded_entry, controme, temps, answer, detail):
    coordinator = loaded_entry.runtime_data
    controme.set("temps", **answer)
    await refresh(hass, loaded_entry)
    assert coordinator.last_update_success is False
    error = coordinator.last_exception
    assert error.translation_key == "update_failed"
    if detail is not None:
        assert error.translation_placeholders == {"error": detail}
    assert room(coordinator.data, 10)["temperatur"] == 21.94
    assert hass.states.get(ROOM_10).state == "unavailable"

    room(temps, 10)["temperatur"] = 20.0
    controme.set("temps", json=temps)
    await refresh(hass, loaded_entry)
    assert coordinator.last_update_success is True
    assert hass.states.get(ROOM_10).attributes["current_temperature"] == 20.0


async def test_first_floors_without_rooms(hass, entry, controme, temps):
    """The first floor may have no rooms or no room list at all."""
    temps.insert(0, {"id": 50, "etagenname": "Leer"})
    temps.insert(0, {"id": 51, "etagenname": "Keller", "raeume": []})
    await setup_entry(hass, entry)
    assert hass.states.get(ROOM_10).attributes["floor_index"] == 2
    assert len(hass.states.async_entity_ids("climate")) == 11


async def test_outputs_are_added_to_their_rooms(hass, entry, controme):
    controme.set("outs", json=[
        {"id": 1, "raeume": [{"id": 10, "ausgang": {"1": 30}}, {"id": 11, "ausgang": "none"}]},
        # The same room ID on another floor is another room
        {"id": 2, "raeume": [{"id": 10, "ausgang": {"9": 100}}, {"id": 6, "ausgang": {}}]},
    ])
    await setup_entry(hass, entry)
    data = entry.runtime_data.data
    assert room(data, 10)["ausgang"] == {"1": 30}
    assert "ausgang" not in room(data, 11)
    assert room(data, 6)["ausgang"] == {}
    assert hass.states.get(ROOM_10).attributes["hvac_action"] == "heating"


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500},
        {"exc": aiohttp.ClientConnectionError()},
        {"exc": TimeoutError()},
        {"text": "no json"},
        {"json": {"raeume": []}},
        {"json": ["floor", {"id": 1}, {"id": 1, "raeume": "rooms"},
                  {"id": 1, "raeume": ["room", {"id": [10], "ausgang": {"1": 1}}, {"id": {"a": 1}, "ausgang": {}}]}]},
    ],
    ids=["http-500", "connection-error", "timeout", "not-json", "not-a-list", "malformed"],
)
async def test_unusable_outputs_never_fail_the_update(hass, entry, controme, answer):
    controme.set("outs", **answer)
    await setup_entry(hass, entry)
    assert entry.runtime_data.last_update_success is True
    assert "ausgang" not in room(entry.runtime_data.data, 10)
    assert hass.states.get(ROOM_10).state == "heat"
    assert "outputs" not in hass.states.get(ROOM_10).attributes


async def test_scene_list_is_read_rarely(hass, entry, controme):
    controme.set("temperaturszenen", json=SCENES)
    await setup_entry(hass, entry)
    coordinator = entry.runtime_data
    assert coordinator.scenes == SCENES

    changed = [*SCENES, {"id": 4, "Name": "New", "raeume": []}]
    controme.set("temperaturszenen", json=changed)
    await refresh(hass, entry)
    await refresh(hass, entry)
    assert controme.gets("temperaturszenen") == 1
    assert coordinator.scenes == SCENES

    # After activate_scene the next update reads it again, once
    coordinator.invalidate_scenes()
    await refresh(hass, entry)
    await refresh(hass, entry)
    assert controme.gets("temperaturszenen") == 2
    assert coordinator.scenes == changed
    assert hass.states.get("sensor.controme_scenes").state == "2"

    # And when the ten minutes are over
    with patch(f"{THROTTLES}.SCENES_REFRESH_SECONDS", 0):
        await refresh(hass, entry)
    assert controme.gets("temperaturszenen") == 3
    assert controme.gets("rooms") == 1


@pytest.mark.parametrize(
    "answer", [{"status": 500}, {"exc": TimeoutError()}, {"text": "no json"}, {"json": {"scenes": []}}]
)
async def test_unreadable_scene_list_keeps_the_last_one(hass, entry, controme, answer):
    controme.set("temperaturszenen", json=SCENES)
    await setup_entry(hass, entry)
    coordinator = entry.runtime_data

    controme.set("temperaturszenen", **answer)
    coordinator.invalidate_scenes()
    await refresh(hass, entry)
    assert coordinator.last_update_success is True
    assert coordinator.scenes == SCENES
    # The failed read is not repeated with every update
    await refresh(hass, entry)
    assert controme.gets("temperaturszenen") == 2
    assert hass.states.get(ROOM_10).attributes["scenes"] == [{"id": 3, "name": "Eco"}]


async def test_room_icons_are_read_rarely_and_errors_keep_them(hass, entry, controme):
    controme.set("rooms", json=[
        "floor",
        {"id": 1, "raeume": [{"id": 10, "icon": "sofa"}, {"id": 11, "icon": ""}, {"id": [1], "icon": "x"},
                             {"id": 12, "icon": 5}, "room"]},
        {"id": 2, "raeume": [{"id": 6, "icon": "bed"}]},
    ])
    await setup_entry(hass, entry)
    coordinator = entry.runtime_data
    assert coordinator.room_icons == {(1, 10): "sofa", (2, 6): "bed"}
    assert hass.states.get(ROOM_10).attributes["room_icon"] == "sofa"
    assert "room_icon" not in hass.states.get(ROOM_11).attributes

    controme.set("rooms", json=[{"id": 1, "raeume": [{"id": 10, "icon": "bath"}]}])
    await refresh(hass, entry)
    assert controme.gets("rooms") == 1
    assert coordinator.room_icons[(1, 10)] == "sofa"

    with patch(f"{THROTTLES}.ROOM_ICONS_REFRESH_SECONDS", 0):
        await refresh(hass, entry)
        assert coordinator.room_icons == {(1, 10): "bath"}
        assert hass.states.get(ROOM_10).attributes["room_icon"] == "bath"

        for answer in ({"status": 500}, {"json": {}}, {"exc": TimeoutError()}):
            controme.set("rooms", **answer)
            await refresh(hass, entry)
            assert coordinator.last_update_success is True
            assert coordinator.room_icons == {(1, 10): "bath"}
    assert controme.gets("rooms") == 5
    assert controme.gets("temperaturszenen") == 1


async def test_slow_scene_list_delays_neither_setup_nor_update(hass, entry, controme):
    """A long scene list takes Controme more than 10 s: it is read in the background."""
    from custom_components.controme import coordinator as module

    assert module.SCENES_REQUEST_TIMEOUT.total == 30
    release = asyncio.Event()
    timeouts = []
    read = module.async_get_json

    async def slow(hass_, url, timeout=None):
        if "temperaturszenen" in url:
            timeouts.append(timeout)
            await release.wait()
        return await read(hass_, url, timeout)

    controme.set("temperaturszenen", json=SCENES)
    with patch.object(module, "async_get_json", slow):
        # The setup is done while the scene list is still being read
        assert await hass.config_entries.async_setup(entry.entry_id)
        coordinator = entry.runtime_data
        assert coordinator.scenes is None
        assert hass.states.get(ROOM_10).state == "heat"
        assert "scenes" not in hass.states.get(ROOM_10).attributes

        # An update neither waits for the read nor starts a second one
        coordinator.invalidate_scenes()
        await coordinator.async_refresh()
        assert coordinator.last_update_success is True
        assert len(timeouts) == 1
        assert timeouts[0] is module.SCENES_REQUEST_TIMEOUT

        # The list does not count as new room data: that is up to a minute old and would
        # undo a target that was just set
        with patch.object(coordinator, "async_update_listeners") as room_update:
            release.set()
            await hass.async_block_till_done(wait_background_tasks=True)
        room_update.assert_not_called()
    # The entities show the list as soon as it is there
    assert coordinator.scenes == SCENES
    assert hass.states.get(ROOM_10).attributes["scenes"] == [{"id": 3, "name": "Eco"}]
    assert hass.states.get("sensor.controme_scenes").state == "1"


async def test_scene_read_is_cancelled_with_the_entry(hass, entry, controme):
    from custom_components.controme import coordinator as module

    never = asyncio.Event()
    read = module.async_get_json

    async def hanging(hass_, url, timeout=None):
        if "temperaturszenen" in url:
            await never.wait()
        return await read(hass_, url, timeout)

    with patch.object(module, "async_get_json", hanging):
        assert await hass.config_entries.async_setup(entry.entry_id)
        task = entry.runtime_data._scenes_task
        assert not task.done()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    assert task.cancelled()


async def test_activating_a_scene_waits_as_long_for_the_list(hass, loaded_entry, controme):
    from custom_components.controme import api, climate

    controme.set("temperaturszenen", json=SCENES)
    timeouts = []
    read = climate.async_get_json

    async def recorded(hass_, url, timeout=None):
        timeouts.append(timeout)
        return await read(hass_, url, timeout)

    with patch.object(climate, "async_get_json", recorded):
        await hass.services.async_call(
            "controme", "activate_scene", {"entity_id": ROOM_10, "scene_id": 3}, blocking=True
        )
    assert timeouts == [api.SCENES_REQUEST_TIMEOUT]
    assert api.SCENES_REQUEST_TIMEOUT.total == 30
    assert len(controme.posts) == 1
