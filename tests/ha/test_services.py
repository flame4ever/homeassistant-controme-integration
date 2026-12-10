"""The entity services: registration, limits of their fields, what reaches Controme."""
from pathlib import Path

import pytest
import voluptuous as vol
import yaml
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.controme import services
from custom_components.controme.const import DOMAIN

from .conftest import PASSWORD, ROOM_10, ROOM_11, USER, write_url

CREDENTIALS = {"user": USER, "password": PASSWORD}
SERVICES_YAML = Path(services.__file__).with_name("services.yaml")


async def _call(hass, service: str, **data) -> None:
    await hass.services.async_call(DOMAIN, service, data, blocking=True)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(5, 5.0), (30, 30.0), ("21.5", 21.5), (20.0, 20.0), (7.5, 7.5)],
)
def test_temperature_accepted(value, expected):
    result = services.validate_temperature(value)
    assert result == expected
    assert isinstance(result, float)


@pytest.mark.parametrize("value", [4.5, 30.5, 21.3, 20.25, "warm", None, True, [20], "nan"])
def test_temperature_refused(value):
    with pytest.raises(vol.Invalid, match="temperature must be"):
        services.validate_temperature(value)


@pytest.mark.parametrize(("value", "expected"), [(5, 5.0), (30, 30.0), ("21.3", 21.3), (20.25, 20.25)])
def test_temperature_range_accepts_values_off_the_grid(value, expected):
    result = services.validate_temperature_range(value)
    assert result == expected
    assert isinstance(result, float)


@pytest.mark.parametrize("value", [4.9, 30.1, "warm", None, True, [20], "nan"])
def test_temperature_range_refused(value):
    with pytest.raises(vol.Invalid, match="temperature must be"):
        services.validate_temperature_range(value)


@pytest.mark.parametrize(("value", "expected"), [(1, 1), (1440, 1440), ("90", 90), (30.0, 30)])
def test_duration_accepted(value, expected):
    result = services.validate_duration(value)
    assert result == expected
    assert isinstance(result, int)


@pytest.mark.parametrize("value", [0, 1441, 1.5, -5, "soon", None, False, {}])
def test_duration_refused(value):
    with pytest.raises(vol.Invalid, match="duration must be"):
        services.validate_duration(value)


@pytest.mark.parametrize(("value", "expected"), [(1, 1), ("12", 12), (3.0, 3), (100000, 100000)])
def test_scene_id_accepted(value, expected):
    result = services.validate_scene_id(value)
    assert result == expected
    assert isinstance(result, int)


@pytest.mark.parametrize("value", [0, -1, 2.5, "eco", None, True, []])
def test_scene_id_refused(value):
    with pytest.raises(vol.Invalid, match="scene_id must be"):
        services.validate_scene_id(value)


def test_services_yaml_describes_the_registered_fields():
    described = yaml.safe_load(SERVICES_YAML.read_text(encoding="utf-8"))
    assert set(described) == {
        "set_temporary_temperature", "set_permanent_temperature", "reset_temporary_temperature", "activate_scene",
    }
    schemas = {
        "set_temporary_temperature": services.SET_TEMPORARY_TEMPERATURE_SCHEMA,
        "set_permanent_temperature": services.SET_PERMANENT_TEMPERATURE_SCHEMA,
        "reset_temporary_temperature": services.RESET_TEMPORARY_TEMPERATURE_SCHEMA,
        "activate_scene": services.ACTIVATE_SCENE_SCHEMA,
    }
    for name, schema in schemas.items():
        fields = described[name].get("fields", {})
        assert set(fields) == {str(key) for key in schema}
        for key in schema:
            assert fields[str(key)]["required"] is isinstance(key, vol.Required)
        assert described[name]["target"]["entity"] == {"integration": DOMAIN, "domain": "climate"}
    temperature = described["set_temporary_temperature"]["fields"]["temperature"]["selector"]["number"]
    assert (temperature["min"], temperature["max"], temperature["step"]) == (5, 30, 0.5)
    duration = described["activate_scene"]["fields"]["duration"]["selector"]["number"]
    assert (duration["min"], duration["max"]) == (1, 1440)


async def test_fields_are_sent_normalized(hass, loaded_entry, controme):
    await _call(hass, "set_temporary_temperature", entity_id=ROOM_10, temperature="23", duration=45.0)
    assert controme.posts == [(write_url("ziel", 10), {"ziel": "23.0", "duration": "45", **CREDENTIALS})]


async def test_several_rooms_in_one_call(hass, loaded_entry, controme):
    await _call(hass, "set_temporary_temperature", entity_id=[ROOM_10, ROOM_11], temperature=19, duration=30)
    assert sorted(url for url, _data in controme.posts) == [write_url("ziel", 10), write_url("ziel", 11)]
    assert hass.states.get(ROOM_10).attributes["temperature"] == 19.0
    assert hass.states.get(ROOM_11).attributes["temperature"] == 19.0


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("set_temporary_temperature", {"temperature": 4}),
        ("set_temporary_temperature", {"temperature": 31}),
        ("set_temporary_temperature", {"temperature": 21.3}),
        ("set_temporary_temperature", {"temperature": 21, "duration": 0}),
        ("set_temporary_temperature", {"temperature": 21, "duration": 1441}),
        ("set_temporary_temperature", {"temperature": 21, "duration": 2.5}),
        ("set_temporary_temperature", {"duration": 30}),
        ("set_temporary_temperature", {"temperature": 21, "until": "tomorrow"}),
        ("activate_scene", {}),
        ("activate_scene", {"scene_id": 0}),
        ("activate_scene", {"scene_id": "eco"}),
        ("activate_scene", {"scene_id": 3, "duration": 0}),
        ("reset_temporary_temperature", {"temperature": 21}),
    ],
)
async def test_invalid_fields_send_nothing(hass, loaded_entry, controme, service, data):
    with pytest.raises(vol.Invalid):
        await _call(hass, service, entity_id=ROOM_10, **data)
    assert controme.posts == []
    assert hass.states.get(ROOM_10).attributes["temperature"] == 22.0


async def test_services_only_act_on_controme_rooms(hass, loaded_entry, controme):
    """Entities of other integrations and the sensors of a room are not written to."""
    foreign = er.async_get(hass).async_get_or_create("climate", "other", "x1").entity_id
    hass.states.async_set(foreign, "heat", {"temperature": 20})
    for entity_id in (foreign, "sensor.controme_room_10_target"):
        try:
            await _call(hass, "set_temporary_temperature", entity_id=entity_id, temperature=25, duration=30)
        except ServiceValidationError:
            pass
    await hass.async_block_till_done()
    assert controme.posts == []
    assert hass.states.get(foreign).attributes["temperature"] == 20
