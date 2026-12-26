"""Constants for the Controme integration."""

from typing import Final

# Integration domain
DOMAIN: Final = "controme"

# Configuration keys used in the web configuration
CONF_API_URL: Final = "api_url"
CONF_HAUS_ID: Final = "haus_id"
CONF_USER: Final = "user"
CONF_PASSWORD: Final = "password"

# Most Controme systems have a single house with ID 1
DEFAULT_HAUS_ID: Final = "1"

# Option: sensors whose last transmission is older than this (minutes) are stale
CONF_STALE_THRESHOLD: Final = "stale_threshold"
DEFAULT_STALE_THRESHOLD: Final = 15
# Below 5 minutes the minute resolution of Controme makes the flag flicker
MIN_STALE_THRESHOLD: Final = 5
MAX_STALE_THRESHOLD: Final = 1440

# Option: climate entities the dashboard panel may write to. Missing = every room of the entry,
# an empty list = everything is read only
CONF_PANEL_WRITE_ENTITIES: Final = "panel_write_entities"
# Options: rooms (entity registry IDs of their climate entities) and floors (floor IDs as text)
# the dashboard panel does not show. The entities themselves stay as they are
CONF_PANEL_HIDDEN_ENTITIES: Final = "panel_hidden_entities"
CONF_PANEL_HIDDEN_FLOORS: Final = "panel_hidden_floors"
# Option: show the panel in the sidebar of Home Assistant. Missing = shown
CONF_PANEL_SIDEBAR: Final = "panel_sidebar"

# Option: what climate.set_temperature sends, the permanent target ("soll", the default)
# or a temporary one ("ziel")
CONF_SET_TEMPERATURE_MODE: Final = "set_temperature_mode"
SET_TEMPERATURE_PERMANENT: Final = "permanent"
SET_TEMPERATURE_TEMPORARY: Final = "temporary"
# Option: minutes such a temporary target lasts. Missing = the default duration of Controme
CONF_TEMPORARY_DURATION: Final = "temporary_duration"
# Option: the outputs are relays that report 0/1, shown as 0/100 %
CONF_RELAY_OUTPUTS: Final = "relay_outputs"
# Option: names (IDs) of the sensors that are return sensors although their description does not
# say so. Missing = only what is_return_sensor recognizes
CONF_RETURN_SENSORS: Final = "return_sensors"

# Entity services of the climate entities
SERVICE_SET_TEMPORARY_TEMPERATURE: Final = "set_temporary_temperature"
SERVICE_ACTIVATE_SCENE: Final = "activate_scene"
SERVICE_RESET_TEMPORARY_TEMPERATURE: Final = "reset_temporary_temperature"
SERVICE_SET_PERMANENT_TEMPERATURE: Final = "set_permanent_temperature"
ATTR_DURATION: Final = "duration"
ATTR_SCENE_ID: Final = "scene_id"
# Same limits as the climate entities
MIN_TEMPERATURE: Final = 5
MAX_TEMPERATURE: Final = 30
TEMPERATURE_STEP: Final = 0.5
# Duration of temporary temperatures and scenes in minutes
MIN_DURATION: Final = 1
MAX_DURATION: Final = 1440

# Platforms are now defined in __init__.py

# New constants
SENSOR_TYPE_CURRENT = "current"
SENSOR_TYPE_TARGET = "target"
SENSOR_TYPE_HUMIDITY = "humidity"
SENSOR_TYPE_RETURN = "return"
SENSOR_TYPE_TOTAL_OFFSET = "total_offset"
SENSOR_TYPE_OPERATION_MODE = "operation_mode"
# Calculated from temperatur, solltemperatur and total_offset, so not in VALUE_MAP
SENSOR_TYPE_CONTROL_DEVIATION = "control_deviation"
# Mean of the room's outputs from /outs/ ("ausgang")
SENSOR_TYPE_VALVE = "valve"
# Further sensors of a room from "sensoren" are "sensor_{name}" (return sensors "return_{name}")
SENSOR_TYPE_ROOM_SENSOR_PREFIX = "sensor_"
# One sensor per output of a room from /outs/ is "output_{key}" with the stripped key
SENSOR_TYPE_OUTPUT_PREFIX = "output_"

SENSOR_TYPES = {
    SENSOR_TYPE_CURRENT: "temperatur",
    SENSOR_TYPE_TARGET: "solltemperatur",
    SENSOR_TYPE_HUMIDITY: "luftfeuchte",
    SENSOR_TYPE_TOTAL_OFFSET: "total_offset",
    SENSOR_TYPE_OPERATION_MODE: "betriebsart",
}

ENTITY_ID_MAP = {
    SENSOR_TYPE_CURRENT: "temperature",
    SENSOR_TYPE_TARGET: "target",
    SENSOR_TYPE_HUMIDITY: "humidity",
    SENSOR_TYPE_TOTAL_OFFSET: "offset",
    SENSOR_TYPE_OPERATION_MODE: "mode",
    SENSOR_TYPE_CONTROL_DEVIATION: "control_deviation",
    SENSOR_TYPE_VALVE: "valve",
}

# Map sensor types to API data keys
VALUE_MAP = {
    SENSOR_TYPE_CURRENT: "temperatur",
    SENSOR_TYPE_TARGET: "solltemperatur",
    SENSOR_TYPE_HUMIDITY: "luftfeuchte",
    SENSOR_TYPE_TOTAL_OFFSET: "total_offset",
    SENSOR_TYPE_OPERATION_MODE: "betriebsart",
}