"""Offline tests for the Controme write actions (no Home Assistant, no network).

Run with: python tests/test_write_actions.py
"""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ha_stubs  # noqa: E402

ha_stubs.install(timezone(timedelta(hours=1)))

import custom_components.controme as integration  # noqa: E402
from custom_components.controme import api, climate, config_flow, helpers, services, websocket  # noqa: E402

SESSION = ha_stubs.SESSION
HVACMode = ha_stubs.HVACMode
class ReauthEntry:
    """The config entry as far as a refused write uses it."""

    def __init__(self):
        self.reauth_started = 0

    def async_start_reauth(self, hass):
        self.reauth_started += 1


class FakeHass:
    def __init__(self):
        self.reauth_entry = ReauthEntry()
        entry = self.reauth_entry
        self.config_entries = type("Entries", (), {
            "async_get_entry": lambda _self, entry_id: entry if entry_id == "entry1" else None})()


class FakeCoordinator:
    def __init__(self, data):
        self.data = data
        self.hass = FakeHass()
        self.last_update_success = True
        self.refreshes = 0
        self.scenes = None
        self.room_icons = {}
        self.scenes_invalidated = 0

    def async_add_scene_listener(self, listener):
        return lambda: None

    async def async_request_refresh(self):
        self.refreshes += 1

    def invalidate_scenes(self):
        self.scenes_invalidated += 1


def make_climate(room=None):
    """Return a climate entity for room 13 (or the given room dict) on floor 5."""
    room = room or {"id": 13, "name": "Testraum", "temperatur": 21.7, "solltemperatur": 21.0,
                    "betriebsart": "Heating"}
    floor = {"id": 5, "raeume": [room]}
    room["floor_id"], room["room_id"] = 5, room.get("id", "5_0")
    entry = type("Entry", (), {"data": {"api_url": BASE, "haus_id": "1", "user": USER,
                                        "password": PASSWORD}, "options": {},
                               "entry_id": "entry1"})()
    coordinator = FakeCoordinator([floor])
    return climate.ContromeClimate(coordinator, entry, room, {}), coordinator


FakeResponse = ha_stubs.FakeResponse
BASE = "http://controme.local"
USER, PASSWORD = "ha-user", "s3cret-pw"


class LogCapture(logging.Handler):
    """Collect all log output of the integration."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


LOGS = LogCapture()
logging.getLogger("custom_components.controme").addHandler(LOGS)
logging.getLogger("custom_components.controme").setLevel(logging.DEBUG)


def reset():
    SESSION.posts.clear()
    SESSION.gets.clear()
    SESSION.post_responses.clear()
    SESSION.get_responses.clear()


def post(endpoint, data, base_url=None):
    return asyncio.run(api.async_post(None, base_url or BASE, endpoint, data, USER, PASSWORD))


def raises(exc_type, func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except exc_type as err:
        return err
    raise AssertionError(f"{exc_type.__name__} not raised")


def assert_no_credentials(*texts):
    for text in texts:
        assert PASSWORD not in str(text), f"password leaked: {text}"
        assert USER not in str(text), f"user leaked: {text}"


# S4-01: URLs and bodies
def test_soll_url_and_body():
    reset()
    assert post(api.room_write_url(BASE, "1", "soll", 13), {"soll": "21.0"}) == ""
    assert SESSION.posts == [{
        "url": "http://controme.local/set/json/v1/1/soll/13/",
        "data": {"soll": "21.0", "user": USER, "password": PASSWORD},
        "timeout": api.REQUEST_TIMEOUT,
    }]


def test_credentials_cannot_be_overridden_by_data():
    reset()
    post(api.room_write_url(BASE, "1", "soll", 13), {"soll": "21.0", "user": "x", "password": "y"})
    assert SESSION.posts[0]["data"]["user"] == USER
    assert SESSION.posts[0]["data"]["password"] == PASSWORD


# S4-01: guard against writes for all rooms
def test_guard_blocks_writes_without_room():
    reset()
    blocked = [
        (f"{BASE}/set/json/v1/1/rooms/", {"action": "betriebsart", "value": "off"}),
        (f"{BASE}/set/json/v1/1/rooms", {"action": "betriebsart", "value": "off"}),
        (f"{BASE}/set/json/v1/1/soll/", {"soll": "21.0"}),
        (f"{BASE}/set/json/v1/1/ziel/", {"ziel": "21.0", "duration": "default"}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"duration": "2"}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": ""}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": None}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": "1,2"}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": "abc"}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": "-13"}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": "13\n"}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": " 13"}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": "5_0"}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": True}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/1/", {"room_id": ["13"]}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/x/", {"room_id": "13"}),
        (f"{BASE}/set/json/v1/1/temperaturszenen/", {"room_id": "13"}),
        (f"{BASE}/set/json/v1/1/soll/13/\n", {"soll": "21.0"}),
        (f"{BASE}/set/json/v1/1/rooms/1_0/", {"action": "betriebsart", "value": "off"}),
        (f"{BASE}/set/json/v1/1/rooms/13/", {"action": "betriebsart", "value": "off"}),
        (f"{BASE}/set/json/v1/1/rooms/13/extra/", {"action": "betriebsart", "value": "off"}),
        (f"{BASE}/set/json/v1/1/quickui/", {"duration": "60"}),
        (f"{BASE}/set/json/v1/1/rooms/?id=13", {"action": "betriebsart", "value": "off"}),
    ]
    for endpoint, data in blocked:
        err = raises(ha_stubs.HomeAssistantError, post, endpoint, data)
        assert (err.translation_domain, err.translation_key) == ("controme", "invalid_write_target")
    assert SESSION.posts == [], SESSION.posts


# S4b-01: scene writes with a numeric room_id pass the guard, also with a path prefix
def test_guard_allows_scene_with_room_id():
    for base, room_id in ((BASE, "13"), (BASE, 13), ("http://host/controme", "13")):
        reset()
        url = api.scene_write_url(base, "1", 2)
        post(url, {"room_id": room_id, "duration": "2"}, base_url=base)
        assert SESSION.posts[0]["url"] == f"{base}/set/json/v1/1/temperaturszenen/2/"
        assert SESSION.posts[0]["data"]["room_id"] == room_id
    reset()
    for base, endpoint, data in (
        ("http://host/controme", "http://host/controme/set/json/v1/1/temperaturszenen/2/", {}),
        ("http://host/controme", "http://host/controme/set/json/v1/1/temperaturszenen/2/", {"room_id": ""}),
        ("http://host", "http://host/controme/set/json/v1/1/temperaturszenen/2/", {"room_id": "13"}),
    ):
        err = raises(ha_stubs.HomeAssistantError, post, endpoint, data, base)
        assert err.translation_key == "invalid_write_target"
    assert SESSION.posts == []


# R8-04: guard relative to the base URL (path prefix)
def test_guard_with_path_prefix():
    for base in ("http://host/controme", "http://host/controme/", "https://host:8443/a/b"):
        reset()
        url = api.room_write_url(base, "1", "ziel", 13)
        assert url == f"{base.rstrip('/')}/set/json/v1/1/ziel/13/"
        post(url, {"ziel": "21.5", "duration": "default"}, base_url=base)
        assert [p["url"] for p in SESSION.posts] == [url]
    blocked = [
        # Prefixed endpoint but base URL without the prefix (and vice versa)
        ("http://host", "http://host/controme/set/json/v1/1/soll/13/"),
        ("http://host/controme", "http://host/set/json/v1/1/soll/13/"),
        # Other host or a base URL that is only a string prefix
        ("http://host", "http://other/set/json/v1/1/soll/13/"),
        ("http://host/con", "http://host/controme/set/json/v1/1/soll/13/"),
        # Prefix, but no room
        ("http://host/controme", "http://host/controme/set/json/v1/1/rooms/"),
        ("http://host/controme", "http://host/controme/set/json/v1/1/temperaturszenen/1/"),
        ("http://host/controme", "http://host/controme/set/json/v1/1/soll/13/?x=1"),
        ("http://host/controme", "http://host/controme/set/json/v1/1/soll/13/#x"),
    ]
    reset()
    for base, endpoint in blocked:
        err = raises(ha_stubs.HomeAssistantError, post, endpoint, {"soll": "21.0"}, base)
        assert err.translation_key == "invalid_write_target", endpoint
    assert SESSION.posts == []


def test_climate_with_path_prefix():
    reset()
    entity, _ = make_climate()
    entity._base_url = "http://host/controme"
    asyncio.run(entity.async_set_temperature(temperature=21.0))
    assert SESSION.posts[0]["url"] == "http://host/controme/set/json/v1/1/soll/13/"


# S4-01: error mapping
def test_403_auth_failed():
    reset()
    SESSION.post_responses.append(FakeResponse(403, "Forbidden"))
    err = raises(ha_stubs.HomeAssistantError, post, api.room_write_url(BASE, 1, "soll", 13), {"soll": "21.0"})
    assert (err.translation_domain, err.translation_key) == ("controme", "auth_failed")


def test_500_and_timeout_write_failed():
    for response, detail in ((FakeResponse(500, "boom"), "HTTP 500"),
                             (TimeoutError(), "TimeoutError"),
                             (ha_stubs.ClientError(f"POST failed user={USER} password={PASSWORD}"), "ClientError")):
        reset()
        SESSION.post_responses.append(response)
        err = raises(ha_stubs.HomeAssistantError, post, api.room_write_url(BASE, 1, "soll", 13), {"soll": "21.0"})
        assert err.translation_key == "write_failed"
        assert err.translation_placeholders == {"error": detail}
        assert_no_credentials(err, err.translation_placeholders)


def test_response_logged_shortened_without_credentials():
    reset()
    LOGS.messages.clear()
    SESSION.post_responses.append(FakeResponse(200, "x" * 1000))
    post(api.room_write_url(BASE, 1, "soll", 13), {"soll": "21.0"})
    assert any("x" * api.MAX_LOGGED_RESPONSE in message for message in LOGS.messages)
    assert not any("x" * (api.MAX_LOGGED_RESPONSE + 1) in message for message in LOGS.messages)
    assert_no_credentials(*LOGS.messages)


# S4-01: set_temperature (soll) through the climate entity
def test_climate_set_temperature_soll():
    reset()
    entity, coordinator = make_climate()
    asyncio.run(entity.async_set_temperature(temperature=21.5))
    assert [p["url"] for p in SESSION.posts] == ["http://controme.local/set/json/v1/1/soll/13/"]
    assert SESSION.posts[0]["data"] == {"soll": "21.5", "user": USER, "password": PASSWORD}
    assert coordinator.refreshes == 1


# R8-01: hvac mode is read only again (same as 2.1.0)
def test_hvac_modes_only_reported_mode():
    entity, _ = make_climate()
    assert entity._attr_hvac_modes == [HVACMode.HEAT]
    assert entity._attr_hvac_mode == HVACMode.HEAT
    assert entity._attr_supported_features == ha_stubs.ClimateEntityFeature.TARGET_TEMPERATURE
    for betriebsart, mode in (("off", HVACMode.OFF), ("cooling", HVACMode.COOL), (0, HVACMode.COOL),
                              (1, HVACMode.OFF), (3, HVACMode.HEAT)):
        entity, _ = make_climate({"id": 13, "name": "R", "betriebsart": betriebsart})
        assert entity._attr_hvac_modes == [mode]
        assert entity._attr_hvac_mode == mode
    assert "async_turn_on" not in vars(climate.ContromeClimate)
    assert "async_turn_off" not in vars(climate.ContromeClimate)


def test_set_hvac_mode_never_writes():
    for mode in (HVACMode.OFF, HVACMode.COOL):
        reset()
        entity, coordinator = make_climate()
        err = raises(ha_stubs.ServiceValidationError, asyncio.run, entity.async_set_hvac_mode(mode))
        assert (err.translation_domain, err.translation_key) == ("controme", "hvac_mode_not_supported")
        assert err.translation_placeholders == {"mode": str(mode)}
        assert SESSION.posts == [] and SESSION.gets == []
        assert coordinator.refreshes == 0
    # The current mode is a no-op
    reset()
    entity, _ = make_climate()
    asyncio.run(entity.async_set_hvac_mode(HVACMode.HEAT))
    assert SESSION.posts == []


def test_synthetic_room_error_translated():
    reset()
    entity, _ = make_climate({"name": "Floor", "temperatur": 20.0, "betriebsart": "Heating"})
    err = raises(ha_stubs.ServiceValidationError, asyncio.run, entity.async_set_temperature(temperature=21.0))
    assert (err.translation_domain, err.translation_key) == ("controme", "not_a_room")
    assert err.translation_placeholders == {"room_id": "5_0"}
    assert SESSION.posts == []


def test_services_need_loaded_entry():
    ha_stubs.UNLOADED_ENTRIES.add("entry1")
    try:
        reset()
        entity, _ = make_climate()
        err = raises(ha_stubs.ServiceValidationError, asyncio.run,
                     entity.async_set_temporary_temperature(temperature=21.0))
        assert err.translation_key == "service_config_entry_not_loaded"
        assert SESSION.posts == [] and SESSION.gets == []
    finally:
        ha_stubs.UNLOADED_ENTRIES.clear()


def test_all_raised_errors_are_translated():
    # Every HomeAssistantError/ServiceValidationError raised in the integration
    # uses translation_domain/translation_key and no plain text message
    import re
    package = ha_stubs.ROOT / "custom_components" / "controme"
    translations = json.loads((package / "translations" / "en.json").read_text(encoding="utf-8"))
    used = set()
    for path in package.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for match in re.finditer(r"raise (HomeAssistantError|ServiceValidationError)\(([^)]*)", source):
            assert "translation_key=" in match.group(2), f"{path.name}: {match.group(0)}"
            assert "translation_domain=DOMAIN" in match.group(2), f"{path.name}: {match.group(0)}"
            used.update(re.findall(r'translation_key="([a-z_]+)"', match.group(2)))
    assert used, "no translated errors found"
    assert used <= set(translations["exceptions"]), used - set(translations["exceptions"])


# S4-03: temporary temperature
def test_ziel_with_and_without_duration():
    for duration, expected in ((None, "default"), (2, "2"), (1440, "1440")):
        reset()
        entity, coordinator = make_climate()
        if duration is None:
            asyncio.run(entity.async_set_temporary_temperature(temperature=21.5))
        else:
            asyncio.run(entity.async_set_temporary_temperature(temperature=21.5, duration=duration))
        assert SESSION.posts[0]["url"] == "http://controme.local/set/json/v1/1/ziel/13/"
        assert SESSION.posts[0]["data"] == {"ziel": "21.5", "duration": expected,
                                            "user": USER, "password": PASSWORD}
        assert entity._attr_native_target_temperature == 21.5


# R8-03: optimistic value, refresh delayed by async_call_later, cancelled on removal
def test_ziel_delayed_refresh():
    reset()
    ha_stubs.CALL_LATER.clear()
    entity, coordinator = make_climate()
    asyncio.run(entity.async_set_temporary_temperature(temperature=21.5, duration=5))
    # Optimistic value written at once, no immediate refresh
    assert entity._attr_native_target_temperature == 21.5 and entity.writes == 1
    assert coordinator.refreshes == 0
    assert [call["delay"] for call in ha_stubs.CALL_LATER] == [climate.DELAYED_REFRESH_SECONDS]
    assert climate.DELAYED_REFRESH_SECONDS == 10
    # A second call replaces the pending refresh
    asyncio.run(entity.async_set_temporary_temperature(temperature=22.0))
    assert ha_stubs.CALL_LATER[0]["cancelled"] is True
    assert ha_stubs.CALL_LATER[1]["cancelled"] is False
    # When the timer fires, the coordinator is refreshed
    asyncio.run(ha_stubs.CALL_LATER[1]["action"](None))
    assert coordinator.refreshes == 1
    assert entity._unsub_delayed_refresh is None


def test_ziel_delayed_refresh_cancelled_on_remove():
    reset()
    ha_stubs.CALL_LATER.clear()
    entity, coordinator = make_climate()
    asyncio.run(entity.async_added_to_hass())
    asyncio.run(entity.async_set_temporary_temperature(temperature=21.5))
    # Cancelled via async_on_remove, without overriding async_will_remove_from_hass
    assert "async_will_remove_from_hass" not in vars(climate.ContromeClimate)
    entity.simulate_remove()
    assert ha_stubs.CALL_LATER[0]["cancelled"] is True
    assert entity._unsub_delayed_refresh is None
    assert coordinator.refreshes == 0
    # Removal without a pending refresh is fine as well
    entity, _ = make_climate()
    asyncio.run(entity.async_added_to_hass())
    entity.simulate_remove()


def test_ziel_synthetic_room():
    reset()
    entity, _ = make_climate({"name": "Floor", "temperatur": 20.0})
    raises(ha_stubs.ServiceValidationError, asyncio.run, entity.async_set_temporary_temperature(temperature=21.0))
    assert SESSION.posts == []


def test_service_temperature_limits():
    for value, expected in ((5, 5.0), ("21.5", 21.5), (30, 30.0), (22.0, 22.0)):
        assert services.validate_temperature(value) == expected
    for value in (4.5, 30.5, 35, 21.3, "abc", None, True):
        raises(ha_stubs.Invalid, services.validate_temperature, value)


def test_service_duration_limits():
    for value, expected in ((1, 1), ("2", 2), (1440, 1440), (60.0, 60)):
        assert services.validate_duration(value) == expected
    for value in (0, -1, 1441, 1.5, "abc", None, True):
        raises(ha_stubs.Invalid, services.validate_duration, value)


def test_services_registered_in_async_setup():
    registry = sys.modules["homeassistant.helpers.service"].registered
    registry.clear()
    assert asyncio.run(integration.async_setup(None, {})) is True
    registered = {name: kwargs for _domain, name, kwargs in registry}
    assert all(domain == "controme" for domain, _name, _kwargs in registry)
    assert registered["set_temporary_temperature"]["entity_domain"] == "climate"
    assert registered["set_temporary_temperature"]["func"] == "async_set_temporary_temperature"


def test_services_yaml_matches_schema():
    try:
        import yaml
    except ImportError as err:
        raise unittest.SkipTest("PyYAML not installed") from err
    path = ha_stubs.ROOT / "custom_components" / "controme" / "services.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fields = data["set_temporary_temperature"]["fields"]
    assert fields["temperature"]["selector"]["number"] == {
        "min": 5, "max": 30, "step": 0.5, "unit_of_measurement": "°C", "mode": "box"}
    assert fields["duration"]["selector"]["number"]["min"] == 1
    assert fields["duration"]["selector"]["number"]["max"] == 1440
    assert data["set_temporary_temperature"]["target"]["entity"] == {
        "integration": "controme", "domain": "climate"}
    assert set(data) == {"set_temporary_temperature", "set_permanent_temperature", "activate_scene",
                         "reset_temporary_temperature"}
    assert set(data["set_permanent_temperature"]["fields"]) == {"temperature"}
    scene = data["activate_scene"]
    assert scene["target"]["entity"] == {"integration": "controme", "domain": "climate"}
    assert set(scene["fields"]) == {"scene_id", "duration"}
    assert scene["fields"]["scene_id"]["required"] is True
    assert scene["fields"]["scene_id"]["selector"]["number"]["min"] == 1
    assert scene["fields"]["duration"]["selector"]["number"]["max"] == 1440
    # Every service and field has a translation
    translations = json.loads((path.parent / "translations" / "en.json").read_text(encoding="utf-8"))
    for name, service_data in data.items():
        assert set(service_data.get("fields", {})) == set(translations["services"][name].get("fields", {})), name


def without_panel(attributes):
    """Return the attributes without the room description for the panel (S7-01)."""
    panel = {"floor_id", "floor_index", "room_id", "floor_name", "room_icon", "outputs"}
    return {key: value for key, value in attributes.items() if key not in panel}


def test_temporary_attributes_only_when_reported():
    entity, _ = make_climate()
    assert without_panel(entity.extra_state_attributes) == {}
    room = {"id": 13, "name": "R", "solltemperatur": 21.5, "is_temporary_mode": True,
            "mode_end_datetime": "2026-10-31 14:30:00", "perm_solltemperatur": "21.0"}
    entity, _ = make_climate(room)
    attributes = entity.extra_state_attributes
    assert attributes["temporary_mode"] is True
    assert attributes["temporary_until"].isoformat() == "2026-10-31T14:30:00+01:00"
    assert attributes["permanent_target_temperature"] == 21.0
    entity, _ = make_climate({"id": 13, "name": "R", "is_temporary_mode": "false",
                              "mode_end_datetime": ""})
    assert without_panel(entity.extra_state_attributes) == {"temporary_mode": False, "temporary_until": None}


# S4b-03: activate_scene service
def make_scene_climate(room_id=13):
    """Climate entity in a house with the 11 rooms of ALL_LABELS (room 13 = TEST_LABEL)."""
    floors = [{"id": n, "etagenname": f"Etage {n}", "raeume": [{"id": n, "name": f"Raum {n}"}]}
              for n in range(1, 11)]
    floors.append({"id": 50, "etagenname": "Test (ßÜÖÄüöä)",
                   "raeume": [{"id": 13, "name": "Testraum (ßÜÖÄüöä)", "solltemperatur": 21.0}]})
    floor = next(f for f in floors if f["raeume"][0]["id"] == room_id)
    room = floor["raeume"][0]
    room["floor_id"], room["room_id"] = floor["id"], room_id
    entry = type("Entry", (), {"data": {"api_url": BASE, "haus_id": "1", "user": USER,
                                        "password": PASSWORD}, "options": {},
                               "entry_id": "entry1"})()
    coordinator = FakeCoordinator(floors)
    return climate.ContromeClimate(coordinator, entry, room, {}), coordinator


def scene_call(entity, **kwargs):
    return asyncio.run(entity.async_activate_scene(**kwargs))


def test_activate_scene_single_room():
    for duration, expected in ((None, {"room_id": "13"}), (2, {"room_id": "13", "duration": "2"})):
        reset()
        ha_stubs.CALL_LATER.clear()
        entity, coordinator = make_scene_climate()
        SESSION.get_responses.append(FakeResponse(payload=LIVE_SCENES))
        SESSION.post_responses.append(FakeResponse(200, '{"roomlist": {"13": 21.5}, "time": "17:01"}'))
        if duration is None:
            scene_call(entity, scene_id=2)
        else:
            scene_call(entity, scene_id=2, duration=duration)
        assert SESSION.gets == ["http://controme.local/get/json/v1/1/temperaturszenen/"]
        assert len(SESSION.posts) == 1
        assert SESSION.posts[0]["url"] == "http://controme.local/set/json/v1/1/temperaturszenen/2/"
        assert SESSION.posts[0]["data"] == {**expected, "user": USER, "password": PASSWORD}
        # Refresh delayed like for the temporary temperature
        assert [call["delay"] for call in ha_stubs.CALL_LATER] == [climate.DELAYED_REFRESH_SECONDS]
        assert coordinator.refreshes == 0
        # S6-06: the delayed refresh reads the scene list again
        assert coordinator.scenes_invalidated == 1


def test_activate_scene_rejections_send_nothing():
    cases = [
        (13, 1, LIVE_SCENES, "scene_not_single_room"),   # "*" with all 11 rooms
        (13, 99, LIVE_SCENES, "unknown_scene"),
        (3, 2, LIVE_SCENES, "scene_not_single_room"),    # scene 2 on another room
        (13, 2, None, "scene_list_unavailable"),         # GET failed
        (13, 2, [{"id": 2, "raeume": "x"}], "scene_list_unavailable"),
    ]
    for room_id, scene_id, scenes, key in cases:
        reset()
        entity, coordinator = make_scene_climate(room_id)
        SESSION.get_responses.append(FakeResponse(500) if scenes is None else FakeResponse(payload=scenes))
        err = raises(ha_stubs.HomeAssistantError, scene_call, entity, scene_id=scene_id)
        assert (err.translation_domain, err.translation_key) == ("controme", key), (room_id, scene_id)
        # Only an unreadable scene list is a Controme problem; the rest are user errors
        assert isinstance(err, ha_stubs.ServiceValidationError) == (key != "scene_list_unavailable"), key
        assert SESSION.posts == [], (room_id, scene_id)
        assert coordinator.refreshes == 0
        assert coordinator.scenes_invalidated == 0


def test_activate_scene_ambiguous_room_name():
    reset()
    entity, coordinator = make_scene_climate()
    # A second room with the same "Etage / Raum" label
    coordinator.data.append({"id": 60, "etagenname": "TEST (ssÜÖÄüöä)",
                             "raeume": [{"id": 14, "name": "testraum (ßüöäüöä)"}]})
    SESSION.get_responses.append(FakeResponse(payload=LIVE_SCENES))
    err = raises(ha_stubs.ServiceValidationError, scene_call, entity, scene_id=2)
    assert err.translation_key == "scene_room_ambiguous"
    assert SESSION.posts == []


def test_activate_scene_synthetic_room_and_unloaded_entry():
    reset()
    entity, _ = make_climate({"name": "Floor", "temperatur": 20.0})
    err = raises(ha_stubs.ServiceValidationError, scene_call, entity, scene_id=2)
    assert err.translation_key == "not_a_room"
    ha_stubs.UNLOADED_ENTRIES.add("entry1")
    try:
        entity, _ = make_scene_climate()
        err = raises(ha_stubs.ServiceValidationError, scene_call, entity, scene_id=2)
        assert err.translation_key == "service_config_entry_not_loaded"
    finally:
        ha_stubs.UNLOADED_ENTRIES.clear()
    assert SESSION.posts == [] and SESSION.gets == []


def test_activate_scene_applied_to_other_rooms():
    reset()
    ha_stubs.CALL_LATER.clear()
    LOGS.messages.clear()
    entity, _ = make_scene_climate()
    SESSION.get_responses.append(FakeResponse(payload=LIVE_SCENES))
    SESSION.post_responses.append(FakeResponse(
        200, '{"roomlist": {"1": 5.0, "2": 23.5, "13": 21.5, "77": 20.0}, "time": "17:01"}'))
    err = raises(ha_stubs.HomeAssistantError, scene_call, entity, scene_id=2)
    assert err.translation_key == "scene_applied_to_other_rooms"
    assert err.translation_placeholders == {
        "scene_id": "2", "rooms": "Etage 1 / Raum 1, Etage 2 / Raum 2, Room 77"}
    assert any("Etage 1 / Raum 1" in message for message in LOGS.messages)
    assert_no_credentials(err, err.translation_placeholders, *LOGS.messages)
    # The refresh is scheduled anyway, so the UI shows the real state
    assert len(ha_stubs.CALL_LATER) == 1


def test_activate_scene_roomlist_missing_only_logged():
    for body in ("", "not json", '{"time": "17:01"}', '{"roomlist": [13]}', "[1, 2]"):
        reset()
        entity, _ = make_scene_climate()
        SESSION.get_responses.append(FakeResponse(payload=LIVE_SCENES))
        SESSION.post_responses.append(FakeResponse(200, body))
        scene_call(entity, scene_id=2)
        assert len(SESSION.posts) == 1, body


def test_service_scene_id_limits():
    for value, expected in ((1, 1), ("2", 2), (99.0, 99)):
        assert services.validate_scene_id(value) == expected
    for value in (0, -1, 1.5, "abc", None, True):
        raises(ha_stubs.Invalid, services.validate_scene_id, value)


def test_activate_scene_registered():
    registry = sys.modules["homeassistant.helpers.service"].registered
    registry.clear()
    asyncio.run(integration.async_setup(None, {}))
    registered = {name: kwargs for _domain, name, kwargs in registry}
    assert set(registered) == {"set_temporary_temperature", "set_permanent_temperature", "activate_scene",
                               "reset_temporary_temperature"}
    assert registered["set_permanent_temperature"]["func"] == "async_set_permanent_temperature"
    assert registered["activate_scene"]["entity_domain"] == "climate"
    assert registered["activate_scene"]["func"] == "async_activate_scene"
    # No scene entity platform
    assert "scene" not in [str(platform).lower() for platform in integration.PLATFORMS]


# S4b-02: pre-check of the scene list
TEST_LABEL = "Test (ßÜÖÄüöä) / Testraum (ßÜÖÄüöä)"
ALL_LABELS = [f"Etage {n} / Raum {n}" for n in range(1, 11)] + [TEST_LABEL]
STAR_SCENE = {"id": 1, "Name": "*", "raeume": [
    {"active": True, "temperatur": 21.0, "name": label} for label in ALL_LABELS]}
TEST_SCENE = {"id": 2, "Name": "HA-Test", "raeume": [
    {"active": False, "temperatur": 21.5, "name": TEST_LABEL}]}
LIVE_SCENES = [STAR_SCENE, TEST_SCENE]


def check_scene(scenes, scene_id, label=TEST_LABEL, labels=None):
    return helpers.check_scene_for_room(scenes, scene_id, label, ALL_LABELS if labels is None else labels)


def test_scene_check_single_room_ok():
    # "active": false does not matter, every listed room belongs to the scene
    assert check_scene(LIVE_SCENES, 2) is None
    assert check_scene([{"id": "2", "name": "lower", "raeume": TEST_SCENE["raeume"]}], 2) is None


def test_scene_check_star_scene_rejected():
    key, placeholders = check_scene(LIVE_SCENES, 1)
    assert key == "scene_not_single_room"
    assert placeholders["scene"] == "*" and placeholders["scene_id"] == "1"
    assert placeholders["rooms"].count(" / ") == 11


def test_scene_check_other_room_and_empty():
    assert check_scene(LIVE_SCENES, 2, label="Etage 1 / Raum 1")[0] == "scene_not_single_room"
    foreign = [{"id": 3, "Name": "Other", "raeume": [{"active": True, "name": "Etage 2 / Raum 2"}]}]
    assert check_scene(foreign, 3)[0] == "scene_not_single_room"
    empty = [{"id": 4, "Name": "Empty", "raeume": []}]
    assert check_scene(empty, 4) == ("scene_not_single_room", {"scene_id": "4", "scene": "Empty", "rooms": "-"})
    # A single room plus an inactive second room is still two rooms
    two = [{"id": 5, "Name": "Two", "raeume": [{"active": True, "name": TEST_LABEL},
                                                {"active": False, "name": "Etage 1 / Raum 1"}]}]
    assert check_scene(two, 5)[0] == "scene_not_single_room"


def test_scene_check_unknown_and_unreadable():
    assert check_scene(LIVE_SCENES, 99) == ("unknown_scene", {"scene_id": "99"})
    for scenes in (None, {}, "text", [{"id": 2, "Name": "x"}], [{"id": 2, "raeume": "x"}],
                   [{"id": 2, "raeume": [{"active": True}]}], [{"id": 2, "raeume": [None]}],
                   [{"id": 2, "raeume": [{"name": 13}]}], [TEST_SCENE, TEST_SCENE]):
        assert check_scene(scenes, 2) == ("scene_list_unavailable", {}), scenes
    assert check_scene([{"Name": "no id"}, {"id": True}, {"id": "x"}, None], 2)[0] == "unknown_scene"


def test_scene_check_names_normalized():
    import unicodedata
    decomposed = unicodedata.normalize("NFD", TEST_LABEL)
    variants = [decomposed, TEST_LABEL.upper(), "  Test (ßÜÖÄüöä)  /  Testraum   (ßÜÖÄüöä) "]
    for name in variants:
        scenes = [{"id": 2, "Name": "HA-Test", "raeume": [{"active": True, "name": name}]}]
        assert check_scene(scenes, 2) is None, name
    # casefold: "ß" equals "ss"
    assert check_scene(LIVE_SCENES, 2, label="test (ssüöäüöä) / testraum (ssüöäüöä)") is None


def test_scene_check_ambiguous_room_name():
    key, placeholders = check_scene(LIVE_SCENES, 2, labels=ALL_LABELS + [TEST_LABEL.lower()])
    assert key == "scene_room_ambiguous" and placeholders == {"room": TEST_LABEL}


def test_room_labels_from_temps():
    data = [{"id": 5, "etagenname": "Test (ßÜÖÄüöä)", "raeume": [{"id": 13, "name": "Testraum (ßÜÖÄüöä)"}]},
            {"id": 6, "raeume": [{"id": 14, "name": "Bad"}, {"id": 15}, None]}, None, {"id": 7, "raeume": "x"}]
    assert helpers.room_labels(data) == [(5, 13, TEST_LABEL), (6, 14, " / Bad")]


# S6-04: reset_temporary_temperature
def reset_call(entity):
    return asyncio.run(entity.async_reset_temporary_temperature())


def test_reset_without_perm_raises_and_sends_nothing():
    for extra in ({}, {"is_temporary_mode": True}, {"perm_solltemperatur": None},
                  {"perm_solltemperatur": "abc"}, {"perm_solltemperatur": "nan"},
                  {"perm_solltemperatur": True}):
        reset()
        ha_stubs.CALL_LATER.clear()
        entity, coordinator = make_climate({"id": 13, "name": "Testraum", "solltemperatur": 22.0, **extra})
        err = raises(ha_stubs.ServiceValidationError, reset_call, entity)
        assert (err.translation_domain, err.translation_key) == ("controme", "temporary_reset_unavailable")
        assert err.translation_placeholders == {"room_id": "13"}
        assert SESSION.posts == [], extra
        assert ha_stubs.CALL_LATER == [] and coordinator.refreshes == 0


def test_reset_not_temporary_does_nothing():
    for value in (False, "false", "0"):
        reset()
        ha_stubs.CALL_LATER.clear()
        LOGS.messages.clear()
        entity, coordinator = make_climate({"id": 13, "name": "Testraum", "solltemperatur": 21.0,
                                            "is_temporary_mode": value, "perm_solltemperatur": 21.0})
        assert reset_call(entity) is None
        assert SESSION.posts == [] and ha_stubs.CALL_LATER == []
        assert any("nothing to reset" in message for message in LOGS.messages)


def test_reset_with_perm_sends_exactly_one_soll():
    for extra, expected in (({"perm_solltemperatur": 21.0}, "21.0"),
                            ({"perm_solltemperatur": "20.5", "is_temporary_mode": True}, "20.5"),
                            ({"perm_solltemperatur": 19, "is_temporary_mode": "true"}, "19.0")):
        reset()
        ha_stubs.CALL_LATER.clear()
        entity, coordinator = make_climate({"id": 13, "name": "Testraum", "solltemperatur": 23.0, **extra})
        reset_call(entity)
        assert len(SESSION.posts) == 1
        assert SESSION.posts[0]["url"] == "http://controme.local/set/json/v1/1/soll/13/"
        assert SESSION.posts[0]["data"] == {"soll": expected, "user": USER, "password": PASSWORD}
        assert entity._attr_native_target_temperature == float(expected)
        # Delayed refresh like after a temporary temperature
        assert [call["delay"] for call in ha_stubs.CALL_LATER] == [climate.DELAYED_REFRESH_SECONDS]
        assert coordinator.refreshes == 0


def test_reset_uses_current_coordinator_data():
    reset()
    entity, coordinator = make_climate({"id": 13, "name": "Testraum", "solltemperatur": 23.0})
    coordinator.data[0]["raeume"][0]["perm_solltemperatur"] = 21.5
    reset_call(entity)
    assert [p["data"]["soll"] for p in SESSION.posts] == ["21.5"]
    # Room gone from the data: no perm, nothing sent
    reset()
    coordinator.data = [{"id": 5, "raeume": []}]
    raises(ha_stubs.ServiceValidationError, reset_call, entity)
    assert SESSION.posts == []


def test_reset_synthetic_room_and_unloaded_entry():
    reset()
    entity, _ = make_climate({"name": "Floor", "temperatur": 20.0, "perm_solltemperatur": 21.0})
    err = raises(ha_stubs.ServiceValidationError, reset_call, entity)
    assert err.translation_key == "not_a_room"
    ha_stubs.UNLOADED_ENTRIES.add("entry1")
    try:
        entity, _ = make_climate({"id": 13, "name": "R", "perm_solltemperatur": 21.0})
        err = raises(ha_stubs.ServiceValidationError, reset_call, entity)
        assert err.translation_key == "service_config_entry_not_loaded"
    finally:
        ha_stubs.UNLOADED_ENTRIES.clear()
    assert SESSION.posts == [] and SESSION.gets == []


def test_reset_errors_from_write_are_passed_on():
    reset()
    SESSION.post_responses.append(FakeResponse(403, "Forbidden"))
    entity, _ = make_climate({"id": 13, "name": "R", "perm_solltemperatur": 21.0})
    err = raises(ha_stubs.HomeAssistantError, reset_call, entity)
    assert err.translation_key == "auth_failed"
    assert len(SESSION.posts) == 1
    # Refused credentials ask the user for new ones
    assert entity.hass.reauth_entry.reauth_started == 1


def test_reset_registered():
    registry = sys.modules["homeassistant.helpers.service"].registered
    registry.clear()
    asyncio.run(integration.async_setup(None, {}))
    registered = {name: kwargs for _domain, name, kwargs in registry}
    assert registered["reset_temporary_temperature"]["entity_domain"] == "climate"
    assert registered["reset_temporary_temperature"]["func"] == "async_reset_temporary_temperature"
    assert registered["reset_temporary_temperature"]["schema"] == {}


# S7-03: allowlist and write command of the panel
LOADED = sys.modules["homeassistant.config_entries"].ConfigEntryState.LOADED
SET_COMMAND = "controme/panel/set_temporary_temperature"
RESET_COMMAND = "controme/panel/reset_temporary_temperature"
KEEP_COMMAND = "controme/panel/keep_temporary_temperature"
SCHEDULES_COMMAND = "controme/panel/schedules"
SAVE_SCHEDULE_COMMAND = "controme/panel/save_schedule"
ROOM = "climate.controme_testraum"
OTHER_ROOM = "climate.controme_wohnbereich"
FOREIGN = "climate.other_integration"
ALIEN_SENSOR = "sensor.controme_testraum_target"


class PanelConnection:
    def __init__(self):
        self.results = []

    def context(self, msg):
        return {"context_of": msg["id"]}

    def send_result(self, msg_id, result=None):
        self.results.append((msg_id, result))


class RegistryEntry:
    def __init__(self, entity_id, platform, domain, config_entry_id, disabled_by=None):
        self.entity_id, self.platform, self.domain = entity_id, platform, domain
        self.config_entry_id, self.disabled_by = config_entry_id, disabled_by
        self.id = f"uuid-{entity_id}"


class PanelHass:
    """The registry, config entries and a mock of hass.services counting the calls."""

    def __init__(self, write_entities=(), state=LOADED, room_state="heat", attributes=None):
        self.calls = []
        states = {} if room_state is None else {
            ROOM: type("State", (), {"state": room_state, "attributes": attributes or {}})()}
        self.states = type("States", (), {"get": lambda _self, entity_id: states.get(entity_id)})()
        self.entry = type("Entry", (), {
            "entry_id": "entry1", "state": state,
            "data": {"api_url": BASE, "user": USER, "password": PASSWORD, "haus_id": "1"},
            # None: the option was never saved
            "options": {"stale_threshold": 15} if write_entities is None else {
                "stale_threshold": 15, "panel_write_entities": list(write_entities)},
        })()
        self.entities = {
            ROOM: RegistryEntry(ROOM, "controme", "climate", "entry1"),
            OTHER_ROOM: RegistryEntry(OTHER_ROOM, "controme", "climate", "entry1"),
            FOREIGN: RegistryEntry(FOREIGN, "other", "climate", "entry2"),
            ALIEN_SENSOR: RegistryEntry(ALIEN_SENSOR, "controme", "sensor", "entry1"),
        }
        outer = self

        class Services:
            async def async_call(self, domain, service, data, blocking=False, context=None):
                outer.calls.append((domain, service, data, blocking, context))

        class Entries:
            def async_entries(self, domain):
                return [outer.entry]

            def async_get_entry(self, entry_id):
                return outer.entry if entry_id == "entry1" else None

        self.services = Services()
        self.config_entries = Entries()


def install_registry(hass):
    def lookup(_self, entity_id_or_uuid):
        """Like EntityRegistry.async_get: an entity ID or a registry ID."""
        for entry in hass.entities.values():
            if entity_id_or_uuid in (entry.entity_id, entry.id):
                return entry
        return None

    registry = type("Registry", (), {"async_get": lookup})()
    module = sys.modules["homeassistant.helpers.entity_registry"]
    module.async_get = lambda _hass: registry
    module.async_entries_for_config_entry = lambda _registry, entry_id: [
        entry for entry in hass.entities.values() if entry.config_entry_id == entry_id]


def panel_write(hass, **fields):
    """Validate the message with the command schema and run the handler like HA does."""
    install_registry(hass)
    handler = websocket.websocket_panel_set_temporary_temperature
    msg = ha_stubs.validate_schema(handler.ws_schema, {"type": SET_COMMAND, **fields})
    msg["id"] = 7
    connection = PanelConnection()
    asyncio.run(handler(hass, connection, msg))
    return connection


def test_panel_write_allowed_room_exactly_one_call():
    hass = PanelHass([ROOM])
    connection = panel_write(hass, entity_id=ROOM, temperature=21.5, duration=30)
    assert hass.calls == [("controme", "set_temporary_temperature",
                           {"entity_id": ROOM, "temperature": 21.5, "duration": 30},
                           True, {"context_of": 7})]
    assert connection.results == [(7, None)]


def test_panel_write_refused_without_a_call():
    cases = [
        ([], ROOM, "panel_write_not_allowed"),               # empty allowlist
        ([OTHER_ROOM], ROOM, "panel_write_not_allowed"),     # other room
        ([FOREIGN], FOREIGN, "panel_not_a_room"),            # other platform
        ([ALIEN_SENSOR], ALIEN_SENSOR, "panel_not_a_room"),  # not a climate entity
        ([ROOM], "climate.gone", "panel_not_a_room"),        # unknown or renamed entity
    ]
    for allowlist, entity_id, key in cases:
        hass = PanelHass(allowlist)
        err = raises(ha_stubs.ServiceValidationError, panel_write, hass,
                     entity_id=entity_id, temperature=21.5, duration=30)
        assert (err.translation_domain, err.translation_key) == ("controme", key), entity_id
        assert hass.calls == [], entity_id


def test_panel_without_the_option_every_room_of_the_entry_is_allowed():
    hass = PanelHass(None)
    install_registry(hass)
    connection = PanelConnection()
    websocket.websocket_panel_config(hass, connection, {"id": 3, "type": "controme/panel/config"})
    # Not the room of another integration and not a sensor
    assert connection.results == [(3, {"write_entities": sorted([ROOM, OTHER_ROOM]), "hidden_entities": []})]
    panel_write(hass, entity_id=ROOM, temperature=21.5, duration=30)
    assert [call[1] for call in hass.calls] == ["set_temporary_temperature"]
    for entity_id in (FOREIGN, ALIEN_SENSOR):
        err = raises(ha_stubs.ServiceValidationError, panel_write, hass,
                     entity_id=entity_id, temperature=21.5, duration=30)
        assert err.translation_key == "panel_not_a_room"
    assert len(hass.calls) == 1
    # An empty list still locks every room
    locked = PanelHass([])
    install_registry(locked)
    connection = PanelConnection()
    websocket.websocket_panel_config(locked, connection, {"id": 4, "type": "controme/panel/config"})
    assert connection.results == [(4, {"write_entities": [], "hidden_entities": []})]


def test_panel_write_entry_not_loaded():
    hass = PanelHass([ROOM], state="NOT_LOADED")
    err = raises(ha_stubs.ServiceValidationError, panel_write, hass,
                 entity_id=ROOM, temperature=21.5, duration=30)
    assert err.translation_key == "panel_entry_not_loaded"
    assert hass.calls == []


def test_panel_write_schema_refusals():
    for fields in (
        {"entity_id": ROOM, "temperature": 21.5},                        # no duration
        {"entity_id": ROOM, "temperature": 21.5, "duration": "default"},
        {"entity_id": ROOM, "temperature": 21.5, "duration": 0},
        {"entity_id": ROOM, "temperature": 35, "duration": 30},
        {"entity_id": ROOM, "temperature": 21.3, "duration": 30},
        {"entity_id": ROOM, "duration": 30},
        {"entity_id": [ROOM], "temperature": 21.5, "duration": 30},      # list instead of one
        {"entity_id": f"{ROOM},{OTHER_ROOM}", "temperature": 21.5, "duration": 30},
        {"temperature": 21.5, "duration": 30},
        {"entity_id": ROOM, "temperature": 21.5, "duration": 30, "extra": 1},
    ):
        hass = PanelHass([ROOM])
        raises(ha_stubs.Invalid, panel_write, hass, **fields)
        assert hass.calls == [], fields


def test_panel_config_only_write_entities():
    hass = PanelHass([ROOM, FOREIGN, "climate.gone"])
    install_registry(hass)
    connection = PanelConnection()
    websocket.websocket_panel_config(hass, connection, {"id": 3, "type": "controme/panel/config"})
    assert connection.results == [(3, {"write_entities": [ROOM], "hidden_entities": []})]
    text = json.dumps(connection.results)
    assert PASSWORD not in text and USER not in text and BASE not in text
    # Empty by default, nothing from an entry that is not loaded
    for hass in (PanelHass(), PanelHass([ROOM], state="NOT_LOADED")):
        install_registry(hass)
        connection = PanelConnection()
        websocket.websocket_panel_config(hass, connection, {"id": 4, "type": "controme/panel/config"})
        assert connection.results == [(4, {"write_entities": [], "hidden_entities": []})]


def test_panel_commands_registered_in_async_setup():
    module = sys.modules["homeassistant.components.websocket_api"]
    module.registered.clear()
    asyncio.run(integration.async_setup(None, {}))
    assert [func.ws_schema["type"] for func in module.registered] == [
        "controme/panel/config", SET_COMMAND, RESET_COMMAND, KEEP_COMMAND,
        SCHEDULES_COMMAND, SAVE_SCHEDULE_COMMAND]


def test_panel_write_registry_id_and_legacy_entity_id():
    # Stored registry ID, and an entity ID stored by an earlier version
    for stored in (f"uuid-{ROOM}", ROOM):
        hass = PanelHass([stored])
        panel_write(hass, entity_id=ROOM, temperature=21.5, duration=30)
        assert [call[2]["entity_id"] for call in hass.calls] == [ROOM], stored
    # A rename keeps the registry ID on the list and writes to the new entity ID
    hass = PanelHass([f"uuid-{ROOM}"])
    renamed = "climate.controme_renamed"
    hass.entities[ROOM].entity_id = renamed
    hass.states = type("States", (), {"get": lambda _self, entity_id: object.__new__(
        type("State", (), {"state": "heat"}))})()
    panel_write(hass, entity_id=renamed, temperature=21.5, duration=30)
    assert [call[2]["entity_id"] for call in hass.calls] == [renamed]


def test_panel_write_reused_entity_id_not_allowed():
    # The released room was removed, a new entity has its entity ID: other registry ID
    hass = PanelHass([f"uuid-{ROOM}"])
    hass.entities[ROOM].id = "uuid-new-entity"
    err = raises(ha_stubs.ServiceValidationError, panel_write, hass,
                 entity_id=ROOM, temperature=21.5, duration=30)
    assert err.translation_key == "panel_write_not_allowed"
    assert hass.calls == []


def test_panel_write_room_unavailable_never_reports_success():
    for room_state in ("unavailable", None):
        hass = PanelHass([ROOM], room_state=room_state)
        install_registry(hass)
        handler = websocket.websocket_panel_set_temporary_temperature
        connection = PanelConnection()
        err = raises(ha_stubs.ServiceValidationError, asyncio.run, handler(
            hass, connection, {"id": 7, "entity_id": ROOM, "temperature": 21.5, "duration": 30}))
        assert err.translation_key == "panel_room_unavailable"
        assert hass.calls == [] and connection.results == []


def test_panel_config_returns_current_entity_ids_for_registry_ids():
    hass = PanelHass([f"uuid-{ROOM}", f"uuid-{FOREIGN}", "uuid-gone"])
    install_registry(hass)
    connection = PanelConnection()
    websocket.websocket_panel_config(hass, connection, {"id": 3, "type": "controme/panel/config"})
    assert connection.results == [(3, {"write_entities": [ROOM], "hidden_entities": []})]


def options_flow(options, user_input, disabled_room=True, rooms=True):
    flow = config_flow.ContromeOptionsFlow()
    hass = PanelHass()
    install_registry(hass)
    if not rooms:
        del hass.entities[ROOM], hass.entities[OTHER_ROOM]
    if disabled_room:
        hass.entities["climate.disabled"] = RegistryEntry("climate.disabled", "controme", "climate", "entry1", "user")
    flow.hass = hass
    flow.config_entry = type("Entry", (), {"options": options, "entry_id": "entry1"})()
    flow.async_create_entry = lambda data: data
    flow.async_show_form = lambda **kwargs: kwargs
    return asyncio.run(flow.async_step_init(user_input))


def test_options_flow_allowlist():
    # Nothing chosen locks every room, the threshold stays an integer
    assert options_flow({}, {"stale_threshold": 20.0}) == {
        "stale_threshold": 20, "panel_write_entities": []}
    # All rooms chosen: the option stays out, so later rooms are allowed too
    everything = {"stale_threshold": 20, "panel_write_entities": [ROOM, OTHER_ROOM, FOREIGN]}
    assert options_flow({"panel_write_entities": []}, everything, disabled_room=False) == {"stale_threshold": 20}
    # A disabled room cannot be chosen: the list is stored, so it is not released unseen later
    assert options_flow({}, everything) == {
        "stale_threshold": 20, "panel_write_entities": [f"uuid-{ROOM}", f"uuid-{OTHER_ROOM}"]}
    # Without any room the stored choice stays: locked stays locked, never chosen stays never chosen
    assert options_flow({"panel_write_entities": []}, {"stale_threshold": 20},
                        disabled_room=False, rooms=False) == {"stale_threshold": 20, "panel_write_entities": []}
    assert options_flow({}, {"stale_threshold": 20}, disabled_room=False, rooms=False) == {"stale_threshold": 20}
    # Saved as registry IDs, only rooms of this entry
    assert options_flow({}, {"stale_threshold": 20, "panel_write_entities": [ROOM, FOREIGN, "climate.gone"]}) == {
        "stale_threshold": 20, "panel_write_entities": [f"uuid-{ROOM}"]}


def test_options_flow_form_offers_only_this_entry_and_filters_default():
    selectors = sys.modules["homeassistant.helpers.selector"]
    captured = {}
    original = selectors.EntitySelectorConfig
    config_flow.EntitySelectorConfig = lambda **kwargs: captured.update(kwargs) or kwargs
    try:
        # Stale and foreign values are dropped; registry and legacy entity IDs are both honored
        form = options_flow(
            {"panel_write_entities": [f"uuid-{ROOM}", OTHER_ROOM, FOREIGN, "climate.gone", "uuid-gone"]}, None)
    finally:
        config_flow.EntitySelectorConfig = original
    assert captured["include_entities"] == [ROOM, OTHER_ROOM]
    assert captured["domain"] == "climate" and captured["multiple"] is True
    key = next(key for key in form["data_schema"] if key == "panel_write_entities")
    assert key.default == [ROOM, OTHER_ROOM]
    # Never saved: all rooms are preselected; an empty list stays empty
    for options, expected in (({}, [ROOM, OTHER_ROOM]), ({"panel_write_entities": []}, []),
                              ({"panel_write_entities": [f"uuid-{ROOM}"]}, [ROOM])):
        form = options_flow(options, None)
        key = next(key for key in form["data_schema"] if key == "panel_write_entities")
        assert key.default == expected, options


def panel_action(hass, handler, command, temperature=21.5):
    """Run a reset or keep command like HA does."""
    install_registry(hass)
    msg = ha_stubs.validate_schema(handler.ws_schema, {"type": command, "entity_id": ROOM, "temperature": temperature})
    msg["id"] = 8
    connection = PanelConnection()
    asyncio.run(handler(hass, connection, msg))
    return connection


def test_panel_reset_allowed_room_one_call():
    hass = PanelHass([ROOM], attributes={"temperature": 21.5, "raise_previous_target": 21.0})
    connection = panel_action(hass, websocket.websocket_panel_reset_temporary_temperature, RESET_COMMAND, 21.0)
    assert hass.calls == [("controme", "reset_temporary_temperature", {"entity_id": ROOM}, True, {"context_of": 8})]
    assert connection.results == [(8, None)]


def test_panel_keep_sends_the_running_value():
    hass = PanelHass([ROOM], attributes={"temperature": 21.5, "raise_until": "2026-11-04T12:00:00+00:00"})
    connection = panel_action(hass, websocket.websocket_panel_keep_temporary_temperature, KEEP_COMMAND)
    assert hass.calls == [("controme", "set_permanent_temperature", {"entity_id": ROOM, "temperature": 21.5}, True, {"context_of": 8})]
    assert connection.results == [(8, None)]


def test_panel_keep_and_reset_refused_without_a_call():
    handlers = [(websocket.websocket_panel_reset_temporary_temperature, RESET_COMMAND),
                (websocket.websocket_panel_keep_temporary_temperature, KEEP_COMMAND)]
    for handler, command in handlers:
        for hass in (PanelHass([]), PanelHass([ROOM], room_state="unavailable"), PanelHass([ROOM], state="NOT_LOADED")):
            try:
                panel_action(hass, handler, command)
                raise AssertionError("no refusal")
            except ha_stubs.ServiceValidationError:
                pass
            assert hass.calls == []
    # Keeping needs a running temporary value
    hass = PanelHass([ROOM], attributes={"temperature": 21.0})
    try:
        panel_action(hass, websocket.websocket_panel_keep_temporary_temperature, KEEP_COMMAND)
        raise AssertionError("no refusal")
    except ha_stubs.ServiceValidationError as err:
        assert err.translation_key == "panel_no_temporary"
    assert hass.calls == []


def test_panel_reset_of_a_value_off_the_grid():
    hass = PanelHass([ROOM], attributes={"temperature": 22.0, "raise_previous_target": 21.3})
    panel_action(hass, websocket.websocket_panel_reset_temporary_temperature, RESET_COMMAND, 21.3)
    assert hass.calls[0][:3] == ("controme", "reset_temporary_temperature", {"entity_id": ROOM})
    entity, _coordinator = make_climate({"id": 13, "name": "Testraum", "temperatur": 21.7, "solltemperatur": 21.3})
    asyncio.run(entity.async_set_temporary_temperature(22.0, 30))
    SESSION.posts.clear()
    asyncio.run(entity.async_reset_temporary_temperature())
    assert SESSION.posts[0]["data"]["soll"] == "21.3"


def test_panel_keep_and_reset_refused_if_the_confirmed_value_changed():
    attributes = {"temperature": 22.0, "raise_until": "2026-11-04T12:00:00+00:00", "raise_previous_target": 21.0}
    for handler, command, confirmed in (
        (websocket.websocket_panel_keep_temporary_temperature, KEEP_COMMAND, 21.5),
        (websocket.websocket_panel_reset_temporary_temperature, RESET_COMMAND, 20.5),
    ):
        hass = PanelHass([ROOM], attributes=attributes)
        try:
            panel_action(hass, handler, command, confirmed)
            raise AssertionError("no refusal")
        except ha_stubs.ServiceValidationError as err:
            assert err.translation_key == "panel_value_changed"
        assert hass.calls == []


def raised_climate(minutes=30, target=21.5):
    """Return a climate entity with a raise from 21.0 to the given value."""
    entity, coordinator = make_climate()
    reset()
    asyncio.run(entity.async_set_temporary_temperature(target, minutes))
    return entity, coordinator


def test_raise_remembered_with_end_and_previous_value():
    entity, _coordinator = raised_climate()
    attributes = entity.extra_state_attributes
    until = datetime.fromisoformat(attributes["raise_until"])
    assert attributes["raise_previous_target"] == 21.0
    assert timedelta(minutes=29) < until - datetime.now(timezone.utc) <= timedelta(minutes=30)
    # Unrecorded like the other attributes for the panel
    assert {"raise_until", "raise_previous_target"} <= climate.ContromeClimate._unrecorded_attributes


def test_raise_during_a_raise_keeps_the_first_previous_value():
    entity, _coordinator = raised_climate()
    asyncio.run(entity.async_set_temporary_temperature(22.5, 60))
    assert entity.extra_state_attributes["raise_previous_target"] == 21.0


def test_raise_without_duration_is_not_remembered():
    entity, _coordinator = make_climate()
    asyncio.run(entity.async_set_temporary_temperature(22.0))
    assert "raise_until" not in entity.extra_state_attributes


def test_raise_without_duration_during_a_raise_keeps_the_previous_value():
    entity, _coordinator = raised_climate()
    asyncio.run(entity.async_set_temporary_temperature(22.0))
    assert entity.extra_state_attributes["raise_previous_target"] == 21.0
    assert entity._attr_native_target_temperature == 22.0


def test_raise_value_stays_until_controme_had_time_to_report_it():
    entity, _coordinator = raised_climate()
    entity._update_from_data({"temperatur": 21.7, "solltemperatur": 21.0, "betriebsart": "Heating"})
    assert entity._attr_native_target_temperature == 21.5


def test_raise_forgotten_when_controme_reports_another_value():
    entity, _coordinator = raised_climate()
    room = {"temperatur": 21.7, "solltemperatur": 21.0, "betriebsart": "Heating"}
    # Controme may still report the old value right after the write
    entity._update_from_data(room)
    assert "raise_until" in entity.extra_state_attributes
    entity._raise["since"] -= timedelta(seconds=climate.RAISE_REPORT_SECONDS)
    entity._update_from_data({**room, "solltemperatur": 21.5})
    assert "raise_until" in entity.extra_state_attributes
    entity._update_from_data(room)
    assert "raise_until" not in entity.extra_state_attributes


def test_raise_stays_after_its_end_while_controme_reports_the_value():
    entity, _coordinator = raised_climate()
    entity._raise["since"] -= timedelta(hours=1)
    entity._raise["until"] -= timedelta(hours=1)
    entity._update_from_data({"temperatur": 21.7, "solltemperatur": 21.5, "betriebsart": "Heating"})
    assert "raise_until" in entity.extra_state_attributes


def test_set_temperature_ends_a_remembered_raise():
    entity, _coordinator = raised_climate()
    asyncio.run(entity.async_set_temperature(temperature=21.5))
    assert "raise_until" not in entity.extra_state_attributes


def test_reset_sends_the_previous_value_of_a_raise():
    entity, _coordinator = raised_climate()
    SESSION.posts.clear()
    asyncio.run(entity.async_reset_temporary_temperature())
    assert len(SESSION.posts) == 1
    assert SESSION.posts[0]["data"] == {"soll": "21.0", "user": USER, "password": PASSWORD}
    assert "/soll/13/" in SESSION.posts[0]["url"]
    assert entity._attr_native_target_temperature == 21.0
    assert "raise_until" not in entity.extra_state_attributes


def restored_climate(attributes, target=21.5):
    entity, _coordinator = make_climate({"id": 13, "name": "Testraum", "temperatur": 21.7, "solltemperatur": target})
    entity.last_extra_data = None if attributes is None else ha_stubs.RestoredExtraData(attributes)
    asyncio.run(entity._async_restore_raise())
    return entity


def test_raise_restored_after_a_restart_only_while_reported():
    saved = {"temperature": 21.5, "previous": 21.0, "until": "2026-11-04T12:00:00+00:00"}
    assert restored_climate(saved).extra_state_attributes["raise_previous_target"] == 21.0
    assert "raise_until" not in restored_climate(saved, target=21.0).extra_state_attributes
    assert "raise_until" not in restored_climate(None).extra_state_attributes
    assert "raise_until" not in restored_climate({"temperature": 21.5}).extra_state_attributes
    assert "raise_until" not in restored_climate({**saved, "until": "nonsense"}).extra_state_attributes


def test_restored_raise_with_a_future_end_is_forgotten_when_another_value_is_reported():
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    entity = restored_climate({"temperature": 21.5, "previous": 21.0, "until": future})
    entity._raise["since"] -= timedelta(seconds=climate.RAISE_REPORT_SECONDS)
    entity._update_from_data({"temperatur": 21.7, "solltemperatur": 21.0, "betriebsart": "Heating"})
    assert "raise_until" not in entity.extra_state_attributes


def test_restore_data_of_a_running_raise():
    entity, _coordinator = raised_climate()
    stored = entity.extra_restore_state_data.as_dict()
    assert stored["temperature"] == 21.5 and stored["previous"] == 21.0
    assert datetime.fromisoformat(stored["until"]) == entity._raise["until"]
    asyncio.run(entity.async_set_temperature(temperature=21.0))
    assert entity.extra_restore_state_data is None


# S9: weekly schedules
from custom_components.controme import schedule  # noqa: E402

TZ = timezone(timedelta(hours=1))
WORKDAY = [{"time": "06:00", "temperature": 21.0}, {"time": "22:00", "temperature": 18.0}]
WEEK = [list(WORKDAY) for _ in range(5)] + [[], [{"time": "08:00", "temperature": 20.5}]]


class TaskHass:
    """hass with async_create_task: the coroutines are collected and run by the test."""

    def __init__(self):
        self.tasks = []

    def async_create_task(self, coroutine):
        self.tasks.append(coroutine)

    def run_tasks(self):
        while self.tasks:
            asyncio.run(self.tasks.pop(0))


def scheduled_climate(room=None):
    entity, coordinator = make_climate(room)
    entity.hass = TaskHass()
    manager = schedule.ScheduleManager(entity.hass, "entry1", lambda entity_id: True)
    coordinator.schedule_manager = manager
    asyncio.run(entity.async_added_to_hass())
    return entity, coordinator, manager


def test_schedule_validation():
    days = schedule.validate_days([[{"time": "22:00", "temperature": "18"}, {"time": "06:00", "temperature": 21}]]
                                  + [[] for _ in range(6)])
    assert days[0] == [{"time": "06:00", "temperature": 21.0}, {"time": "22:00", "temperature": 18.0}]
    point = {"time": "06:00", "temperature": 21.0}
    for bad in (
        [], [[]] * 6, [[]] * 8, "x", [None] + [[]] * 6,
        [[point, dict(point)]] + [[]] * 6,                                  # same time twice
        [[{"time": "6:00", "temperature": 21.0}]] + [[]] * 6,
        [[{"time": "24:00", "temperature": 21.0}]] + [[]] * 6,
        [[{"time": "06:00", "temperature": 21.3}]] + [[]] * 6,
        [[{"time": "06:00", "temperature": 31}]] + [[]] * 6,
        [[{"time": "06:00", "temperature": True}]] + [[]] * 6,
        [[{"time": "06:00"}]] + [[]] * 6,
        [[{**point, "extra": 1}]] + [[]] * 6,
        [[{"time": f"{h:02d}:00", "temperature": 20.0} for h in range(13)]] + [[]] * 6,
    ):
        raises(ha_stubs.Invalid, schedule.validate_days, bad)


def test_schedule_due_and_next_switch():
    plan = {"enabled": True, "days": schedule.validate_days(WEEK)}
    monday = datetime(2026, 12, 7, 6, 0, tzinfo=TZ)
    assert monday.weekday() == 0
    assert schedule.due_temperature(plan, monday) == 21.0
    assert schedule.due_temperature(plan, monday + timedelta(minutes=1)) is None
    assert schedule.next_switch(plan, monday) == (monday.replace(hour=22), 18.0)
    friday_night = datetime(2026, 12, 11, 23, 0, tzinfo=TZ)
    # Saturday is empty, the next point is Sunday 08:00
    assert schedule.next_switch(plan, friday_night) == (datetime(2026, 12, 13, 8, 0, tzinfo=TZ), 20.5)
    # One point a week is found again a week later
    single = {"enabled": True, "days": [[{"time": "06:00", "temperature": 21.0}]] + [[]] * 6}
    assert schedule.next_switch(single, monday) == (monday + timedelta(days=7), 21.0)
    off = {**plan, "enabled": False}
    assert schedule.due_temperature(off, monday) is None and schedule.next_switch(off, monday) is None
    assert schedule.due_temperature(None, monday) is None


def test_schedule_switch_sets_the_permanent_target():
    reset()
    entity, coordinator, manager = scheduled_climate()
    entity._attr_native_target_temperature = 19.0
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    asyncio.run(manager._async_tick(datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)))  # 06:00 local
    assert SESSION.posts[0]["url"] == "http://controme.local/set/json/v1/1/soll/13/"
    assert SESSION.posts[0]["data"]["soll"] == "21.0"
    assert len(SESSION.posts) == 1
    # Not due: nothing; the same value again: nothing
    reset()
    asyncio.run(manager._async_tick(datetime(2026, 12, 7, 5, 1, tzinfo=timezone.utc)))
    entity._attr_native_target_temperature = 21.0
    asyncio.run(manager._async_tick(datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)))
    assert SESSION.posts == []


def test_schedule_skips_rooms_the_panel_may_not_change():
    reset()
    entity, coordinator, manager = scheduled_climate()
    manager._is_allowed = lambda entity_id: False
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    asyncio.run(manager._async_tick(datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)))
    assert SESSION.posts == []
    # Unavailable room or disabled schedule: nothing either
    manager._is_allowed = lambda entity_id: True
    coordinator.last_update_success = False
    asyncio.run(manager._async_tick(datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)))
    coordinator.last_update_success = True
    manager.schedules[entity._attr_unique_id]["enabled"] = False
    asyncio.run(manager._async_tick(datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)))
    assert SESSION.posts == []


def test_schedule_write_error_is_logged_not_raised():
    reset()
    entity, coordinator, manager = scheduled_climate()
    entity._attr_native_target_temperature = 19.0
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    SESSION.post_responses.append(FakeResponse(status=500, text="error"))
    asyncio.run(manager._async_tick(datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)))
    assert any("could not set" in message for message in LOGS.messages)


def test_schedule_during_a_raise_becomes_the_return_value():
    reset()
    entity, coordinator, manager = scheduled_climate()
    asyncio.run(entity.async_set_temporary_temperature(22.5, 60))
    SESSION.posts.clear()
    asyncio.run(entity.async_apply_schedule(18.0))
    assert SESSION.posts == []
    attributes = entity.extra_state_attributes
    assert attributes["schedule_return_target"] == 18.0 and "raise_until" in attributes
    # The reset sends the switching point, not the value before the raise
    asyncio.run(entity.async_reset_temporary_temperature())
    assert SESSION.posts[0]["data"]["soll"] == "18.0"
    assert "schedule_return_target" not in entity.extra_state_attributes


def test_schedule_return_set_when_the_raise_ends_by_itself():
    reset()
    entity, coordinator, manager = scheduled_climate()
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    asyncio.run(entity.async_set_temporary_temperature(22.5, 60))
    asyncio.run(entity.async_apply_schedule(18.0))
    SESSION.posts.clear()
    # Controme returns to its own permanent value after the raise
    entity._raise["since"] -= timedelta(seconds=climate.RAISE_REPORT_SECONDS)
    coordinator.data[0]["raeume"][0]["solltemperatur"] = 21.0
    entity._handle_coordinator_update()
    entity.hass.run_tasks()
    assert [post["data"]["soll"] for post in SESSION.posts] == ["18.0"]
    assert "schedule_return_target" not in entity.extra_state_attributes
    # A second update does not send it again
    entity._handle_coordinator_update()
    entity.hass.run_tasks()
    assert len(SESSION.posts) == 1


def test_schedule_waits_for_a_temporary_value_reported_by_controme():
    reset()
    room = {"id": 13, "name": "Testraum", "temperatur": 21.7, "solltemperatur": 23.0,
            "betriebsart": "Heating", "is_temporary_mode": True, "perm_solltemperatur": 21.0}
    entity, coordinator, manager = scheduled_climate(room)
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    asyncio.run(entity.async_apply_schedule(18.0))
    assert SESSION.posts == []
    room.update({"is_temporary_mode": False, "solltemperatur": 21.0})
    entity._handle_coordinator_update()
    entity.hass.run_tasks()
    assert [post["data"]["soll"] for post in SESSION.posts] == ["18.0"]


def test_keeping_the_raise_drops_the_return_value():
    reset()
    entity, coordinator, manager = scheduled_climate()
    asyncio.run(entity.async_set_temporary_temperature(22.5, 60))
    asyncio.run(entity.async_apply_schedule(18.0))
    asyncio.run(entity.async_set_temperature(temperature=22.5))
    assert "schedule_return_target" not in entity.extra_state_attributes
    entity._handle_coordinator_update()
    entity.hass.run_tasks()
    assert [post["data"].get("soll") for post in SESSION.posts if "soll" in post["data"]] == ["22.5"]


def test_schedule_return_restored_also_without_its_raise():
    entity, coordinator, manager = scheduled_climate()
    asyncio.run(entity.async_set_temporary_temperature(21.5, 60))
    asyncio.run(entity.async_apply_schedule(18.0))
    stored = entity.extra_restore_state_data.as_dict()
    assert stored["schedule_return"] == 18.0
    assert restored_climate(stored).extra_state_attributes["schedule_return_target"] == 18.0
    # The raise ended while Home Assistant was down: the value stays and is set with the next update
    assert restored_climate(stored, target=21.0).extra_state_attributes["schedule_return_target"] == 18.0
    # A temporary value of the firmware has no raise, the value is stored on its own
    room = {"id": 13, "name": "Testraum", "temperatur": 21.7, "solltemperatur": 23.0,
            "betriebsart": "Heating", "is_temporary_mode": True}
    entity, coordinator, manager = scheduled_climate(room)
    asyncio.run(entity.async_apply_schedule(18.0))
    assert entity.extra_restore_state_data.as_dict() == {"schedule_return": 18.0}


def test_restored_schedule_return_is_set_after_the_restart():
    reset()
    entity, coordinator, manager = scheduled_climate()
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    entity.last_extra_data = ha_stubs.RestoredExtraData({"schedule_return": 18.0})
    asyncio.run(entity._async_restore_raise())
    entity._handle_coordinator_update()
    entity.hass.run_tasks()
    assert [post["data"]["soll"] for post in SESSION.posts] == ["18.0"]


def test_schedule_return_dropped_when_the_schedule_may_not_switch():
    for change in ("disabled", "removed", "not_allowed"):
        reset()
        entity, coordinator, manager = scheduled_climate()
        unique_id = entity._attr_unique_id
        manager.schedules[unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
        asyncio.run(entity.async_set_temporary_temperature(22.5, 60))
        asyncio.run(entity.async_apply_schedule(18.0))
        if change == "disabled":
            asyncio.run(manager.async_save_room(unique_id, False, schedule.validate_days(WEEK)))
            assert "schedule_return_target" not in entity.extra_state_attributes, change
        elif change == "removed":
            asyncio.run(manager.async_save_room(unique_id, True, [[] for _ in range(7)]))
            assert "schedule_return_target" not in entity.extra_state_attributes, change
        else:
            manager._is_allowed = lambda entity_id: False
        SESSION.posts.clear()
        entity._raise["since"] -= timedelta(seconds=climate.RAISE_REPORT_SECONDS)
        coordinator.data[0]["raeume"][0]["solltemperatur"] = 21.0
        entity._handle_coordinator_update()
        entity.hass.run_tasks()
        assert SESSION.posts == [], change
        assert "schedule_return_target" not in entity.extra_state_attributes, change


def test_failed_schedule_return_write_is_tried_again():
    reset()
    entity, coordinator, manager = scheduled_climate()
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    entity._schedule_return = 18.0
    SESSION.post_responses.append(FakeResponse(status=500, text="error"))
    entity._handle_coordinator_update()
    entity.hass.run_tasks()
    assert entity._schedule_return == 18.0
    entity._handle_coordinator_update()
    entity.hass.run_tasks()
    assert [post["data"]["soll"] for post in SESSION.posts] == ["18.0", "18.0"]
    assert entity._schedule_return is None


def test_failed_schedule_write_not_retried_after_another_target():
    entity, coordinator, manager = scheduled_climate()
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}

    async def failing_write_while_user_sets_a_target(temperature):
        entity._target_writes += 1  # the user's successful write lands in the meantime
        raise ha_stubs.HomeAssistantError("timeout")

    entity.async_set_permanent_temperature = failing_write_while_user_sets_a_target
    asyncio.run(entity._async_set_schedule_value(18.0))
    assert entity._schedule_return is None
    # Without another write in between the value is kept for the retry
    async def failing_write(temperature):
        raise ha_stubs.HomeAssistantError("timeout")

    entity.async_set_permanent_temperature = failing_write
    asyncio.run(entity._async_set_schedule_value(18.0))
    assert entity._schedule_return == 18.0


def test_restored_schedule_return_equal_to_the_target_is_not_sent():
    reset()
    entity, coordinator, manager = scheduled_climate()
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    entity._schedule_return = 21.0
    entity._handle_coordinator_update()
    entity.hass.run_tasks()
    assert SESSION.posts == [] and entity._schedule_return is None


def test_schedule_tick_continues_after_an_unexpected_error():
    calls = []

    class Broken:
        entity_id = "climate.broken"

        async def async_apply_schedule(self, temperature):
            raise RuntimeError("boom")

    class Working:
        entity_id = "climate.working"

        async def async_apply_schedule(self, temperature):
            calls.append(temperature)

    manager = schedule.ScheduleManager(None, "entry1", lambda entity_id: True)
    days = schedule.validate_days(WEEK)
    for unique_id, room in (("a", Broken()), ("b", Working())):
        manager.schedules[unique_id] = {"enabled": True, "days": days}
        manager.async_register_room(unique_id, room)
    asyncio.run(manager._async_tick(datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc)))
    assert calls == [21.0]


def test_schedule_attributes_and_unrecorded():
    entity, coordinator, manager = scheduled_climate()
    assert not any(key.startswith("schedule_") for key in entity.extra_state_attributes)
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    attributes = entity.extra_state_attributes
    assert attributes["schedule_enabled"] is True
    assert attributes["schedule_next_temperature"] in (21.0, 18.0, 20.5)
    assert datetime.fromisoformat(attributes["schedule_next"]) > datetime.now(timezone.utc)
    manager.schedules[entity._attr_unique_id]["enabled"] = False
    attributes = entity.extra_state_attributes
    assert attributes["schedule_enabled"] is False and "schedule_next" not in attributes
    assert {"schedule_enabled", "schedule_next", "schedule_next_temperature",
            "schedule_return_target"} <= climate.ContromeClimate._unrecorded_attributes


def test_schedule_store_load_save_and_remove():
    ha_stubs.STORES.clear()
    entity, coordinator, manager = scheduled_climate()
    days = schedule.validate_days(WEEK)
    asyncio.run(manager.async_save_room(entity._attr_unique_id, True, days))
    assert ha_stubs.STORES["controme.schedules.entry1"] == {"rooms": {entity._attr_unique_id: {"enabled": True, "days": days}}}
    assert manager.entity_schedules() == {entity.entity_id: {"enabled": True, "days": days}}
    # Loaded again by a new manager; an unreadable room is dropped
    ha_stubs.STORES["controme.schedules.entry1"]["rooms"]["broken"] = {"enabled": True, "days": "x"}
    other = schedule.ScheduleManager(None, "entry1", lambda entity_id: True)
    asyncio.run(other.async_load())
    assert other.schedules == {entity._attr_unique_id: {"enabled": True, "days": days}}
    # Without switching points the room schedule is removed
    asyncio.run(manager.async_save_room(entity._attr_unique_id, True, [[] for _ in range(7)]))
    assert ha_stubs.STORES["controme.schedules.entry1"] == {"rooms": {}}
    # Unregistered on removal
    entity.simulate_remove()
    assert manager.entity_schedules() == {}


def test_schedule_tick_start_and_stop():
    ha_stubs.TIME_CHANGE.clear()
    manager = schedule.ScheduleManager(None, "entry1", lambda entity_id: True)
    manager.async_start()
    manager.async_start()
    assert len(ha_stubs.TIME_CHANGE) == 1 and ha_stubs.TIME_CHANGE[0]["kwargs"] == {"second": 0}
    manager.async_stop()
    assert ha_stubs.TIME_CHANGE[0]["cancelled"]


def schedule_hass(write_entities, manager):
    hass = PanelHass(write_entities)
    hass.entry.runtime_data = type("Runtime", (), {"schedule_manager": manager})()
    for registered in hass.entities.values():
        registered.unique_id = f"unique-{registered.entity_id}"
    install_registry(hass)
    return hass


def save_schedule(hass, **fields):
    handler = websocket.websocket_panel_save_schedule
    msg = ha_stubs.validate_schema(handler.ws_schema, {"type": SAVE_SCHEDULE_COMMAND, **fields})
    msg["id"] = 9
    connection = PanelConnection()
    asyncio.run(handler(hass, connection, msg))
    return connection


def test_panel_save_schedule_allowed_room_only():
    reset()
    ha_stubs.STORES.clear()
    manager = schedule.ScheduleManager(None, "entry1", lambda entity_id: True)
    hass = schedule_hass([ROOM], manager)
    connection = save_schedule(hass, entity_id=ROOM, enabled=True, days=WEEK)
    assert connection.results == [(9, None)]
    assert manager.schedules == {f"unique-{ROOM}": {"enabled": True, "days": schedule.validate_days(WEEK)}}
    # Not on the allowlist: refused, nothing stored, nothing sent
    manager = schedule.ScheduleManager(None, "entry1", lambda entity_id: True)
    hass = schedule_hass([OTHER_ROOM], manager)
    err = raises(ha_stubs.ServiceValidationError, save_schedule, hass, entity_id=ROOM, enabled=True, days=WEEK)
    assert err.translation_key == "panel_write_not_allowed"
    assert manager.schedules == {} and hass.calls == [] and SESSION.posts == []
    for fields in ({"entity_id": ROOM, "enabled": "yes", "days": WEEK},
                   {"entity_id": ROOM, "enabled": 1, "days": WEEK},
                   {"entity_id": ROOM, "enabled": True, "days": WEEK[:6]},
                   {"entity_id": ROOM, "enabled": True},
                   {"entity_id": ROOM, "enabled": True, "days": WEEK, "extra": 1}):
        raises(ha_stubs.Invalid, save_schedule, schedule_hass([ROOM], manager), **fields)
    assert manager.schedules == {}


def test_panel_schedules_by_entity_id():
    entity, coordinator, manager = scheduled_climate()
    manager.schedules[entity._attr_unique_id] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    manager.schedules["not-loaded"] = {"enabled": True, "days": schedule.validate_days(WEEK)}
    for state, expected in ((LOADED, {entity.entity_id: manager.schedules[entity._attr_unique_id]}),
                            ("NOT_LOADED", {})):
        hass = PanelHass([ROOM], state=state)
        hass.entry.runtime_data = coordinator
        connection = PanelConnection()
        websocket.websocket_panel_schedules(hass, connection, {"id": 5, "type": SCHEDULES_COMMAND})
        assert connection.results == [(5, {"schedules": expected})]
        assert PASSWORD not in json.dumps(connection.results)


def test_panel_reset_expects_the_schedule_return_value():
    hass = PanelHass([ROOM], attributes={"temperature": 22.5, "raise_previous_target": 21.0,
                                         "permanent_target_temperature": 21.0, "schedule_return_target": 18.0})
    err = raises(ha_stubs.ServiceValidationError, panel_action, hass,
                 websocket.websocket_panel_reset_temporary_temperature, RESET_COMMAND, 21.0)
    assert err.translation_key == "panel_value_changed" and hass.calls == []
    panel_action(hass, websocket.websocket_panel_reset_temporary_temperature, RESET_COMMAND, 18.0)
    assert hass.calls[0][1] == "reset_temporary_temperature"


def run(namespace):
    failures = 0
    skipped = 0
    tests = [(name, func) for name, func in sorted(namespace.items()) if name.startswith("test_")]
    for name, func in tests:
        try:
            func()
            print(f"OK   {name}")
        except unittest.SkipTest as err:
            skipped += 1
            print(f"SKIP {name}: {err}")
        except Exception as err:  # noqa: BLE001
            failures += 1
            print(f"FAIL {name}: {type(err).__name__}: {err}")
    # No credentials in any log line of the whole run
    leaked = [message for message in LOGS.messages if PASSWORD in message or USER in message]
    if leaked:
        failures += 1
        print(f"FAIL credentials in logs: {leaked}")
    print(f"{len(tests) - failures - skipped}/{len(tests)} tests passed, {skipped} skipped")
    return failures


if __name__ == "__main__":
    sys.exit(1 if run(dict(globals())) else 0)
