"""The HTTP layer: URLs, the guard against writes for all rooms, error mapping, logging."""
import logging

import aiohttp
import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.controme import api
from custom_components.controme.const import DOMAIN

from .conftest import BASE, PASSWORD, USER, read_url, write_url

PREFIXED = "https://controme.test:8443/heating"


def test_urls():
    assert api.room_write_url(f"{BASE}/", "1", "soll", 10) == f"{BASE}/set/json/v1/1/soll/10/"
    assert api.room_write_url(BASE, 2, "ziel", "7") == f"{BASE}/set/json/v1/2/ziel/7/"
    assert api.scene_write_url(f"{PREFIXED}/", "1", 3) == f"{PREFIXED}/set/json/v1/1/temperaturszenen/3/"
    assert api.scenes_read_url(f"{BASE}/", "1") == read_url("temperaturszenen")
    assert api.rooms_read_url(BASE, "1") == read_url("rooms")
    assert api.info_read_url(BASE, 1) == read_url("info")


@pytest.mark.parametrize(
    ("base", "endpoint", "data"),
    [
        (BASE, f"{BASE}/set/json/v1/1/soll/10/", {"soll": "21.0"}),
        (BASE, f"{BASE}/set/json/v1/12/ziel/7/", {"ziel": "21.0", "duration": "30"}),
        (f"{BASE}/", f"{BASE}/set/json/v1/1/soll/10/", {}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/3/", {"room_id": "10"}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/3/", {"room_id": 10}),
        # A base URL with a path prefix
        (PREFIXED, f"{PREFIXED}/set/json/v1/1/soll/10/", {}),
        (PREFIXED, f"{PREFIXED}/set/json/v1/1/temperaturszenen/3/", {"room_id": "10"}),
    ],
)
def test_write_for_a_single_room_is_allowed(base, endpoint, data):
    api.check_single_room_write(base, endpoint, data)


@pytest.mark.parametrize(
    ("base", "endpoint", "data"),
    [
        # Endpoints that change every room
        (BASE, f"{BASE}/set/json/v1/1/rooms/", {"soll": "21.0"}),
        (BASE, f"{BASE}/set/json/v1/1/soll/", {"soll": "21.0"}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/3/", {}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/3/", {"room_id": None}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/3/", {"room_id": ""}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/3/", {"room_id": "all"}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/3/", {"room_id": True}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/3/", {"room_id": 1.0}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/3/", {"room_id": [10]}),
        (BASE, f"{BASE}/set/json/v1/1/temperaturszenen/", {"room_id": "10"}),
        # Not a room ID
        (BASE, f"{BASE}/set/json/v1/1/soll/all/", {}),
        (BASE, f"{BASE}/set/json/v1/1/soll/10", {}),
        (BASE, f"{BASE}/set/json/v1/1/soll/10/\n", {}),
        (BASE, f"{BASE}/set/json/v1/1/soll/10/11/", {}),
        (BASE, f"{BASE}/set/json/v1/x/soll/10/", {}),
        (BASE, f"{BASE}/set/json/v1/1/betriebsart/10/", {}),
        (BASE, f"{BASE}/get/json/v1/1/soll/10/", {}),
        # Query strings and fragments
        (BASE, f"{BASE}/set/json/v1/1/soll/10/?room=all", {}),
        (BASE, f"{BASE}/set/json/v1/1/soll/10/#x", {}),
        # Another system or another prefix than the configured one
        (BASE, "http://evil.test/set/json/v1/1/soll/10/", {}),
        (BASE, f"{BASE}.evil.test/set/json/v1/1/soll/10/", {}),
        (BASE, f"{PREFIXED}/set/json/v1/1/soll/10/", {}),
        (PREFIXED, f"{BASE}/set/json/v1/1/soll/10/", {}),
        (PREFIXED, f"{PREFIXED}/x/set/json/v1/1/soll/10/", {}),
        (BASE, "", {}),
    ],
)
async def test_write_without_a_single_room_is_refused_and_sends_nothing(hass, aioclient_mock, base, endpoint, data):
    with pytest.raises(HomeAssistantError) as error:
        await api.async_post(hass, base, endpoint, data, USER, PASSWORD)
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == "invalid_write_target"
    assert aioclient_mock.call_count == 0


async def test_post_sends_form_data_with_the_credentials(hass, aioclient_mock):
    aioclient_mock.post(write_url("soll", 10), text='{"ok": true}')
    answer = await api.async_post(
        hass, BASE, write_url("soll", 10),
        # Credentials in the data cannot replace the configured ones
        {"soll": "21.0", "user": "intruder", "password": "guess"},
        USER, PASSWORD,
    )
    assert answer == '{"ok": true}'
    ((method, url, data, headers),) = aioclient_mock.mock_calls
    assert method.lower() == "post"
    assert str(url) == write_url("soll", 10)
    assert data == {"soll": "21.0", "user": USER, "password": PASSWORD}
    assert headers == {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}


@pytest.mark.parametrize("status", [401, 403])
async def test_post_refused_credentials(hass, aioclient_mock, status):
    aioclient_mock.post(write_url("soll", 10), status=status)
    with pytest.raises(api.ContromeAuthError) as error:
        await api.async_post(hass, BASE, write_url("soll", 10), {"soll": "21.0"}, USER, PASSWORD)
    assert error.value.translation_key == "auth_failed"


@pytest.mark.parametrize(
    ("answer", "detail"),
    [
        ({"status": 500}, "HTTP 500"),
        ({"status": 404}, "HTTP 404"),
        ({"status": 201}, "HTTP 201"),
        ({"exc": aiohttp.ClientConnectionError(f"cannot reach {USER}:{PASSWORD}")}, "ClientConnectionError"),
        ({"exc": TimeoutError()}, "TimeoutError"),
    ],
)
async def test_post_failed(hass, aioclient_mock, answer, detail):
    aioclient_mock.post(write_url("ziel", 10), **answer)
    with pytest.raises(HomeAssistantError) as error:
        await api.async_post(hass, BASE, write_url("ziel", 10), {"ziel": "21.0"}, USER, PASSWORD)
    assert not isinstance(error.value, api.ContromeAuthError)
    assert error.value.translation_key == "write_failed"
    # Only the kind of error is passed on, never the request with its credentials
    assert error.value.translation_placeholders == {"error": detail}


async def test_log_holds_no_credentials_and_a_shortened_answer(hass, aioclient_mock, caplog):
    caplog.set_level(logging.DEBUG, logger="custom_components.controme")
    aioclient_mock.post(write_url("soll", 10), text="A" * 150 + "B" * 150)
    await api.async_post(hass, BASE, write_url("soll", 10), {"soll": "21.0"}, USER, PASSWORD)
    aioclient_mock.post(write_url("soll", 11), exc=aiohttp.ClientConnectionError(PASSWORD))
    with pytest.raises(HomeAssistantError):
        await api.async_post(hass, BASE, write_url("soll", 11), {"soll": "21.0"}, USER, PASSWORD)
    with pytest.raises(HomeAssistantError):
        await api.async_post(hass, BASE, f"{BASE}/set/json/v1/1/rooms/", {"soll": "1"}, USER, PASSWORD)

    assert "Data={'soll': '21.0'}" in caplog.text
    assert "A" * 150 + "B" * 50 in caplog.text
    assert "B" * 51 not in caplog.text
    assert "Refusing Controme write without a single room" in caplog.text
    assert PASSWORD not in caplog.text
    assert USER not in caplog.text


async def test_get_json(hass, aioclient_mock):
    aioclient_mock.get(read_url("info"), json={"hw": "4"})
    assert await api.async_get_json(hass, read_url("info")) == {"hw": "4"}
    assert await api.async_get_json(hass, read_url("info"), api.SHORT_REQUEST_TIMEOUT) == {"hw": "4"}


@pytest.mark.parametrize(
    "answer",
    [{"status": 500}, {"status": 404, "json": {"hw": "4"}}, {"text": "<html>"}, {"text": ""},
     {"exc": aiohttp.ClientConnectionError()}, {"exc": TimeoutError()}],
)
async def test_get_json_returns_none_on_errors(hass, aioclient_mock, answer):
    aioclient_mock.get(read_url("info"), **answer)
    assert await api.async_get_json(hass, read_url("info")) is None
