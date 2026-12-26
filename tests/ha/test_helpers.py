"""helpers.py: reading the room data, the scene check and the network search (never a real scan)."""
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.controme import helpers

from .conftest import TEMPS

LOGIN_PAGE = "<html><head><title>Smart-Heat-OS - Login</title></head></html>"
HOST = "10.20.30.40"
LOGIN_URL = f"http://{HOST}/accounts/m_login/"
ROOM_10_LABEL = "Floor 1 / Room 10"
ALL_LABELS = [ROOM_10_LABEL, "Floor 1 / Room 11", "Floor 2 / Room 6"]


# --- rooms ----------------------------------------------------------------------------

def test_iter_rooms():
    data = [
        {"id": 1, "raeume": [{"id": 10}, {"name": "no id"}]},
        {"id": 2, "temperatur": 20.0, "raeume": []},
        {"id": 3, "solltemperatur": 20.0},
        {"id": 4, "raeume": []},
        {"id": 5, "raeume": None},
    ]
    assert [(floor_id, room_id) for floor_id, room_id, _room in helpers.iter_rooms(data)] == [
        (1, 10), (1, "1_1"), (2, 2), (3, 3),
    ]
    assert list(helpers.iter_rooms(None)) == []
    assert list(helpers.iter_rooms([])) == []


def test_find_room_and_floor_info():
    assert helpers.find_room(TEMPS, 1, 10)["name"] == "Room 10"
    # The room ID alone is not enough
    assert helpers.find_room(TEMPS, 2, 10) is None
    assert helpers.find_room(None, 1, 10) is None
    assert helpers.floor_info(TEMPS, 2) == (1, "Floor 2")
    assert helpers.floor_info(TEMPS, 99) == (None, None)
    assert helpers.floor_info(None, 1) == (None, None)
    assert helpers.floor_info(["x", {"id": 1, "etagenname": ""}, {"id": 2, "etagenname": 5}], 1) == (1, None)
    assert helpers.floor_info([{"id": 2, "etagenname": 5}], 2) == (0, None)


def test_synthetic_room():
    floor = {"id": 9, "temperatur": 20.0}
    real = {"id": 10}
    data = [floor, {"id": 1, "raeume": [real, {"name": "no id"}]}]
    assert helpers.is_synthetic_room(data, floor) is True
    assert helpers.is_synthetic_room(data, data[1]["raeume"][1]) is True
    assert helpers.is_synthetic_room(data, real) is False
    assert helpers.is_synthetic_room(None, real) is False


def test_room_labels():
    data = ["x", {"id": 1, "etagenname": "EG", "raeume": [{"id": 10, "name": "Bad"}, {"id": 11}, "y"]},
            {"id": 2, "raeume": [{"id": 6, "name": "Flur"}]}, {"id": 3, "raeume": None}]
    assert helpers.room_labels(data) == [(1, 10, "EG / Bad"), (2, 6, " / Flur")]
    assert helpers.room_labels(None) == []
    assert helpers.normalize_label("  Küche \t /  BAD ") == "küche / bad"
    assert helpers.normalize_label("Küche") == helpers.normalize_label("Küche")


# --- values ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("value", "expected"),
    [(21, 21.0), ("21.5", 21.5), (0, 0.0), (-1.5, -1.5), (None, None), (True, None), (False, None),
     ("kein Sensor vorhanden", None), ("", None), ([], None), ({}, None)],
)
def test_to_float(value, expected):
    assert helpers.to_float(value) == expected


@pytest.mark.parametrize(
    ("room", "expected"),
    [
        ({"temperatur": 21.94, "solltemperatur": 22.0, "total_offset": 0.2129}, 0.15),
        ({"temperatur": 24.56, "solltemperatur": 23.0, "total_offset": 0.416}, 1.98),
        ({"temperatur": "20", "solltemperatur": "21"}, -1.0),
        ({"temperatur": 20, "solltemperatur": 21, "total_offset": None}, None),
        ({"temperatur": 20, "solltemperatur": 21, "total_offset": "x"}, None),
        ({"temperatur": None, "solltemperatur": 21}, None),
        ({"temperatur": 20}, None),
        ({"temperatur": "nan", "solltemperatur": 21}, None),
        ({"temperatur": 20, "solltemperatur": "inf"}, None),
    ],
)
def test_control_deviation(room, expected):
    assert helpers.control_deviation(room) == expected


def test_outputs():
    assert helpers.normalize_outputs({" 6": 10, "7 ": 20, 8: 30}) == {"6": 10, "7": 20, "8": 30}
    # The last one wins if two keys are equal after stripping
    assert helpers.normalize_outputs({" 6": 10, "6": 20}) == {"6": 20}
    assert helpers.normalize_outputs(None) == {}
    assert helpers.normalize_outputs([1, 2]) == {}
    assert helpers.valve_position({"1": 0, "2": 100}) == 50.0
    assert helpers.valve_position({"1": 1, "2": 0, "3": 0}) == 0.33
    assert helpers.valve_position({"1": "40", "2": True, "3": "x", "4": None, "5": "nan"}) == 40.0
    assert helpers.valve_position({"1": "x"}) is None
    assert helpers.valve_position({}) is None


@pytest.mark.parametrize(
    ("description", "expected"),
    [("Rücklauf Bad", True), ("RÜCKLAUF", True), ("Galerie RL", True), ("RL Küche", True),
     ("Return Kitchen", True), ("return", True), ("Girl", False), ("rl", True), ("Returned", False),
     ("Vorlauf", False), ("", False), (None, False),
     # Written without umlauts, and the name of the sensor kind newer firmware uses
     ("Ruecklauf Bad", True), ("Hülsenfühler Büro", True), ("HÜLSENFÜHLER", True),
     ("Huelsenfuehler Bad", True), ("Hu\u0308lsenfu\u0308hler Bad", True), ("Ru\u0308cklauf", True),
     ("Hülsenfühler Vorlauf", False), ("Hülse", False), ("Fühler Büro", False),
     # Earlier versions created these as further room sensors, they keep their entity
     ("Hülsenfühler Temperatur Büro", False), ("Hülsenfühler Feuchte", False),
     # The return flow wins as before
     ("Hülsenfühler Rücklauf Temp", True),
     # "rl" as a separate word in any case, and the plural
     ("bathroom_rl", True), ("RL_Bad", True), ("bad-rl", True), ("Bad rl 1", True), ("Bad_Rl_1", True),
     ("Rückläufe Bad", True), ("RUECKLAEUFE", True), ("Ru\u0308ckla\u0308ufe", True),
     ("Karl", False), ("Perle", False), ("Karl-Heinz", False), ("girl_1", False), ("rl1", False),
     # These stay further room sensors too, "RL" in capitals is recognized as before
     ("bad_rl_temp", False), ("Rückläufe Temperatur", False), ("rl_feuchte", False),
     ("Vorlauf_rl", False), ("Temp RL", True)],
)
def test_is_return_sensor(description, expected):
    assert helpers.is_return_sensor(description) is expected


def test_relay_outputs_in_percent():
    assert helpers.scale_relay_outputs({"4": 1, "5": 0, "6": "1", "7": 1.0}) == {"4": 100, "5": 0, "6": 100, "7": 100}
    # Only "on" is scaled; other values, booleans and text stay as they are
    assert helpers.scale_relay_outputs({"1": 50, "2": True, "3": "open", "4": None, "5": 0.5}) == {
        "1": 50, "2": True, "3": "open", "4": None, "5": 0.5,
    }
    assert helpers.room_outputs({" 4": 1, "5": 0}, True) == {"4": 100, "5": 0}
    assert helpers.room_outputs({" 4": 1, "5": 0}, False) == {"4": 1, "5": 0}
    assert helpers.room_outputs(None, True) == {}
    assert helpers.valve_position(helpers.room_outputs({"4": 1, "5": 0}, True)) == 50.0


@pytest.mark.parametrize(
    ("ausgang", "expected"),
    [({"4": 1}, True), ({"4": 0, "5": 37}, True), ({"4": "1"}, True), ({"4": 0, "5": 0.0}, False),
     ({"4": 0, "5": "open"}, False), ({"4": "open"}, None), ({"4": True}, None), ({"4": "nan"}, None),
     ({}, None), (None, None), ([1], None)],
)
def test_any_output_active(ausgang, expected):
    assert helpers.any_output_active(ausgang) is expected


@pytest.mark.parametrize(
    ("sensor", "expected"),
    [
        ({"name": "a", "beschreibung": "LuftFeuchte Bad"}, "humidity"),
        ({"name": "a", "beschreibung": "Humidity"}, "humidity"),
        ({"name": "a", "beschreibung": "Bodentemperatur"}, "temperature"),
        ({"name": "a", "beschreibung": "TEMP 2", "raumtemperatursensor": "false"}, "temperature"),
        ({"name": "a", "beschreibung": "Temperatur und Feuchte"}, None),
        ({"name": "a", "beschreibung": "Sensor 3"}, None),
        ({"name": "a", "beschreibung": "Rücklauf Temperatur"}, None),
        ({"name": "a", "beschreibung": "Temperatur", "raumtemperatursensor": True}, None),
        ({"name": "a", "beschreibung": "Temperatur", "raumtemperatursensor": "TRUE"}, None),
        ({"name": "a", "beschreibung": 5}, None),
        ({"name": "", "beschreibung": "Temperatur"}, None),
        ({"beschreibung": "Temperatur"}, None),
        ("sensor", None),
        (None, None),
    ],
)
def test_classify_room_sensor(sensor, expected):
    assert helpers.classify_room_sensor(sensor) == expected


@pytest.mark.parametrize(
    ("sensor", "expected"),
    [
        ({"name": "a", "beschreibung": "Estrich"}, True),
        ({"name": "a", "beschreibung": None}, True),
        ({"name": "a", "beschreibung": {"b": 1}}, True),
        ({"name": "b", "beschreibung": "Estrich"}, False),
        ({"name": "b", "beschreibung": "Rücklauf Bad"}, True),
        ({"name": "a", "beschreibung": "Estrich", "raumtemperatursensor": True}, False),
        ({"name": {"a": 1}, "beschreibung": "Estrich"}, False),
        ({}, False),
    ],
)
def test_is_return_flow(sensor, expected):
    assert helpers.is_return_flow(sensor, ["a"]) is expected


def test_return_sensor_choices_skip_malformed_data():
    data = ["no floor", {"id": 1, "etagenname": "EG", "raeume": ["no room", {"id": 2, "name": "Bad", "sensoren": 5}, {
        "id": 3, "sensoren": [{"name": "a", "beschreibung": "Estrich"}, {"name": "a", "beschreibung": "Twice"}]}]},
        {"id": 4, "raeume": None}]
    assert helpers.return_sensor_choices(data, ["gone"]) == [("a", "EG / 3: Estrich (a)"), ("gone", "gone")]
    assert helpers.return_sensor_choices(None, []) == []


# --- hub info -------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("info", "expected"),
    [
        ({"sw-date": "2026-03-01", "branch": "stable", "hw": "4"}, {"sw_version": "2026-03-01 (stable)", "hw_version": "4"}),
        ({"sw-date": " 2026-03-01 "}, {"sw_version": "2026-03-01"}),
        ({"sw-date": 20260301, "branch": " "}, {"sw_version": "20260301"}),
        ({"hw": 4.2, "branch": "stable"}, {"hw_version": "4.2"}),
        ({"sw-date": True, "hw": ["4"]}, {}),
        ({"sw-date": "", "hw": None}, {}),
        ({}, {}),
        ([], {}),
        (None, {}),
        ("info", {}),
    ],
)
def test_hub_versions(info, expected):
    assert helpers.hub_versions(info) == expected


# --- scenes ---------------------------------------------------------------------------

def _scene(scene_id=3, rooms=(ROOM_10_LABEL,), **extra):
    return {"id": scene_id, "raeume": [{"name": name} for name in rooms], **extra}


def test_scene_for_exactly_this_room_is_allowed():
    assert helpers.check_scene_for_room([_scene()], 3, ROOM_10_LABEL, ALL_LABELS) is None
    # "active" only tells whether the scene is applied right now
    scenes = [{"id": "3", "raeume": [{"name": " floor 1 /  ROOM 10", "active": False}]}]
    assert helpers.check_scene_for_room(scenes, 3, ROOM_10_LABEL, ALL_LABELS) is None


@pytest.mark.parametrize(
    ("scenes", "expected"),
    [
        (None, ("scene_list_unavailable", {})),
        ({"id": 3}, ("scene_list_unavailable", {})),
        ([_scene(), _scene()], ("scene_list_unavailable", {})),
        ([{"id": 3}], ("scene_list_unavailable", {})),
        ([{"id": 3, "raeume": [ROOM_10_LABEL]}], ("scene_list_unavailable", {})),
        ([{"id": 3, "raeume": [{"name": 10}]}], ("scene_list_unavailable", {})),
        ([], ("unknown_scene", {"scene_id": "3"})),
        ([_scene(4), "x", {"id": True}, {"id": None}, {"id": "three"}], ("unknown_scene", {"scene_id": "3"})),
        ([_scene(rooms=(ROOM_10_LABEL, "Floor 1 / Room 11"), Name="Away")],
         ("scene_not_single_room", {"scene_id": "3", "scene": "Away", "rooms": f"{ROOM_10_LABEL}, Floor 1 / Room 11"})),
        ([_scene(rooms=("Floor 1 / Room 11",), name="Other")],
         ("scene_not_single_room", {"scene_id": "3", "scene": "Other", "rooms": "Floor 1 / Room 11"})),
        ([_scene(rooms=())], ("scene_not_single_room", {"scene_id": "3", "scene": "3", "rooms": "-"})),
    ],
)
def test_scene_is_refused(scenes, expected):
    assert helpers.check_scene_for_room(scenes, 3, ROOM_10_LABEL, ALL_LABELS) == expected


def test_scene_for_a_room_name_that_is_not_unique():
    labels = [*ALL_LABELS, "floor 1 / room 10"]
    assert helpers.check_scene_for_room([_scene()], 3, ROOM_10_LABEL, labels) == (
        "scene_room_ambiguous", {"room": ROOM_10_LABEL},
    )
    assert helpers.check_scene_for_room([_scene()], 3, ROOM_10_LABEL, []) == (
        "scene_room_ambiguous", {"room": ROOM_10_LABEL},
    )


def test_scene_lists():
    scenes = [_scene(3, Name="Eco"), _scene(4, rooms=(ROOM_10_LABEL, "Floor 1 / Room 11")), _scene("5", name="Night"),
              {"id": True, "raeume": []}, {"id": "x"}, "scene"]
    assert helpers.scenes_for_room(scenes, ROOM_10_LABEL, ALL_LABELS) == [
        {"id": 3, "name": "Eco"}, {"id": 5, "name": "Night"},
    ]
    assert helpers.scenes_for_room(None, ROOM_10_LABEL, ALL_LABELS) == []
    assert helpers.scene_summaries(None) == []
    assert helpers.scene_summaries(scenes)[1] == {
        "id": 4, "name": "4", "rooms": [ROOM_10_LABEL, "Floor 1 / Room 11"],
    }
    assert [helpers.scene_int_id(scene) for scene in scenes] == [3, 4, 5, None, None, None]
    assert helpers.scene_int_id({"id": None}) is None


# --- times ----------------------------------------------------------------------------

async def test_parse_transmission(hass):
    await hass.config.async_set_time_zone("Europe/Berlin")
    berlin = ZoneInfo("Europe/Berlin")
    expected = datetime(2026, 10, 30, 15, 10, tzinfo=berlin)
    assert helpers.parse_transmission("30.10.2026 15:10") == expected
    assert helpers.parse_transmission(" 30.10.2026 15:10:19 ") == expected.replace(second=19)
    assert helpers.parse_transmission("15:10:19 30.10.2026") == expected.replace(second=19)
    assert helpers.parse_transmission("15:10 30.10.2026") == expected
    assert helpers.parse_transmission("30.10.2026 15:10").utcoffset() == timedelta(hours=1)
    assert helpers.parse_transmission("30.06.2026 15:10").utcoffset() == timedelta(hours=2)
    # The repeated hour at the end of summer time: the first one is used
    assert helpers.parse_transmission("25.10.2026 02:30").utcoffset() == timedelta(hours=2)
    for unreadable in (None, "", "  ", "2026-10-30 15:10", "31.02.2026 10:00", "soon", 5, ["30.10.2026 15:10"]):
        assert helpers.parse_transmission(unreadable) is None


async def test_parse_mode_end(hass):
    await hass.config.async_set_time_zone("Europe/Berlin")
    assert helpers.parse_mode_end(" 2026-12-24 18:30:00 ") == datetime(
        2026, 12, 24, 18, 30, tzinfo=ZoneInfo("Europe/Berlin")
    )
    for unreadable in (None, "", "24.12.2026 18:30", "2026-12-24", 5):
        assert helpers.parse_mode_end(unreadable) is None


async def test_collect_stale(hass):
    await hass.config.async_set_time_zone("UTC")
    now = datetime(2026, 10, 30, 15, 30, tzinfo=ZoneInfo("UTC"))
    threshold = timedelta(minutes=15)
    assert helpers.transmission_age(now + timedelta(minutes=5), now) == timedelta(0)
    assert helpers.transmission_age(now - timedelta(minutes=5), now) == timedelta(minutes=5)

    def sensor(name: str, minute: str) -> dict:
        return {"name": name, "beschreibung": name.upper(), "letzte_uebertragung": f"30.10.2026 {minute}"}

    data = [{"id": 1, "raeume": [
        {"id": 10, "name": "Bad", "sensoren": [sensor("a", "15:15"), sensor("b", "15:14"), sensor("c", "16:00")]},
        {"id": 11, "sensoren": [sensor("d", "09:00"), {"name": "e"}, "f"]},
        {"id": 12},
    ]}]
    newest, count, stale = helpers.collect_stale(data, now, threshold)
    assert newest == datetime(2026, 10, 30, 16, 0, tzinfo=ZoneInfo("UTC"))
    # Exactly the threshold is not stale yet
    assert count == 2
    assert stale == [
        {"room": "Room 11", "sensor": "D", "name": "d", "last_transmission": "2026-10-30T09:00:00+00:00"},
        {"room": "Bad", "sensor": "B", "name": "b", "last_transmission": "2026-10-30T15:14:00+00:00"},
    ]
    assert helpers.collect_stale(None, now, threshold) == (None, 0, [])

    many = [{"id": 1, "raeume": [{"id": 10, "sensoren": [sensor(str(i), f"10:{i:02d}") for i in range(30)]}]}]
    newest, count, stale = helpers.collect_stale(many, now, threshold)
    assert count == 30
    assert [item["name"] for item in stale] == [str(i) for i in range(helpers.MAX_STALE_SENSORS)]


# --- network search -------------------------------------------------------------------

def test_local_ip_and_network():
    sock = Mock()
    sock.getsockname.return_value = ("10.20.30.7", 54321)
    with patch.object(helpers.socket, "socket", return_value=sock):
        assert helpers.get_local_ip() == "10.20.30.7"
    sock.close.assert_called_once_with()
    with patch.object(helpers.socket, "socket", side_effect=OSError("no network")):
        assert helpers.get_local_ip() is None

    assert helpers.get_network_from_ip("10.20.30.7") == "10.20.30.0/24"
    assert helpers.get_network_from_ip("not an address") is None


async def test_host_with_the_login_page_is_a_controme_system(hass, aioclient_mock):
    aioclient_mock.get(LOGIN_URL, text=LOGIN_PAGE)
    found = await helpers.test_controme_host(async_get_clientsession(hass), HOST)
    assert found == {"url": HOST, "title": f"Controme at {HOST}"}


@pytest.mark.parametrize(
    "answer",
    [
        {"text": "<title>Router</title>"},
        {"status": 404, "text": LOGIN_PAGE},
        {"exc": aiohttp.ClientConnectionError()},
        {"exc": TimeoutError()},
        {"content": b"\xff\xfe\xfa"},
    ],
    ids=["other-page", "http-404", "connection-error", "timeout", "unreadable"],
)
async def test_other_hosts_are_skipped(hass, aioclient_mock, answer):
    aioclient_mock.get(LOGIN_URL, **answer)
    assert await helpers.test_controme_host(async_get_clientsession(hass), HOST) is None


@pytest.fixture
def probe():
    """The check of a single host, so that no address is ever contacted."""
    systems: set[str] = set()

    async def check(_session, ip):
        if ip in systems:
            return {"url": ip, "title": f"Controme at {ip}"}
        if ip.endswith(".66"):
            raise RuntimeError("unexpected")
        return None

    with (
        patch.object(helpers, "test_controme_host", AsyncMock(side_effect=check)) as mock,
        patch.object(helpers, "get_local_ip", return_value="10.20.30.7"),
    ):
        mock.systems = systems
        yield mock


def _probed(probe) -> list[str]:
    return [call.args[1] for call in probe.await_args_list]


async def test_scan_of_the_local_network(hass, probe):
    probe.systems.update({"10.20.30.45", "10.20.30.50"})
    found = await helpers.scan_network()
    assert found == [{"url": "10.20.30.45", "title": "Controme at 10.20.30.45"},
                     {"url": "10.20.30.50", "title": "Controme at 10.20.30.50"}]
    probed = _probed(probe)
    # The search stops after the block of 40 addresses with a system; the own address is left out
    assert len(probed) == 80
    assert "10.20.30.7" not in probed
    assert set(probed) <= {f"10.20.30.{last}" for last in range(1, 255)}


async def test_scan_without_a_system(hass, probe):
    assert await helpers.scan_network() == []
    # 254 addresses without the own one; a failing check of one host does not stop the search
    assert len(_probed(probe)) == 253
    assert "10.20.30.66" in _probed(probe)


async def test_scan_tries_common_addresses_first(hass, probe):
    probe.systems.add("192.168.1.200")
    found = await helpers.scan_network(["192.168.1.0/24"])
    assert [system["url"] for system in found] == ["192.168.1.200"]
    probed = _probed(probe)
    assert len(probed) == 40
    assert set(probed[:4]) == {"192.168.1.10", "192.168.1.20", "192.168.1.100", "192.168.1.200"}


async def test_scan_of_several_networks(hass, probe):
    probe.systems.add("10.9.9.2")
    found = await helpers.scan_network(["not a network", "10.8.8.0/30", "10.9.9.0/30"])
    assert [system["url"] for system in found] == ["10.9.9.2"]
    assert _probed(probe) == ["10.8.8.1", "10.8.8.2", "10.9.9.1", "10.9.9.2"]


@pytest.mark.parametrize("local_ip", [None, "not an address"])
async def test_scan_without_a_known_local_network_uses_the_default(hass, probe, local_ip):
    with patch.object(helpers, "get_local_ip", return_value=local_ip):
        assert await helpers.scan_network() == []
    probed = _probed(probe)
    assert len(probed) == 254
    assert set(probed) == {f"192.168.1.{last}" for last in range(1, 255)}


async def test_scan_goes_on_after_an_unexpected_error_in_one_network(hass, probe):
    probe.systems.add("10.9.9.1")
    with patch.object(helpers, "get_local_ip", side_effect=[RuntimeError("boom"), "10.20.30.7"]):
        found = await helpers.scan_network(["10.8.8.0/30", "10.9.9.0/30"])
    assert [system["url"] for system in found] == ["10.9.9.1"]
    assert _probed(probe) == ["10.9.9.1", "10.9.9.2"]
