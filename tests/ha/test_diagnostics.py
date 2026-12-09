"""Diagnostics of a config entry: the data of Controme without address and credentials."""
import json

from homeassistant.config_entries import ConfigEntryState
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from .conftest import BASE, PASSWORD, USER, setup_entry

REDACTED = "**REDACTED**"


async def test_diagnostics(hass, hass_client, entry, controme, temps):
    scenes = [{"id": 3, "Name": "Eco", "raeume": [{"name": "Floor 1 / Room 10"}]}]
    controme.set("temperaturszenen", json=scenes)
    controme.set("rooms", json=[{"id": 1, "raeume": [{"id": 10, "icon": "sofa"}]}])
    hass.config_entries.async_update_entry(entry, options={"stale_threshold": 30})
    await setup_entry(hass, entry)

    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diagnostics["entry"] == {
        "data": {"api_url": REDACTED, "user": REDACTED, "password": REDACTED, "haus_id": "1"},
        "options": {"stale_threshold": 30},
        "state": str(ConfigEntryState.LOADED),
    }
    assert diagnostics["last_update_success"] is True
    assert diagnostics["scenes"] == scenes
    assert diagnostics["room_icons"] == {"1/10": "sofa"}
    assert [floor["etagenname"] for floor in diagnostics["data"]] == [floor["etagenname"] for floor in temps]
    assert diagnostics["data"][0]["raeume"][0]["temperatur"] == 21.94

    text = json.dumps(diagnostics)
    for secret in (BASE, "controme.test", USER, PASSWORD):
        assert secret not in text


async def test_diagnostics_of_an_entry_that_is_not_loaded(hass, hass_client, entry, controme):
    controme.set("temps", status=500)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diagnostics == {
        "entry": {
            "data": {"api_url": REDACTED, "user": REDACTED, "password": REDACTED, "haus_id": "1"},
            "options": {},
            "state": str(ConfigEntryState.SETUP_RETRY),
        },
    }
