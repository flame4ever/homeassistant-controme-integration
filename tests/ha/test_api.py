"""The HTTP layer: URLs, the guard against writes for all rooms, credential check, error mapping, logging."""
import inspect
import logging

import aiohttp
import pytest
from aiohttp import web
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
        # The credential check, for a room that does not exist
        (BASE, f"{BASE}/set/json/v1/1/roomoffset/99999/", {"offset": "0.00", "offset_name": "credential_check"}),
        (PREFIXED, f"{PREFIXED}/set/json/v1/1/roomoffset/99999/", dict(api.CHECK_DATA)),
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
        # Offsets are never written, except by the credential check: another room or address
        *(
            (BASE, f"{BASE}{path}", dict(api.CHECK_DATA))
            for path in (
                "/set/json/v1/1/roomoffset/10/",
                "/set/json/v1/1/roomoffset/9999/",
                "/set/json/v1/1/roomoffset/099999/",
                "/set/json/v1/1/roomoffset/999990/",
                "/set/json/v1/1/roomoffset/99999",
                "/set/json/v1/1/roomoffset/99999/\n",
                "/set/json/v1/1/roomoffset/99999/10/",
                "/set/json/v1/1/roomoffset/",
                "/set/json/v1/x/roomoffset/99999/",
                "/set/json/v1/1/roomoffset/99999/?room=10",
                "/set/json/v1/1/roomoffset/99999/#x",
                "/x/set/json/v1/1/roomoffset/99999/",
            )
        ),
        (BASE, "http://evil.test/set/json/v1/1/roomoffset/99999/", dict(api.CHECK_DATA)),
        # ... or other data
        *(
            (BASE, f"{BASE}/set/json/v1/1/roomoffset/99999/", data)
            for data in (
                {},
                {"offset": "0.00"},
                {"offset_name": "credential_check"},
                {"offset": "0.0", "offset_name": "credential_check"},
                {"offset": "0.50", "offset_name": "credential_check"},
                {"offset": "-0.00", "offset_name": "credential_check"},
                {"offset": 0, "offset_name": "credential_check"},
                {"offset": "0.00", "offset_name": "other"},
                {"offset": "0.00", "offset_name": "credential_check "},
                {"offset": "0.00", "offset_name": "credential_check", "room_id": "10"},
            )
        ),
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


# --- credential check -----------------------------------------------------------------

CHECK_URL = write_url("roomoffset", 99999)
CHECK_FORM = {"offset": "0.00", "offset_name": "credential_check", "user": USER, "password": PASSWORD}
NOT_CHECKED = "The Controme credentials could not be checked"


def _check_records(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name.startswith("custom_components.controme")]


@pytest.mark.parametrize(
    ("answer", "expected", "reason"),
    [
        ({"status": 404, "text": ""}, api.CredentialCheck.VALID, None),
        ({"status": 403, "text": ""}, api.CredentialCheck.INVALID, None),
        # The text does not matter, also if it cannot be decoded
        ({"status": 403, "text": "<h1>Forbidden</h1>"}, api.CredentialCheck.INVALID, None),
        ({"status": 404, "text": "<h1>Not Found</h1>"}, api.CredentialCheck.VALID, None),
        ({"status": 403, "content": b"\xff\xfe\xfa"}, api.CredentialCheck.INVALID, None),
        ({"status": 404, "content": b"\xff\xfe\xfa"}, api.CredentialCheck.VALID, None),
        # An error page that repeats the request
        ({"status": 500, "text": f"{USER} {PASSWORD}"}, api.CredentialCheck.UNVERIFIABLE, "HTTP 500"),
        *(
            ({"status": status, "text": ""}, api.CredentialCheck.UNVERIFIABLE, f"HTTP {status}")
            for status in (200, 201, 204, 301, 302, 307, 308, 400, 401, 405, 429, 500, 502, 503, 504)
        ),
        ({"exc": TimeoutError()}, api.CredentialCheck.UNVERIFIABLE, "TimeoutError"),
        (
            {"exc": aiohttp.ClientConnectionError(f"cannot reach {USER}:{PASSWORD}")},
            api.CredentialCheck.UNVERIFIABLE, "ClientConnectionError",
        ),
    ],
)
async def test_credential_check(hass, aioclient_mock, temps, caplog, answer, expected, reason):
    """One request with fixed data, one warning if the answer is not clear, no credentials in the log."""
    caplog.set_level(logging.DEBUG, logger="custom_components.controme")
    aioclient_mock.post(CHECK_URL, **answer)
    assert await api.async_check_credentials(hass, f"{BASE}/", "1", USER, PASSWORD, temps) is expected

    ((method, url, data, _headers),) = aioclient_mock.mock_calls
    assert method.lower() == "post"
    assert str(url) == CHECK_URL
    assert data == CHECK_FORM
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert warnings == ([f"{NOT_CHECKED} ({reason})"] if reason else [])
    assert "Controme write: URL=/set/json/v1/1/roomoffset/99999/" in caplog.text
    assert PASSWORD not in caplog.text
    assert USER not in caplog.text


@pytest.mark.parametrize("answer", [{"status": 403}, {"status": 500}, {"exc": TimeoutError()}])
async def test_credential_check_does_not_log_a_login_in_the_address(hass, aioclient_mock, caplog, answer):
    caplog.set_level(logging.DEBUG, logger="custom_components.controme")
    base = "http://proxy-user:proxy-pw@controme.test"
    aioclient_mock.post(f"{base}/set/json/v1/1/roomoffset/99999/", **answer)
    await api.async_check_credentials(hass, base, "1", USER, PASSWORD, [])
    assert aioclient_mock.call_count == 1
    assert "Controme write" in caplog.text
    assert "proxy-" not in caplog.text


@pytest.mark.parametrize("room_id", [99999, "99999"])
async def test_credential_check_sends_nothing_if_the_room_exists(hass, aioclient_mock, temps, caplog, room_id):
    temps[-1]["raeume"].append({"id": room_id, "name": "Attic"})
    result = await api.async_check_credentials(hass, BASE, "1", USER, PASSWORD, temps)
    assert result is api.CredentialCheck.UNVERIFIABLE
    assert aioclient_mock.call_count == 0
    assert _check_records(caplog) == [f"{NOT_CHECKED} (room 99999 exists)"]


@pytest.mark.parametrize("house_id", ["main", "", None, "1/soll", "1\n"])
async def test_credential_check_sends_nothing_without_a_numeric_house(hass, aioclient_mock, caplog, house_id):
    result = await api.async_check_credentials(hass, BASE, house_id, USER, PASSWORD, [])
    assert result is api.CredentialCheck.UNVERIFIABLE
    assert aioclient_mock.call_count == 0
    assert _check_records(caplog) == [f"{NOT_CHECKED} (the house ID is not a number)"]


@pytest.mark.parametrize("base", [f"{BASE}?room=10", f"{BASE}/#x"])
async def test_credential_check_refused_by_the_path_check(hass, aioclient_mock, caplog, base):
    result = await api.async_check_credentials(hass, base, "1", USER, PASSWORD, [])
    assert result is api.CredentialCheck.UNVERIFIABLE
    assert aioclient_mock.call_count == 0
    assert f"{NOT_CHECKED} (the address does not allow a write)" in caplog.text


@pytest.mark.parametrize("floors", [[], [None], [{}], [{"raeume": None}], [{"raeume": 5}], [{"raeume": [None, {}]}]])
async def test_credential_check_with_incomplete_room_data(hass, aioclient_mock, floors):
    aioclient_mock.post(CHECK_URL, status=404)
    result = await api.async_check_credentials(hass, BASE, "1", USER, PASSWORD, floors)
    assert result is api.CredentialCheck.VALID


def test_credential_check_takes_no_room_and_no_offset():
    assert list(inspect.signature(api.async_check_credentials).parameters) == [
        "hass", "base_url", "house_id", "user", "password", "floors",
    ]


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_credential_check_follows_no_redirect(hass, socket_enabled, aiohttp_server, status):
    """A real HTTP server on localhost: the credentials do not reach the target of a redirect."""
    requests = []

    async def answer(request):
        requests.append((request.method, request.path, dict(await request.post())))
        if request.path == "/elsewhere/":
            return web.Response(status=404)
        return web.Response(status=status, headers={"Location": "/elsewhere/"})

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", answer)
    server = await aiohttp_server(app)
    result = await api.async_check_credentials(hass, str(server.make_url("")), "1", USER, PASSWORD, [])
    assert result is api.CredentialCheck.UNVERIFIABLE
    assert requests == [("POST", "/set/json/v1/1/roomoffset/99999/", CHECK_FORM)]
