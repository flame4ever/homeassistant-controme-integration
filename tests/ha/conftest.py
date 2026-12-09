"""Fixtures: a Controme system answered by the aiohttp mock, never a real one."""
import copy
import json
from pathlib import Path
import re

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    mock_integration,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_component import DATA_INSTANCES
from homeassistant.util import dt as dt_util

from custom_components.controme.const import DOMAIN

BASE = "http://controme.test"
HOUSE = "1"
USER = "ha-user"
PASSWORD = "s3cret-pw"
ENTRY_DATA = {"api_url": BASE, "user": USER, "password": PASSWORD, "haus_id": HOUSE}
FIXTURES = Path(__file__).parent.parent / "fixtures"
TEMPS = json.loads((FIXTURES / "temps.json").read_text(encoding="utf-8"))

# Rooms of the fixture that the tests use by name
ROOM_10 = "climate.controme_room_10"  # floor 1, room 10
ROOM_11 = "climate.controme_room_11"  # floor 1, room 11


def read_url(kind: str, base: str = BASE, house: str = HOUSE) -> str:
    return f"{base}/get/json/v1/{house}/{kind}/"


def write_url(kind: str, target, base: str = BASE, house: str = HOUSE) -> str:
    """The write URL of a room (kind soll/ziel) or a scene (kind temperaturszenen)."""
    return f"{base}/set/json/v1/{house}/{kind}/{target}/"


class Controme:
    """A Controme system behind the aiohttp mock; its answers can be changed during a test.

    `set("temps", json=...)`, `set("outs", status=500)`, `set("info", exc=TimeoutError())`
    change a read, `set_write(...)` the answer to every write. `posts` lists the writes.
    """

    def __init__(self, aioclient_mock, temps, base: str = BASE, house: str = HOUSE) -> None:
        self.mock = aioclient_mock
        self.base = base
        self.house = house
        self.reads = {
            "temps": {"json": temps},
            "outs": {"json": []},
            "temperaturszenen": {"json": []},
            "rooms": {"json": []},
            "info": {"json": {}},
        }
        self.write = {"text": "{}"}
        prefix = re.escape(base)
        aioclient_mock.get(
            re.compile(rf"^{prefix}/get/json/v1/{house}/\w+/$"), side_effect=self._read
        )
        aioclient_mock.post(re.compile(rf"^{prefix}/set/"), side_effect=self._write)

    def set(self, kind: str, **response) -> None:
        self.reads[kind] = response

    def set_write(self, **response) -> None:
        self.write = response

    async def _read(self, method, url, data):
        kind = url.path.rstrip("/").rsplit("/", 1)[-1]
        return AiohttpClientMockResponse(method, url, **self.reads[kind])

    async def _write(self, method, url, data):
        return AiohttpClientMockResponse(method, url, **self.write)

    @property
    def posts(self) -> list[tuple[str, dict]]:
        """All writes as (URL, form data)."""
        return [
            (str(url), data) for method, url, data, _headers in self.mock.mock_calls
            if method.lower() == "post" and str(url).startswith(self.base)
        ]

    def gets(self, kind: str) -> int:
        """How often a read endpoint was asked."""
        target = read_url(kind, self.base, self.house)
        return sum(
            1 for method, url, _data, _headers in self.mock.mock_calls
            if method.lower() == "get" and str(url) == target
        )


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load custom_components/controme."""
    yield


@pytest.fixture(autouse=True)
def storage(hass_storage):
    """Keep what the integration stores (the schedules) in memory, never in a file."""
    return hass_storage


@pytest.fixture(autouse=True)
def frontend_stub(hass):
    """Stand in for the frontend: the manifest depends on it, but hass_frontend is not installed.

    `frontend` and `panel_custom` are set up as empty integrations. Their functions that
    panel.py calls only keep the panels in hass.data, so the panel registration itself is real.
    """
    mock_integration(hass, MockModule("frontend"))
    mock_integration(hass, MockModule("panel_custom", dependencies=["frontend"]))


@pytest.fixture
def temps():
    """The room data, a copy per test."""
    return copy.deepcopy(TEMPS)


@pytest.fixture
def controme(aioclient_mock, temps):
    """Answer the read API (rooms, outputs, scenes, room list, info) and the writes."""
    return Controme(aioclient_mock, temps)


@pytest.fixture
def entry(hass):
    """A config entry that is not set up yet."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA), title="Controme (test)")
    config_entry.add_to_hass(hass)
    return config_entry


@pytest.fixture
async def loaded_entry(hass, entry, controme):
    """A config entry that is set up."""
    await setup_entry(hass, entry)
    return entry


async def setup_entry(hass, config_entry) -> None:
    """Set up a config entry that was added to hass."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()


async def refresh(hass, config_entry) -> None:
    """Read the data again, like the next poll."""
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def entity(hass, entity_id: str):
    """The entity object behind an entity ID."""
    return hass.data[DATA_INSTANCES][entity_id.split(".")[0]].get_entity(entity_id)


def device(hass, config_entry, identifier: str):
    """The device of the config entry with this identifier (hub: house ID, room: house_floor_room)."""
    return dr.async_get(hass).async_get_device_by_identifier((DOMAIN, identifier), config_entry.entry_id)


def room(data: list, room_id) -> dict:
    """The room with this ID in the /temps/ data."""
    return next(
        candidate for floor in data for candidate in floor.get("raeume") or []
        if candidate.get("id") == room_id
    )


def outs(outputs: dict) -> list:
    """An /outs/ answer from {(floor ID, room ID): {output: value}}."""
    return [
        {"id": floor_id, "raeume": [{"id": room_id, "ausgang": ausgang}]}
        for (floor_id, room_id), ausgang in outputs.items()
    ]


def stamp(when) -> str:
    """A time as Controme reports the last transmission of a sensor (local time)."""
    return dt_util.as_local(when).strftime("%d.%m.%Y %H:%M")


def set_transmissions(data: list, when) -> None:
    """Let every sensor of the data have transmitted at this time."""
    for floor in data:
        for candidate in floor.get("raeume") or []:
            for sensor in candidate.get("sensoren") or []:
                sensor["letzte_uebertragung"] = stamp(when)
