"""Setup and unload of a config entry, the hub device and deleting devices."""
import aiohttp
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.controme import async_remove_config_entry_device
from custom_components.controme.const import DOMAIN

from .conftest import ROOM_10, device, refresh, setup_entry


async def test_setup_and_unload(hass, loaded_entry):
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert len(hass.states.async_entity_ids("climate")) == 11
    assert hass.states.get(ROOM_10).state == "heat"

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert loaded_entry.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get(ROOM_10).state == "unavailable"

    # And again, like a reload
    await setup_entry(hass, loaded_entry)
    assert hass.states.get(ROOM_10).state == "heat"


async def test_services_and_commands_exist_without_an_entry(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    for service in ("set_temporary_temperature", "reset_temporary_temperature", "activate_scene"):
        assert hass.services.has_service(DOMAIN, service)
    assert "controme/panel/config" in hass.data["websocket_api"]


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500},
        {"status": 404},
        {"exc": aiohttp.ClientConnectionError("refused")},
        {"exc": TimeoutError()},
        {"text": "<html>login</html>"},
        {"json": {"error": "no list"}},
    ],
    ids=["http-500", "http-404", "connection-error", "timeout", "not-json", "not-a-list"],
)
async def test_setup_is_tried_again_when_controme_does_not_answer(hass, entry, controme, temps, answer):
    controme.set("temps", **answer)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.states.async_entity_ids("climate")


async def test_hub_device_and_room_devices(hass, entry, controme):
    controme.set("info", json={"sw-date": "2026-03-01", "branch": "stable", "hw": 4.2})
    await setup_entry(hass, entry)
    devices = dr.async_get(hass)
    hub = device(hass, entry, "1")
    assert hub.name == "Controme Home 1"
    assert hub.manufacturer == "Controme"
    assert hub.model == "Thermostat API"
    assert hub.sw_version == "2026-03-01 (stable)"
    assert hub.hw_version == "4.2"
    assert entry.runtime_data.hub_device_id == hub.id

    room = device(hass, entry, "1_1_10")
    assert room.name == "Room 10"
    assert room.model == "Room"
    assert room.via_device_id == hub.id
    assert len(dr.async_entries_for_config_entry(devices, entry.entry_id)) == 12

    # The entities of the system hang on the hub
    registry = er.async_get(hass)
    for entity_id in ("sensor.controme_last_transmission", "sensor.controme_stale_sensors",
                      "sensor.controme_scenes", "binary_sensor.controme_transmission_problem"):
        assert registry.async_get(entity_id).device_id == hub.id
    assert registry.async_get(ROOM_10).device_id == room.id


@pytest.mark.parametrize(
    "answer",
    [{"json": {}}, {"json": []}, {"status": 500}, {"exc": TimeoutError()}, {"text": "no json"},
     {"json": {"sw-date": " ", "hw": True, "branch": "main"}}],
    ids=["empty", "list", "http-500", "timeout", "not-json", "nothing-usable"],
)
async def test_setup_never_fails_because_of_the_info(hass, entry, controme, answer):
    controme.set("info", **answer)
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    hub = device(hass, entry, "1")
    assert hub.sw_version is None
    assert hub.hw_version is None


async def test_only_devices_of_missing_rooms_can_be_deleted(hass, loaded_entry, controme, temps, hass_ws_client):
    assert await async_setup_component(hass, "config", {})
    client = await hass_ws_client(hass)
    devices = dr.async_get(hass)
    hub = device(hass, loaded_entry, "1")
    room_10 = device(hass, loaded_entry, "1_1_10")

    async def remove(device) -> bool:
        await client.send_json_auto_id({
            "type": "config/device_registry/remove_config_entry",
            "config_entry_id": loaded_entry.entry_id,
            "device_id": device.id,
        })
        return (await client.receive_json())["success"]

    assert not await remove(hub)
    assert not await remove(room_10)
    assert devices.async_get(room_10.id) is not None

    # Controme no longer reports the room
    assert temps[0]["raeume"].pop(0)["id"] == 10
    await refresh(hass, loaded_entry)
    assert await remove(room_10)
    assert devices.async_get(room_10.id) is None
    assert hass.states.get(ROOM_10) is None
    assert not await remove(hub)


async def test_room_whose_device_was_deleted_is_created_again(hass, loaded_entry, controme, temps):
    """A deleted room that Controme reports again gets its entities back."""
    devices = dr.async_get(hass)
    room_10 = device(hass, loaded_entry, "1_1_10")
    gone = temps[0]["raeume"].pop(0)
    await refresh(hass, loaded_entry)
    devices.async_remove_device(room_10.id)
    await hass.async_block_till_done()
    assert hass.states.get(ROOM_10) is None
    assert hass.states.get("sensor.controme_room_10_temperature") is None

    temps[0]["raeume"].insert(0, gone)
    await refresh(hass, loaded_entry)
    assert hass.states.get(ROOM_10).state == "heat"
    assert hass.states.get("sensor.controme_room_10_temperature").state == "21.94"
    assert er.async_get(hass).async_get(ROOM_10).unique_id == "1_1_10_climate"
    assert device(hass, loaded_entry, "1_1_10") is not None


async def test_devices_of_an_entry_that_is_not_loaded_stay(hass, loaded_entry):
    devices = dr.async_get(hass)
    stale = devices.async_get_or_create(
        config_entry_id=loaded_entry.entry_id, identifiers={(DOMAIN, "1_1_999")}
    )
    foreign = devices.async_get_or_create(
        config_entry_id=loaded_entry.entry_id, identifiers={("other", "1_1_10")}
    )
    assert await async_remove_config_entry_device(hass, loaded_entry, stale)
    assert await async_remove_config_entry_device(hass, loaded_entry, foreign)

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    # Without the last data of Controme nothing can be told apart
    assert not await async_remove_config_entry_device(hass, loaded_entry, stale)


async def test_removing_an_entry_deletes_its_stored_schedules(hass, loaded_entry, controme, hass_storage):
    """The schedules belong to the entry, those of another entry stay."""
    key = f"controme.schedules.{loaded_entry.entry_id}"
    other = "controme.schedules.another_entry"
    hass_storage[key] = {"version": 1, "key": key, "data": {"rooms": {}}}
    hass_storage[other] = {"version": 1, "key": other, "data": {"rooms": {}}}

    assert await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
    assert other in hass_storage


async def test_removing_an_entry_without_stored_schedules(hass, loaded_entry, controme, hass_storage):
    """Works without a file; the storage fixture replaces the real deletion, where Home Assistant ignores a missing file."""
    assert f"controme.schedules.{loaded_entry.entry_id}" not in hass_storage
    result = await hass.config_entries.async_remove(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert result["require_restart"] is False
    assert hass.config_entries.async_entries("controme") == []
