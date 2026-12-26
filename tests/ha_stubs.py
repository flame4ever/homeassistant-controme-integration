"""Minimal Home Assistant, aiohttp and voluptuous stubs for the offline tests.

Only what the Controme modules use is modelled; everything else is a dummy class,
so the package can be imported without Home Assistant installed.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import enum
import re
import sys
import types
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class _DummyMeta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return name


class Dummy(metaclass=_DummyMeta):
    """Stand-in for any HA class: subclassable, subscriptable, callable."""

    def __init__(self, *args, **kwargs):
        pass

    def __class_getitem__(cls, item):
        return cls

    def __init_subclass__(cls, **kwargs):
        pass


class _StubModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = type(name, (Dummy,), {})
        setattr(self, name, value)
        return value


class HVACMode(enum.StrEnum):
    OFF = "off"
    HEAT = "heat"
    COOL = "cool"


class ClimateEntityFeature(enum.IntFlag):
    TARGET_TEMPERATURE = 1
    TURN_OFF = 128
    TURN_ON = 256


class HVACAction(enum.StrEnum):
    OFF = "off"
    HEATING = "heating"
    COOLING = "cooling"
    IDLE = "idle"


class HomeAssistantError(Exception):
    """Like the HA 2026.9.1 exception: translation_* keyword arguments."""

    def __init__(self, *args, translation_domain=None, translation_key=None,
                 translation_placeholders=None):
        if not args and translation_key and translation_domain:
            args = (translation_key,)
        super().__init__(*args)
        self.translation_domain = translation_domain
        self.translation_key = translation_key
        self.translation_placeholders = translation_placeholders


class ServiceValidationError(HomeAssistantError):
    pass


class ClientError(Exception):
    pass


@dataclass(frozen=True, kw_only=True)
class SensorEntityDescription:
    """The fields of the HA entity description the Controme sensors use."""

    key: str
    translation_key: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    native_unit_of_measurement: str | None = None
    suggested_display_precision: int | None = None
    entity_registry_enabled_default: bool = True
    entity_category: str | None = None
    icon: str | None = None
    has_entity_name: bool = False
    name: str | None = None


def slugify(text, separator="_"):
    """Approximation of homeassistant.util.slugify (python-slugify with unidecode)."""
    text = unicodedata.normalize("NFKD", str(text).replace("ß", "ss"))
    text = text.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", separator, text).strip(separator)


class ClientTimeout:
    def __init__(self, total=None):
        self.total = total


class Invalid(Exception):
    """voluptuous.Invalid"""


class _Required(str):
    """voluptuous.Required: compares like its key, so schemas stay plain dicts."""


class _Optional(str):
    """voluptuous.Optional: compares like its key, so schemas stay plain dicts."""


def _make_optional(key, default):
    optional = _Optional(key)
    optional.default = default
    return optional


def validate_schema(schema, data):
    """Apply a schema dict like voluptuous: required keys, values, no extra keys."""
    for key in schema:
        if isinstance(key, _Required) and key not in data:
            raise Invalid(f"required key not provided: {key}")
    result = {}
    for key, value in data.items():
        if key not in schema:
            raise Invalid(f"extra keys not allowed: {key}")
        validator = schema[key]
        if callable(validator):
            result[key] = validator(value)
        elif value != validator:
            raise Invalid(f"not a valid value for {key}")
        else:
            result[key] = value
    return result


def cv_entity_id(value):
    """Like config_validation.entity_id: exactly one entity ID, no lists."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", value.lower()):
        raise Invalid("invalid entity ID")
    return value.lower()


class StaticPathConfig:
    def __init__(self, url_path, path, cache_headers=True):
        self.url_path, self.path, self.cache_headers = url_path, path, cache_headers


# The panels registered via panel_custom, by URL path
PANELS = {}


async def async_register_panel(hass, frontend_url_path, **kwargs):
    """Like panel_custom: overwriting an existing panel raises ValueError."""
    if frontend_url_path in PANELS:
        raise ValueError(f"Overwriting panel {frontend_url_path}")
    PANELS[frontend_url_path] = kwargs


def websocket_command(schema):
    """Like websocket_api.websocket_command: remember the schema on the handler."""
    def decorator(func):
        func.ws_schema = schema
        return func
    return decorator


class RestoredExtraData:
    def __init__(self, json_dict):
        self.json_dict = json_dict

    def as_dict(self):
        return self.json_dict


class RestoreEntity:
    """Like RestoreEntity: tests set the data stored before the last restart."""

    last_extra_data = None

    async def async_get_last_extra_data(self):
        return self.last_extra_data


class CoordinatorEntity:
    def __init__(self, coordinator, context=None):
        self.coordinator = coordinator
        self.hass = getattr(coordinator, "hass", None)
        self.writes = 0

    @property
    def available(self):
        return self.coordinator.last_update_success

    async def async_added_to_hass(self):
        pass

    def async_on_remove(self, func):
        self.__dict__.setdefault("on_remove", []).append(func)

    def simulate_remove(self):
        """Call the async_on_remove callbacks like HA does on removal/unload."""
        for func in self.__dict__.pop("on_remove", []):
            func()

    def async_write_ha_state(self):
        self.writes += 1


class FakeResponse:
    def __init__(self, status=200, text="", payload=None):
        self.status = status
        self._text = text
        self._payload = payload

    async def text(self):
        return self._text

    async def json(self, content_type=None):
        if isinstance(self._payload, BaseException):
            # e.g. ValueError for a body that is no JSON
            raise self._payload
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    """Records requests; responses come from a list (or callables raising errors)."""

    def __init__(self):
        self.posts = []
        self.gets = []
        self.get_timeouts = []
        self.post_responses = []
        self.get_responses = []

    def _next(self, responses):
        response = responses.pop(0) if responses else FakeResponse()
        if isinstance(response, BaseException):
            raise response
        return response

    def post(self, url, data=None, headers=None, timeout=None):
        self.posts.append({"url": url, "data": dict(data or {}), "timeout": timeout})
        return self._next(self.post_responses)

    def get(self, url, timeout=None):
        self.gets.append(url)
        self.get_timeouts.append(timeout)
        return self._next(self.get_responses)


SESSION = FakeSession()
# Calls of event.async_call_later: dicts with delay, action and cancelled flag
CALL_LATER = []


def async_call_later(hass, delay, action):
    """Record the call; the returned function cancels it like in HA."""
    call = {"delay": delay, "action": action, "cancelled": False}
    CALL_LATER.append(call)

    def cancel():
        call["cancelled"] = True

    return cancel


# Config entry IDs that service.async_get_config_entry treats as not loaded
UNLOADED_ENTRIES = set()


# Calls of event.async_track_time_change: dicts with action, kwargs and cancelled flag
TIME_CHANGE = []


def async_track_time_change(hass, action, **kwargs):
    """Record the listener; the returned function cancels it like in HA."""
    call = {"action": action, "kwargs": kwargs, "cancelled": False}
    TIME_CHANGE.append(call)

    def cancel():
        call["cancelled"] = True

    return cancel


class Store:
    """Like helpers.storage.Store: one dict per key, kept in STORES across instances."""

    def __init__(self, hass, version, key):
        self.version, self.key = version, key

    async def async_load(self):
        return STORES.get(self.key)

    async def async_save(self, data):
        import copy
        STORES[self.key] = copy.deepcopy(data)


STORES = {}


def cv_boolean(value):
    """Like config_validation.boolean for the values the panel sends."""
    if isinstance(value, bool):
        return value
    raise Invalid("invalid boolean")


def async_get_config_entry(hass, domain, entry_id):
    """Like HA 2026.9.1: translated ServiceValidationError for a missing/unloaded entry."""
    if entry_id in UNLOADED_ENTRIES:
        raise ServiceValidationError(
            translation_domain="homeassistant",
            translation_key="service_config_entry_not_loaded",
            translation_placeholders={"domain": domain, "entry_title": entry_id},
        )
    return entry_id

_MODULES = [
    "homeassistant", "homeassistant.config_entries", "homeassistant.core",
    "homeassistant.const", "homeassistant.exceptions", "homeassistant.helpers",
    "homeassistant.helpers.aiohttp_client", "homeassistant.helpers.update_coordinator",
    "homeassistant.helpers.device_registry", "homeassistant.helpers.selector",
    "homeassistant.helpers.config_validation", "homeassistant.helpers.entity",
    "homeassistant.helpers.event", "homeassistant.helpers.service",
    "homeassistant.helpers.restore_state", "homeassistant.helpers.storage",
    "homeassistant.helpers.entity_registry", "homeassistant.components.websocket_api",
    "homeassistant.helpers.service_info", "homeassistant.helpers.service_info.dhcp",
    "homeassistant.components.diagnostics",
    "homeassistant.components.frontend", "homeassistant.components.panel_custom",
    "homeassistant.components.http",
    "homeassistant.components", "homeassistant.components.climate",
    "homeassistant.components.sensor", "homeassistant.components.binary_sensor",
    "homeassistant.data_entry_flow", "homeassistant.util", "homeassistant.util.dt", "voluptuous", "aiohttp",
]


def install(time_zone):
    """Install the stubs in sys.modules and make the repository importable."""
    for name in _MODULES:
        sys.modules[name] = _StubModule(name)
    for name in _MODULES:
        parent, _, child = name.rpartition(".")
        if parent:
            setattr(sys.modules[parent], child, sys.modules[name])
    modules = sys.modules
    modules["homeassistant.core"].callback = lambda func: func
    modules["homeassistant.const"].ATTR_TEMPERATURE = "temperature"
    modules["homeassistant.exceptions"].HomeAssistantError = HomeAssistantError
    modules["homeassistant.exceptions"].ServiceValidationError = ServiceValidationError
    modules["homeassistant.components.climate"].HVACMode = HVACMode
    modules["homeassistant.components.climate"].HVACAction = HVACAction
    modules["homeassistant.components.climate"].ClimateEntityFeature = ClimateEntityFeature
    modules["homeassistant.helpers.service"].async_get_config_entry = async_get_config_entry
    modules["homeassistant.helpers.event"].async_call_later = async_call_later
    modules["homeassistant.helpers.event"].async_track_time_change = async_track_time_change
    modules["homeassistant.helpers.storage"].Store = Store
    modules["homeassistant.helpers.config_validation"].boolean = cv_boolean
    modules["homeassistant.util.dt"].now = lambda: datetime.now(time_zone)
    modules["homeassistant.util.dt"].as_local = lambda value: value.astimezone(time_zone)
    modules["homeassistant.components.climate"].DOMAIN = "climate"
    modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = CoordinatorEntity
    modules["homeassistant.helpers.restore_state"].RestoreEntity = RestoreEntity
    modules["homeassistant.helpers.restore_state"].RestoredExtraData = RestoredExtraData
    modules["homeassistant.helpers.device_registry"].DeviceInfo = dict
    modules["homeassistant.helpers.aiohttp_client"].async_get_clientsession = lambda hass: SESSION
    modules["homeassistant.helpers.config_validation"].config_entry_only_config_schema = lambda d: None
    modules["homeassistant.helpers.service"].registered = []
    modules["homeassistant.helpers.service"].async_register_platform_entity_service = (
        lambda hass, domain, name, **kwargs: modules["homeassistant.helpers.service"].registered.append(
            (domain, name, kwargs))
    )
    modules["homeassistant.util.dt"].get_default_time_zone = lambda: time_zone
    modules["homeassistant.util.dt"].utcnow = lambda: datetime.now(timezone.utc)
    modules["homeassistant.util"].slugify = slugify
    modules["homeassistant.components.sensor"].SensorEntityDescription = SensorEntityDescription
    modules["homeassistant.const"].PERCENTAGE = "%"
    modules["homeassistant.const"].ATTR_ENTITY_ID = "entity_id"
    modules["homeassistant.const"].STATE_UNAVAILABLE = "unavailable"
    modules["homeassistant.helpers.config_validation"].entity_id = cv_entity_id
    modules["homeassistant.components.http"].StaticPathConfig = StaticPathConfig
    modules["homeassistant.components.panel_custom"].async_register_panel = async_register_panel
    modules["homeassistant.components.frontend"].async_panel_exists = lambda hass, path: path in PANELS
    modules["homeassistant.components.frontend"].async_remove_panel = lambda hass, path: PANELS.pop(path)
    websocket_api = modules["homeassistant.components.websocket_api"]
    websocket_api.registered = []
    websocket_api.websocket_command = websocket_command
    websocket_api.async_response = lambda func: func
    websocket_api.async_register_command = lambda hass, func: websocket_api.registered.append(func)
    modules["homeassistant.config_entries"].ConfigFlow = type(
        "ConfigFlow", (Dummy,), {"__init_subclass__": classmethod(lambda cls, **kw: None)}
    )
    modules["aiohttp"].ClientError = ClientError
    modules["aiohttp"].ClientSession = type("ClientSession", (), {})
    modules["aiohttp"].ClientTimeout = ClientTimeout
    vol = modules["voluptuous"]
    vol.Invalid = Invalid
    vol.Required = lambda key, **kwargs: _Required(key)
    vol.Optional = lambda key, default=None, **kwargs: _make_optional(key, default)
    vol.All = lambda *validators: validators
    vol.Coerce = lambda kind: kind
    vol.Schema = lambda schema, **kwargs: schema
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
