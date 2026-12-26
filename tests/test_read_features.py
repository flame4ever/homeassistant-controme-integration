"""Offline tests for the read features of 2.4.0 and the entity ID snapshot (no Home Assistant).

Run with: python tests/test_read_features.py
"""
import asyncio
import copy
import hashlib
import json
import logging
from datetime import timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ha_stubs  # noqa: E402

ha_stubs.install(timezone(timedelta(hours=1)))

import custom_components.controme as integration  # noqa: E402
from custom_components.controme import binary_sensor, climate, helpers, panel, sensor  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FIXTURE_DATA = json.loads((FIXTURES / "temps.json").read_text(encoding="utf-8"))
# unique_id -> entity_id of all entities 2.3.0 created from snapshot_data()
SNAPSHOT_230 = json.loads((FIXTURES / "entity_ids_2.3.0.json").read_text(encoding="utf-8"))
BASE = "http://controme.local"


class FakeCoordinator:
    def __init__(self, data):
        self.data = data
        self.hass = object()
        self.last_update_success = True
        self.hub_device_id = "hub"
        self.refreshes = 0
        self.scenes = None
        self.room_icons = {}
        self.listeners = []

    def async_add_scene_listener(self, listener):
        return lambda: None

    async def async_request_refresh(self):
        self.refreshes += 1

    def invalidate_scenes(self):
        pass

    def async_add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def push(self, data):
        """New data from Controme, like a coordinator update."""
        self.data = data
        for listener in list(self.listeners):
            listener()


class FakeEntityRegistry:
    """The entity registry as far as the sensor setup uses it."""

    def __init__(self, entries=()):
        self.entries = list(entries)
        self.updates = []

    def async_update_entity(self, entity_id, **changes):
        self.updates.append((entity_id, changes))
        for registered in self.entries:
            if registered.entity_id == entity_id:
                registered.__dict__.update(changes)


def registered(entity_id, disabled_by=None, entry_id="entry1", unique_id=None):
    item = type("Registered", (), {})()
    item.unique_id = unique_id or entity_id
    item.entity_id, item.domain = entity_id, entity_id.split(".")[0]
    item.disabled_by, item.config_entry_id = disabled_by, entry_id
    return item


def install_entity_registry(entries=()):
    """Make the stubbed registry module return a fake with these entries."""
    registry = FakeEntityRegistry(entries)
    module = sys.modules["homeassistant.helpers.entity_registry"]
    module.async_get = lambda _hass: registry
    module.async_entries_for_config_entry = lambda _registry, entry_id: [
        item for item in registry.entries if item.config_entry_id == entry_id]
    return registry


install_entity_registry()


def make_entry():
    return type("Entry", (), {"data": {"api_url": BASE, "haus_id": "1", "user": "u",
                                       "password": "p"}, "options": {},
                              "entry_id": "entry1",
                              "async_on_unload": lambda self, unsubscribe: None})()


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


def snapshot_data():
    """The fixture plus return sensors, a non-room sensor, umlauts, outputs and a room-less floor."""
    data = copy.deepcopy(FIXTURE_DATA)
    room10 = data[0]["raeume"][0]
    room10["sensoren"][1]["beschreibung"] = "Rücklauf Room 10"
    room10["sensoren"][2]["beschreibung"] = "LuftFeuchte Room 10"
    room10["ausgang"] = {"12": 99}
    room6 = data[1]["raeume"][0]
    room6["name"] = "Küche & Flur"
    room6["sensoren"][1]["beschreibung"] = "Room 6 RL"
    data.append({"id": 9, "etagenname": "Dach", "temperatur": 20.0, "solltemperatur": 19.0,
                 "raeume": []})
    return data


def collect_entities(data, coordinator=None):
    """Run the setup of all entity platforms and return the created entities."""
    coordinator = coordinator or FakeCoordinator(data)
    entry = make_entry()
    entry.runtime_data = coordinator
    entities = []
    for platform in (sensor, climate, binary_sensor):
        asyncio.run(platform.async_setup_entry(None, entry, entities.extend))
    return entities


def entity_ids(entities):
    """Return {unique_id: entity_id}; duplicate unique IDs fail."""
    ids = {}
    for entity in entities:
        assert entity._attr_unique_id not in ids, f"duplicate unique_id {entity._attr_unique_id}"
        ids[entity._attr_unique_id] = entity.entity_id
    return ids


# Snapshot: every unique_id and entity_id of 2.3.0 is unchanged, new IDs do not collide
def test_snapshot_existing_ids_unchanged():
    ids = entity_ids(collect_entities(snapshot_data()))
    missing = {uid: eid for uid, eid in SNAPSHOT_230.items() if ids.get(uid) != eid}
    assert not missing, missing
    new_entity_ids = [eid for uid, eid in ids.items() if uid not in SNAPSHOT_230]
    assert not set(new_entity_ids) & set(SNAPSHOT_230.values()), new_entity_ids
    assert len(set(ids.values())) == len(ids), "duplicate entity_id"


def by_unique_id(entities):
    return {entity._attr_unique_id: entity for entity in entities}


def room_sensor_entity(room, sensor_type, floor_id=5):
    """Return a ContromeSensor of the given type for room (dict with id) on floor_id."""
    room["floor_id"], room["room_id"] = floor_id, room.get("id")
    coordinator = FakeCoordinator([{"id": floor_id, "raeume": [room]}])
    return sensor.ContromeSensor(coordinator, make_entry(), room, sensor_type, {}), coordinator


# General: translations are valid JSON, en and de have the same keys, no control characters
def _keys(value, prefix=""):
    if isinstance(value, dict):
        keys = set()
        for key, child in value.items():
            keys.add(f"{prefix}{key}")
            keys |= _keys(child, f"{prefix}{key}.")
        return keys
    return set()


def _strings(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from _strings(child)
    elif isinstance(value, str):
        yield value


def test_translations_same_keys_and_clean():
    folder = ha_stubs.ROOT / "custom_components" / "controme" / "translations"
    en = json.loads((folder / "en.json").read_text(encoding="utf-8"))
    de = json.loads((folder / "de.json").read_text(encoding="utf-8"))
    assert _keys(en) == _keys(de), _keys(en) ^ _keys(de)
    for text in list(_strings(en)) + list(_strings(de)):
        assert not any(ord(char) < 32 for char in text), repr(text)
    # Placeholders are the same in both languages
    import re
    for key in _keys(en):
        node_en, node_de = en, de
        for part in key.split("."):
            node_en, node_de = node_en[part], node_de[part]
        if isinstance(node_en, str):
            assert set(re.findall(r"{(\w+)}", node_en)) == set(re.findall(r"{(\w+)}", node_de)), key


def test_source_files_without_control_characters():
    package = ha_stubs.ROOT / "custom_components" / "controme"
    for path in list(package.glob("*.py")) + list(package.glob("*.yaml")) + list(package.glob("*.json")):
        text = path.read_text(encoding="utf-8")
        bad = [char for char in text if ord(char) < 32 and char not in "\n\r\t"]
        assert not bad, f"{path.name}: {bad!r}"
    json.loads((package / "manifest.json").read_text(encoding="utf-8"))


def test_new_sensor_types_translated():
    en = json.loads((ha_stubs.ROOT / "custom_components" / "controme" / "translations" / "en.json")
                    .read_text(encoding="utf-8"))
    for description in sensor.SENSOR_TYPES:
        assert description.translation_key in en["entity"]["sensor"], description.translation_key


# S6-01: control deviation
def test_control_deviation_live_examples():
    # Sportzimmer, Badezimmer and Eingang of the live system
    assert helpers.control_deviation({"temperatur": 21.44, "solltemperatur": 22.0, "total_offset": 0.1641}) == -0.40
    assert helpers.control_deviation({"temperatur": 23.0, "solltemperatur": 23.5, "total_offset": 0.1538}) == -0.35
    assert helpers.control_deviation({"temperatur": 21.94, "solltemperatur": 22.0, "total_offset": 0.143}) == 0.08


def test_control_deviation_offset_missing_or_invalid():
    assert helpers.control_deviation({"temperatur": 21.5, "solltemperatur": 22.0}) == -0.5
    assert helpers.control_deviation({"temperatur": "21.5", "solltemperatur": "22", "total_offset": "0.25"}) == -0.25
    for offset in (None, "abc", True, [], "nan"):
        assert helpers.control_deviation(
            {"temperatur": 21.5, "solltemperatur": 22.0, "total_offset": offset}) is None, offset


def test_control_deviation_current_or_target_missing():
    for room in ({"solltemperatur": 22.0}, {"temperatur": 21.0},
                 {"temperatur": None, "solltemperatur": 22.0},
                 {"temperatur": "kein Sensor vorhanden", "solltemperatur": 22.0},
                 {"temperatur": 21.0, "solltemperatur": False}, {}):
        assert helpers.control_deviation(room) is None, room


def test_control_deviation_entity():
    entity, coordinator = room_sensor_entity(
        {"id": 13, "name": "Testraum", "temperatur": 21.44, "solltemperatur": 22.0,
         "total_offset": 0.1641}, "control_deviation")
    assert entity._attr_unique_id == "1_5_13_control_deviation"
    assert entity.entity_id == "sensor.controme_testraum_control_deviation"
    assert entity._attr_native_value == -0.40 and entity.available
    description = entity.entity_description
    # Stub constants return their attribute names: UnitOfTemperature.KELVIN ("K" in HA)
    assert description.native_unit_of_measurement == "KELVIN"
    assert description.device_class == "TEMPERATURE_DELTA"
    assert description.state_class == "MEASUREMENT"
    assert description.suggested_display_precision == 2
    assert description.entity_registry_enabled_default is True
    # A non-numeric value makes the sensor unavailable
    coordinator.data[0]["raeume"][0]["temperatur"] = "kein Sensor vorhanden"
    entity._handle_coordinator_update()
    assert entity._attr_native_value is None and not entity.available


def test_control_deviation_only_with_current_and_target():
    data = [{"id": 1, "raeume": [
        {"id": 1, "name": "A", "temperatur": 21.0, "solltemperatur": 21.0},
        {"id": 2, "name": "B", "temperatur": 21.0},
        {"id": 3, "name": "C", "solltemperatur": 21.0, "total_offset": 0.5},
    ]}]
    ids = entity_ids(collect_entities(data))
    assert [uid for uid in ids if uid.endswith("_control_deviation")] == ["1_1_1_control_deviation"]


# S6-02: valve position
def test_outputs_keys_stripped_and_duplicates():
    assert helpers.normalize_outputs({"8": 0, " 6": 0, " 7": 0}) == {"8": 0, "6": 0, "7": 0}
    for value in ({}, None, [], "x", 5):
        assert helpers.normalize_outputs(value) == {}
    LOGS.messages.clear()
    assert helpers.normalize_outputs({" 6": 0, "6 ": 99, "7": 25}) == {"6": 99, "7": 25}
    assert any("reported twice" in message for message in LOGS.messages)


def test_valve_position_values():
    assert helpers.valve_position({}) is None
    assert helpers.valve_position({"1": 0, "2": 1}) == 0.5          # relay 0/1
    assert helpers.valve_position({"1": 1}) == 1.0
    assert helpers.valve_position({"1": 0, "2": 25, "3": 99}) == 41.33
    assert helpers.valve_position({"12": 99}) == 99.0
    # bool and non-numeric strings are ignored, numeric strings count
    assert helpers.valve_position({"1": True, "2": False, "3": 50}) == 50.0
    assert helpers.valve_position({"1": "an", "2": None, "3": "25"}) == 25.0
    assert helpers.valve_position({"1": True, "2": "aus", "3": "nan"}) is None


def test_valve_entity():
    room = {"id": 3, "name": "Badezimmer", "temperatur": 23.0, "ausgang": {" 3": 25, "4": 75}}
    entity, coordinator = room_sensor_entity(room, "valve")
    assert entity._attr_unique_id == "1_5_3_valve"
    assert entity.entity_id == "sensor.controme_badezimmer_valve"
    assert entity._attr_native_value == 50.0 and entity.available
    assert entity.extra_state_attributes["outputs"] == {"3": 25, "4": 75}
    description = entity.entity_description
    assert description.native_unit_of_measurement == "%"
    assert description.state_class == "MEASUREMENT"
    # The icon comes from icons.json
    icons = json.loads((ha_stubs.ROOT / "custom_components" / "controme" / "icons.json").read_text(encoding="utf-8"))
    assert description.icon is None and icons["entity"]["sensor"]["valve"]["default"] == "mdi:valve"
    assert icons["entity"]["sensor"]["output"]["default"] == "mdi:valve"
    assert description.entity_registry_enabled_default is True
    assert sensor.ContromeSensor._unrecorded_attributes == frozenset({"outputs", "last_transmission"})
    # /outs/ failed: no "ausgang" in the new data, so the sensor is unavailable
    coordinator.data = [{"id": 5, "raeume": [{"id": 3, "name": "Badezimmer"}]}]
    entity._handle_coordinator_update()
    assert not entity.available and entity.extra_state_attributes["outputs"] == {}


def test_valve_only_for_rooms_with_outputs():
    data = [{"id": 1, "raeume": [
        {"id": 1, "name": "A", "ausgang": {"9": 0}},
        {"id": 2, "name": "Flur OG", "ausgang": {}},
        {"id": 3, "name": "Testraum"},
        {"id": 4, "name": "D", "ausgang": [0]},
    ]}]
    ids = entity_ids(collect_entities(data))
    assert [uid for uid in ids if uid.endswith("_valve")] == ["1_1_1_valve"]


def test_hvac_action_unchanged_by_valve():
    # _hvac_action_from_outputs still uses the raw outputs (any value > 0 heats)
    room = {"id": 13, "name": "R", "betriebsart": "Heating", "ausgang": {" 6": 0, "7": 25}}
    room["floor_id"], room["room_id"] = 5, 13
    entity = climate.ContromeClimate(FakeCoordinator([{"id": 5, "raeume": [room]}]), make_entry(), room, {})
    assert entity._attr_hvac_action == ha_stubs.HVACAction.HEATING


# S6-03: further room sensors
def _sensor(description, name="26_8c_51_33_02_00_00_21", room_sensor=False, **extra):
    return {"raumtemperatursensor": room_sensor, "name": name, "wert": 55.2,
            "beschreibung": description, "letzte_uebertragung": "30.10.2026 15:10", **extra}


def test_room_sensor_classification():
    classify = helpers.classify_room_sensor
    assert classify(_sensor("LuftFeuchte Sportzimmer")) == "humidity"
    assert classify(_sensor("Humidity kitchen")) == "humidity"
    assert classify(_sensor("Luftfeuchte Küche (ÄÖÜß)")) == "humidity"
    assert classify(_sensor("Temperatur Wintergarten")) == "temperature"
    assert classify(_sensor("Funk-Temp Büro")) == "temperature"
    assert classify(_sensor("outdoor temperature")) == "temperature"
    # Unknown or ambiguous descriptions are skipped, nothing is guessed
    for description in ("Sensor 2 Room 10", "CO2 Bad", "", None, 5, "Temp/Feuchte Kombi"):
        assert classify(_sensor(description)) is None, description


def test_room_sensor_room_temperature_and_return_excluded():
    classify = helpers.classify_room_sensor
    assert classify(_sensor("RaumTemp Bad", room_sensor=True)) is None
    assert classify(_sensor("RaumTemp Bad", room_sensor="true")) is None
    for description in ("Rücklauf Bad", "Galerie RL", "Return temperature kitchen", "RL Feuchte"):
        assert classify(_sensor(description)) is None, description
    for name in (None, "", "  ", 7):
        assert classify(_sensor("LuftFeuchte Bad", name=name)) is None, name
    assert classify("not a sensor") is None


def test_room_sensor_entities():
    room = {"id": 4, "name": "Küche", "temperatur": 21.0, "sensoren": [
        _sensor("RaumTemp Küche", name="28_01", room_sensor=True),
        _sensor("Rücklauf Küche", name="28_02"),
        _sensor("LuftFeuchte Küche", name="26_8c_51_33_02_00_00_21"),
        _sensor("Funkthermometer Temp", name="VSensor*2", wert="19.5"),
        _sensor("Sensor 9", name="28_09"),
        _sensor("LuftFeuchte doppelt", name="26_8c_51_33_02_00_00_21"),
    ]}
    LOGS.messages.clear()
    entities = by_unique_id(collect_entities([{"id": 2, "raeume": [room]}]))
    room_sensors = {uid: entity for uid, entity in entities.items() if "_sensor_" in uid}
    assert set(room_sensors) == {"1_2_4_sensor_26_8c_51_33_02_00_00_21", "1_2_4_sensor_VSensor*2"}
    # Return sensor and room temperature keep their own entities
    assert "1_2_4_return_28_02" in entities and "1_2_4_current" in entities
    humidity = room_sensors["1_2_4_sensor_26_8c_51_33_02_00_00_21"]
    assert humidity.entity_id == "sensor.controme_kuche_sensor_26_8c_51_33_02_00_00_21"
    assert humidity.entity_description.translation_key == "room_sensor"
    assert humidity.entity_description.device_class == "HUMIDITY"
    assert humidity.entity_description.native_unit_of_measurement == "%"
    assert humidity.entity_description.entity_registry_enabled_default is True
    assert humidity._attr_translation_placeholders == {"sensor": "LuftFeuchte Küche"}
    assert humidity._attr_native_value == 55.2
    assert humidity.extra_state_attributes["sensor_id"] == "26_8c_51_33_02_00_00_21"
    assert humidity.extra_state_attributes["last_transmission"] == "2026-10-30T15:10:00+01:00"
    temperature = room_sensors["1_2_4_sensor_VSensor*2"]
    assert temperature.entity_id == "sensor.controme_kuche_sensor_vsensor_2"
    assert temperature.entity_description.device_class == "TEMPERATURE"
    assert temperature.entity_description.native_unit_of_measurement == "CELSIUS"
    assert temperature.entity_description.entity_registry_enabled_default is True
    assert temperature._attr_native_value == 19.5
    assert any("Sensor 9" in message for message in LOGS.messages)
    assert any("LuftFeuchte doppelt" in message for message in LOGS.messages)


def test_room_sensor_update_and_removal():
    room = {"id": 4, "name": "Bad", "sensoren": [_sensor("LuftFeuchte Bad", name="26_01")]}
    entity, coordinator = room_sensor_entity(room, "sensor_26_01")
    assert entity.available and entity._attr_native_value == 55.2
    new_room = {"id": 4, "name": "Bad", "sensoren": [
        _sensor("LuftFeuchte Bad", name="26_01", wert="kein Sensor vorhanden",
                letzte_uebertragung="31.10.2026 08:00")]}
    coordinator.data = [{"id": 5, "raeume": [new_room]}]
    entity._handle_coordinator_update()
    assert not entity.available
    assert entity.extra_state_attributes["last_transmission"] == "2026-10-31T08:00:00+01:00"
    coordinator.data = [{"id": 5, "raeume": [{"id": 4, "name": "Bad", "sensoren": []}]}]
    entity._handle_coordinator_update()
    assert not entity.available


def test_room_sensor_prefix_never_collides_with_return():
    # The same Controme name as return and as further sensor gives different IDs
    room = {"id": 4, "name": "Bad", "sensoren": [
        _sensor("Rücklauf Bad", name="28_01"), _sensor("LuftFeuchte Bad", name="return_28_01"),
        _sensor("Temperatur Bad", name="28_01x")]}
    ids = entity_ids(collect_entities([{"id": 2, "raeume": [room]}]))
    assert "1_2_4_return_28_01" in ids
    assert "1_2_4_sensor_return_28_01" in ids
    assert all(uid.startswith("1_2_4_") for uid in ids if "_sensor_" in uid)
    # The snapshot keeps all 2.3.0 IDs; its only new room sensor is the humidity one
    new = set(entity_ids(collect_entities(snapshot_data()))) - set(SNAPSHOT_230)
    assert "1_1_10_sensor_28_00_00_00_00_00_00_03" in new
    assert not any(uid.startswith("1_1_10_sensor_28_00_00_00_00_00_00_02") for uid in new)


def test_chosen_return_sensors_keep_all_other_ids():
    data = snapshot_data()
    before = entity_ids(collect_entities(data))
    entry = make_entry()
    entry.options = {"return_sensors": ["28_00_00_00_00_00_00_05"]}
    chosen = {item._attr_unique_id: item.entity_id
              for item in sensor._build_room_sensors(FakeCoordinator(data), entry)}
    new = {uid: eid for uid, eid in chosen.items() if uid not in before}
    assert new == {"1_1_11_return_28_00_00_00_00_00_00_05": "sensor.controme_room_11_return"}
    assert all(before[uid] == eid for uid, eid in chosen.items() if uid not in new)


# S6-05: hub sw_version/hw_version from /info/
SESSION = ha_stubs.SESSION
FakeResponse = ha_stubs.FakeResponse


def reset_session():
    SESSION.posts.clear()
    SESSION.gets.clear()
    SESSION.get_timeouts.clear()
    SESSION.post_responses.clear()
    SESSION.get_responses.clear()


def test_hub_versions_parsing():
    assert helpers.hub_versions({}) == {}
    for info in (None, [], "x", {"sw-date": "", "hw": "  "}, {"sw-date": True, "hw": None},
                 {"branch": "stable"}):
        assert helpers.hub_versions(info) == {}, info
    assert helpers.hub_versions({"hw": "pi4", "sw-date": "2026-02-25", "branch": "stable_v2",
                                 "os": "x", "fbi": 1}) == {
        "sw_version": "2026-02-25 (stable_v2)", "hw_version": "pi4"}
    assert helpers.hub_versions({"sw-date": "2026-02-25"}) == {"sw_version": "2026-02-25"}
    assert helpers.hub_versions({"sw-date": 20260225, "branch": ""}) == {"sw_version": "20260225"}
    assert helpers.hub_versions({"hw": "pi3"}) == {"hw_version": "pi3"}


def test_hub_versions_request_never_fails():
    cases = [
        (FakeResponse(payload={}), {}),
        (FakeResponse(payload={"hw": "pi4", "sw-date": "2026-02-25", "branch": "stable"}),
         {"sw_version": "2026-02-25 (stable)", "hw_version": "pi4"}),
        (TimeoutError(), {}),
        (ha_stubs.ClientError("boom"), {}),
        (FakeResponse(payload=ValueError("no JSON")), {}),
        (FakeResponse(500), {}),
        (FakeResponse(payload=["x"]), {}),
    ]
    for response, expected in cases:
        reset_session()
        SESSION.get_responses.append(response)
        assert asyncio.run(integration.async_get_hub_versions(None, BASE + "/", "1")) == expected
        assert SESSION.gets == ["http://controme.local/get/json/v1/1/info/"]
        assert SESSION.get_timeouts[0].total == 5
        assert SESSION.posts == []


class FakeDeviceRegistry:
    def __init__(self):
        self.calls = []

    def async_get_or_create(self, **kwargs):
        self.calls.append(kwargs)
        return type("Device", (), {"id": "hub-device"})()


class FakeHttp:
    def __init__(self):
        self.registered = []

    async def async_register_static_paths(self, configs):
        self.registered.extend(configs)


class PanelHass:
    """What the panel registration needs from hass; entries are set by the test."""

    def __init__(self, entries=()):
        self.data = {}
        self.http = FakeHttp()
        self.jobs = []
        outer = self

        class ConfigEntries:
            def async_entries(self, domain):
                return list(entries)

            async def async_unload_platforms(self, entry, platforms):
                return outer.unload_result

        self.unload_result = True
        self.config_entries = ConfigEntries()

    async def async_add_executor_job(self, func, *args):
        self.jobs.append(func)
        return func(*args)


def run_setup_entry(info_response):
    """Run async_setup_entry with a fake coordinator and device registry; return the registry."""
    registry = FakeDeviceRegistry()
    device_registry_module = sys.modules["homeassistant.helpers.device_registry"]

    class SetupCoordinator(FakeCoordinator):
        def __init__(self, hass, entry, base_url, house_id):
            super().__init__(FIXTURE_DATA)

        async def async_config_entry_first_refresh(self):
            pass

    class ConfigEntries:
        async def async_forward_entry_setups(self, entry, platforms):
            self.forwarded = platforms

        def async_entries(self, domain):
            return []

    entry = make_entry()
    entry.add_update_listener = lambda listener: None
    entry.async_on_unload = lambda func: None
    hass = PanelHass()
    hass.config_entries = ConfigEntries()
    original = integration.ContromeDataUpdateCoordinator, getattr(device_registry_module, "async_get")
    integration.ContromeDataUpdateCoordinator = SetupCoordinator
    device_registry_module.async_get = lambda hass: registry
    reset_session()
    SESSION.get_responses.append(info_response)
    try:
        assert asyncio.run(integration.async_setup_entry(hass, entry)) is True
    finally:
        integration.ContromeDataUpdateCoordinator, device_registry_module.async_get = original
    assert entry.runtime_data.hub_device_id == "hub-device"
    return registry


def test_setup_entry_with_and_without_info():
    base = {"config_entry_id": "entry1", "identifiers": {("controme", "1")}, "manufacturer": "Controme",
            "name": "Controme Home 1", "model": "Thermostat API"}
    # {} (live), errors and broken JSON: the hub device is created exactly as in 2.3.0
    for response in (FakeResponse(payload={}), TimeoutError(), FakeResponse(payload=ValueError("x")),
                     ha_stubs.ClientError("x")):
        registry = run_setup_entry(response)
        assert registry.calls == [base], response
    registry = run_setup_entry(FakeResponse(payload={"hw": "pi4", "sw-date": "2026-02-25"}))
    assert registry.calls == [{**base, "sw_version": "2026-02-25", "hw_version": "pi4"}]


def without_panel(attributes):
    """Return the attributes without the room description for the panel (S7-01)."""
    panel = {"floor_id", "floor_index", "room_id", "floor_name", "room_icon", "outputs"}
    return {key: value for key, value in attributes.items() if key not in panel}


# S6-06: scenes
TEST_LABEL = "Test (ßÜÖÄüöä) / Testraum (ßÜÖÄüöä)"
ALL_LABELS = [f"Etage {n} / Raum {n}" for n in range(1, 11)] + [TEST_LABEL]
STAR_SCENE = {"id": 1, "Name": "*", "raeume": [
    {"active": True, "temperatur": 22.0, "name": label} for label in ALL_LABELS]}
TEST_SCENE = {"id": 2, "Name": "HA-Test", "raeume": [
    {"active": False, "temperatur": 21.5, "name": TEST_LABEL}]}
LIVE_SCENES = [STAR_SCENE, TEST_SCENE]


def scene_house():
    """The 11 rooms of ALL_LABELS (room 13 is the test room)."""
    floors = [{"id": n, "etagenname": f"Etage {n}", "raeume": [
        {"id": n, "name": f"Raum {n}", "temperatur": 21.0, "solltemperatur": 21.0}]} for n in range(1, 11)]
    floors.append({"id": 50, "etagenname": "Test (ßÜÖÄüöä)", "raeume": [
        {"id": 13, "name": "Testraum (ßÜÖÄüöä)", "temperatur": 21.0, "solltemperatur": 21.0}]})
    return floors


def test_scene_summaries():
    summaries = helpers.scene_summaries(LIVE_SCENES)
    assert [(s["id"], s["name"], len(s["rooms"])) for s in summaries] == [(1, "*", 11), (2, "HA-Test", 1)]
    # "active": false does not matter, the listed room belongs to the scene
    assert summaries[1]["rooms"] == [TEST_LABEL]
    assert helpers.scene_summaries(None) == [] and helpers.scene_summaries({}) == []
    assert helpers.scene_summaries([None, {"id": 3, "raeume": "x"}, {"id": 4, "name": "lower",
                                    "raeume": [{"name": 5}, None, {"name": "A / B"}]}]) == [
        {"id": 3, "name": "3", "rooms": []}, {"id": 4, "name": "lower", "rooms": ["A / B"]}]


def test_scenes_for_room_uses_scene_check():
    assert helpers.scenes_for_room(LIVE_SCENES, TEST_LABEL, ALL_LABELS) == [{"id": 2, "name": "HA-Test"}]
    for label in ALL_LABELS[:-1]:
        assert helpers.scenes_for_room(LIVE_SCENES, label, ALL_LABELS) == [], label
    # Not unique room name, duplicate scene IDs or unreadable lists: nothing
    assert helpers.scenes_for_room(LIVE_SCENES, TEST_LABEL, ALL_LABELS + [TEST_LABEL.lower()]) == []
    assert helpers.scenes_for_room([TEST_SCENE, TEST_SCENE], TEST_LABEL, ALL_LABELS) == []
    assert helpers.scenes_for_room(None, TEST_LABEL, ALL_LABELS) == []
    assert helpers.scenes_for_room([{"id": True, "raeume": TEST_SCENE["raeume"]}], TEST_LABEL, ALL_LABELS) == []
    # Same result as check_scene_for_room for every scene
    for scene in LIVE_SCENES:
        allowed = helpers.check_scene_for_room(LIVE_SCENES, scene["id"], TEST_LABEL, ALL_LABELS) is None
        assert allowed == (scene["id"] in [s["id"] for s in
                                           helpers.scenes_for_room(LIVE_SCENES, TEST_LABEL, ALL_LABELS)])


def test_climate_scenes_attribute():
    coordinator = FakeCoordinator(scene_house())
    coordinator.scenes = LIVE_SCENES
    climates = {entity.entity_id: entity for entity in collect_entities(coordinator.data, coordinator)
                if entity.entity_id.startswith("climate.")}
    assert len(climates) == 11
    test_room = climates["climate.controme_testraum_ssuoauoa"]
    assert without_panel(test_room.extra_state_attributes) == {"scenes": [{"id": 2, "name": "HA-Test"}]}
    for entity_id, entity in climates.items():
        if entity is not test_room:
            # Scene "*" (11 rooms) is never part of a room attribute
            assert without_panel(entity.extra_state_attributes) == {"scenes": []}, entity_id
    assert "scenes" in climate.ContromeClimate._unrecorded_attributes
    # Updated with the coordinator; temporary attributes stay as they were
    coordinator.scenes = [STAR_SCENE]
    coordinator.data[-1]["raeume"][0]["is_temporary_mode"] = False
    test_room._handle_coordinator_update()
    assert without_panel(test_room.extra_state_attributes) == {"temporary_mode": False, "scenes": []}


def test_climate_without_scene_list_unchanged():
    coordinator = FakeCoordinator(scene_house())
    entities = collect_entities(coordinator.data, coordinator)
    assert all(without_panel(entity.extra_state_attributes) == {} for entity in entities
               if entity.entity_id.startswith("climate."))


def test_scenes_sensor():
    coordinator = FakeCoordinator(scene_house())
    entities = by_unique_id(collect_entities(coordinator.data, coordinator))
    scenes = entities["1_scenes"]
    assert scenes.entity_id == "sensor.controme_scenes"
    assert scenes._attr_translation_key == "scenes"
    assert scenes._attr_entity_category == "DIAGNOSTIC"
    assert scenes._attr_device_info == {"identifiers": {("controme", "1")}}
    assert scenes._unrecorded_attributes == frozenset({"scenes"})
    assert scenes.native_value is None and scenes.extra_state_attributes == {"scenes": []}
    coordinator.scenes = LIVE_SCENES
    assert scenes.native_value == 2
    attribute = scenes.extra_state_attributes["scenes"]
    assert attribute[1] == {"id": 2, "name": "HA-Test", "rooms": [TEST_LABEL]}
    assert len(attribute[0]["rooms"]) == 11
    coordinator.scenes = []
    assert scenes.native_value == 0


class FakeLoop:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now


class BackgroundEntry:
    """A config entry whose background tasks run at once (the fake session never waits)."""

    def async_create_background_task(self, hass, coroutine, name=None):
        try:
            coroutine.send(None)
        except StopIteration:
            return type("Task", (), {"done": lambda self: True})()
        raise AssertionError("the scene read had to wait")


def make_real_coordinator():
    from custom_components.controme import coordinator as coordinator_module
    real = coordinator_module.ContromeDataUpdateCoordinator(None, make_entry(), BASE, "1")
    real.hass = type("Hass", (), {"loop": FakeLoop()})()
    real.config_entry = BackgroundEntry()
    real.data = None
    return real, coordinator_module


def update(real, scenes_response=None):
    """Run one coordinator update; /temps/ and /outs/ answer, then the scene list if requested."""
    reset_session()
    SESSION.get_responses.extend([FakeResponse(payload=scene_house()), FakeResponse(payload=[])])
    if scenes_response is not None:
        SESSION.get_responses.append(scenes_response)
    data = asyncio.run(real._async_update_data())
    return data, [url for url in SESSION.gets if url.endswith("/temperaturszenen/")]


def test_coordinator_scenes_throttled():
    real, module = make_real_coordinator()
    assert real.scenes is None
    data, reads = update(real, FakeResponse(payload=LIVE_SCENES))
    assert reads == ["http://controme.local/get/json/v1/1/temperaturszenen/"]
    # 30 s for a long scene list, read in the background
    assert SESSION.get_timeouts[SESSION.gets.index(reads[0])].total == 30
    assert real.scenes == LIVE_SCENES and len(data) == 11
    # A second update before 10 minutes does not read the list
    real.hass.loop.now += module.SCENES_REFRESH_SECONDS - 1
    _data, reads = update(real)
    assert reads == [] and real.scenes == LIVE_SCENES
    # After 10 minutes it is read again
    real.hass.loop.now += 1
    _data, reads = update(real, FakeResponse(payload=[TEST_SCENE]))
    assert len(reads) == 1 and real.scenes == [TEST_SCENE]
    # activate_scene invalidates the list, the next update reads it at once
    real.invalidate_scenes()
    _data, reads = update(real, FakeResponse(payload=LIVE_SCENES))
    assert len(reads) == 1 and real.scenes == LIVE_SCENES
    assert SESSION.posts == []


def test_coordinator_scene_errors_keep_list():
    real, module = make_real_coordinator()
    update(real, FakeResponse(payload=LIVE_SCENES))
    for response in (TimeoutError(), ha_stubs.ClientError("x"), FakeResponse(500),
                     FakeResponse(payload=ValueError("no JSON")), FakeResponse(payload={})):
        real.invalidate_scenes()
        data, reads = update(real, response)
        # The main update still returns the data, the last list is kept
        assert len(reads) == 1 and len(data) == 11, response
        assert real.scenes == LIVE_SCENES, response
    # A failed read is not repeated before the interval
    _data, reads = update(real)
    assert reads == []
    # Never read successfully: stays None
    fresh, _module = make_real_coordinator()
    update(fresh, TimeoutError())
    assert fresh.scenes is None


# S7-04: panel registration
def panel_entry(entry_id, state="LOADED"):
    return type("Entry", (), {"entry_id": entry_id, "state": state, "options": {}, "disabled_by": None})()


def test_panel_registration():
    ha_stubs.PANELS.clear()
    hass = PanelHass()
    asyncio.run(panel.async_setup_panel(hass))
    config = ha_stubs.PANELS["controme-dashboard"]
    assert config["webcomponent_name"] == "controme-panel"
    assert config["sidebar_title"] == "Controme"
    assert config["require_admin"] is False
    assert "embed_iframe" not in config
    digest = hashlib.sha256(panel.FRONTEND_FILE.read_bytes()).hexdigest()[:12]
    assert config["module_url"] == f"/controme_static/controme-panel.js?v={digest}"
    # The hash is calculated in the executor, no blocking file access in the event loop
    assert hass.jobs == [panel._frontend_hash]
    [static] = hass.http.registered
    assert static.url_path == "/controme_static" and static.path == str(panel.FRONTEND_DIR)
    assert Path(static.path, "controme-panel.js").is_file()


def test_panel_second_entry_unload_and_reload():
    ha_stubs.PANELS.clear()
    first, second = panel_entry("a"), panel_entry("b")
    hass = PanelHass([first, second])
    # A second entry neither registers the path again nor raises "Overwriting panel"
    asyncio.run(panel.async_setup_panel(hass))
    asyncio.run(panel.async_setup_panel(hass))
    assert len(hass.http.registered) == 1 and "controme-dashboard" in ha_stubs.PANELS
    # Unloading one of two keeps the panel, the last one removes it
    assert asyncio.run(integration.async_unload_entry(hass, first)) is True
    assert "controme-dashboard" in ha_stubs.PANELS
    first.state = "NOT_LOADED"
    assert asyncio.run(integration.async_unload_entry(hass, second)) is True
    assert "controme-dashboard" not in ha_stubs.PANELS
    # A reload (options) creates the panel again without a second static path
    asyncio.run(panel.async_setup_panel(hass))
    assert "controme-dashboard" in ha_stubs.PANELS and len(hass.http.registered) == 1
    # A failed unload keeps the panel
    hass.unload_result = False
    first.state = "NOT_LOADED"
    assert asyncio.run(integration.async_unload_entry(hass, second)) is False
    assert "controme-dashboard" in ha_stubs.PANELS
    # Unloading without a panel does not fail
    hass.unload_result = True
    ha_stubs.PANELS.clear()
    assert asyncio.run(integration.async_unload_entry(hass, second)) is True


def test_panel_missing_file_does_not_fail_setup():
    ha_stubs.PANELS.clear()
    hass = PanelHass()
    original = panel._frontend_hash

    def missing():
        raise OSError("gone")

    panel._frontend_hash = missing
    try:
        asyncio.run(panel.async_setup_panel(hass))
    finally:
        panel._frontend_hash = original
    assert ha_stubs.PANELS == {} and hass.http.registered == []


def test_manifest_dependencies_and_version():
    manifest = json.loads((ha_stubs.ROOT / "custom_components" / "controme" / "manifest.json")
                          .read_text(encoding="utf-8"))
    assert manifest["version"] == "2.9.0"
    # The panel needs all four, so none of them is only an after_dependency
    assert manifest["dependencies"] == ["frontend", "http", "panel_custom", "websocket_api"]
    assert "after_dependencies" not in manifest
    keys = list(manifest)
    assert keys[:2] == ["domain", "name"] and keys[2:] == sorted(keys[2:])


# S7-02: one sensor per output
def test_output_sensors():
    room = {"id": 3, "name": "Bad", "ausgang": {" 6": 0, "7 ": 25, "8": "x"}, "sensoren": [
        _sensor("Rücklauf Bad", name="6"), _sensor("LuftFeuchte Bad", name="7")]}
    entities = by_unique_id(collect_entities([{"id": 2, "raeume": [room]}]))
    outputs = {uid: entity for uid, entity in entities.items() if "_output_" in uid}
    assert set(outputs) == {"1_2_3_output_6", "1_2_3_output_7", "1_2_3_output_8"}
    # No collision with the sensors of the same names, the valve sensor stays
    assert {"1_2_3_valve", "1_2_3_return_6", "1_2_3_sensor_7"} <= set(entities)
    first = outputs["1_2_3_output_7"]
    assert first.entity_id == "sensor.controme_bad_output_7"
    assert first._attr_native_value == 25.0 and first.available
    assert first._attr_translation_placeholders == {"output": "7"}
    description = first.entity_description
    assert description.translation_key == "output"
    assert description.native_unit_of_measurement == "%"
    assert description.state_class == "MEASUREMENT"
    assert description.entity_registry_enabled_default is True
    # 0 is a value, non-numeric values make the sensor unavailable
    assert outputs["1_2_3_output_6"]._attr_native_value == 0.0 and outputs["1_2_3_output_6"].available
    assert not outputs["1_2_3_output_8"].available


def test_output_sensor_update_and_no_outputs():
    room = {"id": 3, "name": "Bad", "ausgang": {" 6": 10}}
    entity, coordinator = room_sensor_entity(room, "output_6")
    assert entity._attr_native_value == 10.0
    coordinator.data[0]["raeume"][0]["ausgang"] = {"6 ": 99}
    entity._handle_coordinator_update()
    assert entity._attr_native_value == 99.0
    # /outs/ failed: no data in the new update
    coordinator.data[0]["raeume"][0].pop("ausgang")
    entity._handle_coordinator_update()
    assert not entity.available
    # Rooms without outputs get no sensor
    data = [{"id": 1, "raeume": [{"id": 1, "name": "A", "ausgang": {}}, {"id": 2, "name": "B"},
                                 {"id": 3, "name": "C", "ausgang": {"  ": 5}}]}]
    assert not [uid for uid in entity_ids(collect_entities(data)) if "_output_" in uid]


# S7-01: room description for the panel on the climate entities
PANEL_ATTRIBUTES = {"floor_id", "floor_index", "room_id", "floor_name", "room_icon", "outputs"}


def panel_climate(rooms_icons=None, ausgang=None):
    room = {"id": 13, "name": "Testraum", "temperatur": 21.0, "solltemperatur": 21.0, "betriebsart": "Heating"}
    if ausgang is not None:
        room["ausgang"] = ausgang
    floors = [{"id": 1, "etagenname": "Keller", "raeume": [{"id": 1, "name": "A"}]},
              {"id": 50, "etagenname": "Test", "raeume": [room]}]
    room["floor_id"], room["room_id"] = 50, 13
    coordinator = FakeCoordinator(floors)
    coordinator.room_icons = rooms_icons or {}
    return climate.ContromeClimate(coordinator, make_entry(), room, {}), coordinator


def test_panel_attributes():
    entity, _ = panel_climate({(50, 13): "sofa", (1, 1): "bett"}, {" 6": 0, "7": 25})
    attributes = entity.extra_state_attributes
    assert attributes["floor_id"] == 50 and attributes["room_id"] == 13
    assert attributes["floor_index"] == 1 and attributes["floor_name"] == "Test"
    assert attributes["room_icon"] == "sofa"
    assert attributes["outputs"] == {"6": 0, "7": 25}


def test_panel_attributes_left_out_when_unknown():
    # No /rooms/ data and no /outs/ data (or an empty result for the room)
    for ausgang in (None, {}):
        entity, _ = panel_climate(None, ausgang)
        attributes = entity.extra_state_attributes
        assert "room_icon" not in attributes and "outputs" not in attributes, ausgang
        assert attributes["floor_name"] == "Test"
    # Floor without a name, floor gone
    entity, coordinator = panel_climate()
    coordinator.data[1].pop("etagenname")
    entity._handle_coordinator_update()
    assert "floor_name" not in entity.extra_state_attributes
    assert entity.extra_state_attributes["floor_index"] == 1
    assert helpers.floor_info(None, 1) == (None, None)
    assert helpers.floor_info([None, {"id": 2, "etagenname": ""}], 2) == (1, None)


def test_panel_attributes_all_unrecorded():
    assert PANEL_ATTRIBUTES <= climate.ContromeClimate._unrecorded_attributes
    assert "scenes" in climate.ContromeClimate._unrecorded_attributes


def rooms_payload():
    return [{"id": 5, "raeume": [{"id": 13, "icon": "sofa"}, {"id": 14, "icon": ""}, {"id": 15}, None]},
            None, {"id": 6, "raeume": "x"}]


def test_coordinator_room_icons_throttled_and_errors():
    real, module = make_real_coordinator()
    assert real.room_icons == {}
    update(real, FakeResponse(payload=LIVE_SCENES))
    # /temps/, /outs/ and the scenes answered, the icon read got no list: nothing known
    assert real.room_icons == {}
    assert any(url.endswith("/rooms/") for url in SESSION.gets)
    assert SESSION.get_timeouts[-1].total == 5
    # Not read again before the interval
    real.hass.loop.now += module.ROOM_ICONS_REFRESH_SECONDS - 1
    update(real, FakeResponse(payload=LIVE_SCENES))
    assert not any(url.endswith("/rooms/") for url in SESSION.gets)
    # The scene read of this run is throttled too, so the next answers belong to /rooms/
    real.hass.loop.now += 1
    real._scenes_read_at = real.hass.loop.now
    data, _reads = update(real, FakeResponse(payload=rooms_payload()))
    assert [url for url in SESSION.gets if url.endswith("/rooms/")] == [
        "http://controme.local/get/json/v1/1/rooms/"]
    assert real.room_icons == {(5, 13): "sofa"}
    assert len(data) == 11
    # Errors keep the last icons and never fail the main update
    for response in (TimeoutError(), ha_stubs.ClientError("x"), FakeResponse(500),
                     FakeResponse(payload=ValueError("no JSON")), FakeResponse(payload={})):
        real.hass.loop.now += module.ROOM_ICONS_REFRESH_SECONDS
        real._scenes_read_at = real.hass.loop.now
        data, _reads = update(real, response)
        assert len(data) == 11 and real.room_icons == {(5, 13): "sofa"}, response
    assert SESSION.posts == []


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
    print(f"{len(tests) - failures - skipped}/{len(tests)} tests passed, {skipped} skipped")
    return failures


def test_all_sensors_enabled_by_default():
    """No sensor type is created disabled any more."""
    assert all(description.entity_registry_enabled_default is True for description in sensor.SENSOR_TYPES)
    assert all(item.entity_description.entity_registry_enabled_default is True
               for item in collect_entities(snapshot_data()) if hasattr(item, "entity_description"))


def test_setup_enables_sensors_the_integration_disabled():
    """Sensors of earlier versions get enabled; what the user or a device switched off stays off."""
    disabler = sys.modules["homeassistant.helpers.entity_registry"].RegistryEntryDisabler
    entries = [
        registered("sensor.controme_bad_valve", disabler.INTEGRATION),
        registered("sensor.controme_bad_output_6", disabler.INTEGRATION),
        registered("sensor.controme_bad_sensor_x", disabler.USER),
        registered("sensor.controme_bad_sensor_y", disabler.DEVICE),
        registered("sensor.controme_bad_temperature"),
        registered("climate.controme_bad", disabler.INTEGRATION),
        registered("sensor.controme_other_valve", disabler.INTEGRATION, entry_id="entry2"),
        # A room that is gone: no sensor of this setup, it stays disabled
        registered("sensor.controme_gone_valve", disabler.INTEGRATION),
    ]
    present = {item.unique_id for item in entries} - {"sensor.controme_gone_valve"}
    registry = install_entity_registry(entries)
    try:
        entry = make_entry()
        assert sensor.enable_default_disabled_sensors(None, entry, present) == [
            "sensor.controme_bad_valve", "sensor.controme_bad_output_6"]
        assert registry.updates == [
            ("sensor.controme_bad_valve", {"disabled_by": None}),
            ("sensor.controme_bad_output_6", {"disabled_by": None}),
        ]
        assert entries[-1].disabled_by is disabler.INTEGRATION
        # A second start finds nothing to do
        assert sensor.enable_default_disabled_sensors(None, entry, present) == []
        assert len(registry.updates) == 2
        # The setup of the platform enables its own sensors, by unique id, before it adds them
        created = [item for item in collect_entities(snapshot_data()) if isinstance(item, sensor.ContromeSensor)]
        valve = next(item for item in created if item._attr_unique_id.endswith("_valve"))
        registry.entries.append(registered(valve.entity_id, disabler.INTEGRATION, unique_id=valve._attr_unique_id))
        order = []
        registry.async_update_entity = lambda entity_id, **changes: order.append(("enable", entity_id))
        entry.runtime_data = FakeCoordinator(snapshot_data())
        asyncio.run(sensor.async_setup_entry(None, entry, lambda items: order.append(("add", len(items)))))
        assert order[0] == ("enable", valve.entity_id) and order[1][0] == "add" and len(order) == 2, order
        # Without data nothing is enabled and nothing is added
        order.clear()
        entry.runtime_data = FakeCoordinator(None)
        asyncio.run(sensor.async_setup_entry(None, entry, lambda items: order.append(("add", len(items)))))
        assert order == []
    finally:
        install_entity_registry()


if __name__ == "__main__":
    sys.exit(1 if run(dict(globals())) else 0)
