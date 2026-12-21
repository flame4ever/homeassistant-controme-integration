"""WebSocket commands of the dashboard panel: its configuration and its write paths.

The panel never calls a service itself. A write is checked here against the allowlist
of the config entry (without a stored choice every room of the entry) and only then runs
one service for exactly one entity: a temporary temperature, its end, or keeping it.
Saving the weekly schedule of a room passes the same check; the schedule itself
switches only rooms that are still on the allowlist at the switching time.
This protects the write paths of the panel only, it is no user permission system.
"""
import logging
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import (
    ATTR_DURATION,
    CONF_HAUS_ID,
    CONF_PANEL_HIDDEN_ENTITIES,
    CONF_PANEL_HIDDEN_FLOORS,
    CONF_PANEL_WRITE_ENTITIES,
    DOMAIN,
    SERVICE_RESET_TEMPORARY_TEMPERATURE,
    SERVICE_SET_PERMANENT_TEMPERATURE,
    SERVICE_SET_TEMPORARY_TEMPERATURE,
)
from .helpers import iter_rooms
from .schedule import validate_days
from .services import validate_duration, validate_temperature

_LOGGER = logging.getLogger(__name__)

CLIMATE_DOMAIN = "climate"
# Ending and keeping carry a value reported by Controme, it may be off the grid of an input.
# It is only compared with the current state, never sent as it is.


def allowed_entities(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """Return the current entity IDs of the allowlist, only its own Controme climate entities.

    The option stores entity registry IDs, so a later entity with a reused entity ID is not
    allowed. Options saved by an earlier version hold entity IDs, the registry resolves both.
    Without the option nothing was chosen, then every room of the entry is allowed, also
    rooms that are added later. An empty list allows none.
    """
    registry = er.async_get(hass)
    stored = entry.options.get(CONF_PANEL_WRITE_ENTITIES)
    if stored is None:
        return [
            registered.entity_id
            for registered in er.async_entries_for_config_entry(registry, entry.entry_id)
            if registered.platform == DOMAIN and registered.domain == CLIMATE_DOMAIN
        ]
    allowed = []
    for stored_id in stored:
        registered = registry.async_get(stored_id)
        if (
            registered is not None
            and registered.platform == DOMAIN
            and registered.domain == CLIMATE_DOMAIN
            and registered.config_entry_id == entry.entry_id
        ):
            allowed.append(registered.entity_id)
    return allowed


# Earlier name, kept for the tests and other callers
_allowed_entities = allowed_entities


def hidden_entities(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """Return the entity IDs of the rooms the panel does not show.

    These are the rooms chosen one by one (stored as entity registry IDs) and every room of
    a hidden floor, also rooms that are added to such a floor later. Hiding only concerns
    what the panel shows: the entities, their data and the allowlist stay as they are.
    """
    registry = er.async_get(hass)
    hidden: set[str] = set()
    for stored_id in entry.options.get(CONF_PANEL_HIDDEN_ENTITIES) or []:
        registered = registry.async_get(stored_id)
        if (
            registered is not None
            and registered.platform == DOMAIN
            and registered.domain == CLIMATE_DOMAIN
            and registered.config_entry_id == entry.entry_id
        ):
            hidden.add(registered.entity_id)
    floors = {str(floor_id) for floor_id in entry.options.get(CONF_PANEL_HIDDEN_FLOORS) or []}
    if floors:
        house_id = entry.data[CONF_HAUS_ID]
        for floor_id, room_id, _room in iter_rooms(entry.runtime_data.data):
            if str(floor_id) not in floors:
                continue
            entity_id = registry.async_get_entity_id(
                CLIMATE_DOMAIN, DOMAIN, f"{house_id}_{floor_id}_{room_id}_climate"
            )
            if entity_id is not None:
                hidden.add(entity_id)
    return sorted(hidden)


@callback
@websocket_api.websocket_command({vol.Required("type"): "controme/panel/config"})
def websocket_panel_config(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Send the rooms the panel may write to and the rooms it does not show, nothing else."""
    write_entities: set[str] = set()
    hidden: set[str] = set()
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            write_entities.update(_allowed_entities(hass, entry))
            hidden.update(hidden_entities(hass, entry))
    connection.send_result(
        msg["id"], {"write_entities": sorted(write_entities), "hidden_entities": sorted(hidden)}
    )


def _check_panel_write(hass: HomeAssistant, entity_id: str) -> None:
    """Raise unless the panel may write to this room, every refusal sends nothing."""
    registered = er.async_get(hass).async_get(entity_id)
    if registered is None or registered.platform != DOMAIN or registered.domain != CLIMATE_DOMAIN:
        _LOGGER.debug("Panel write refused, not a Controme climate entity: %s", entity_id)
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="panel_not_a_room")

    entry = hass.config_entries.async_get_entry(registered.config_entry_id)
    if entry is None or entry.state is not ConfigEntryState.LOADED:
        _LOGGER.debug("Panel write refused, config entry not loaded: %s", entity_id)
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="panel_entry_not_loaded")

    if entity_id not in _allowed_entities(hass, entry):
        _LOGGER.debug("Panel write refused, not in the allowlist: %s", entity_id)
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="panel_write_not_allowed")

    # An entity service skips unavailable entities silently, this would look like a success
    state = hass.states.get(entity_id)
    if state is None or state.state == STATE_UNAVAILABLE:
        _LOGGER.debug("Panel write refused, room not available: %s", entity_id)
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="panel_room_unavailable")


@websocket_api.websocket_command({
    vol.Required("type"): "controme/panel/set_temporary_temperature",
    vol.Required(ATTR_ENTITY_ID): cv.entity_id,
    vol.Required(ATTR_TEMPERATURE): validate_temperature,
    vol.Required(ATTR_DURATION): validate_duration,
})
@websocket_api.async_response
async def websocket_panel_set_temporary_temperature(
    hass: HomeAssistant, connection, msg: dict[str, Any]
) -> None:
    """Set a temporary temperature for one allowed room."""
    entity_id = msg[ATTR_ENTITY_ID]
    _check_panel_write(hass, entity_id)

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_TEMPORARY_TEMPERATURE,
        {
            ATTR_ENTITY_ID: entity_id,
            ATTR_TEMPERATURE: msg[ATTR_TEMPERATURE],
            ATTR_DURATION: msg[ATTR_DURATION],
        },
        blocking=True,
        context=connection.context(msg),
    )
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): "controme/panel/reset_temporary_temperature",
    vol.Required(ATTR_ENTITY_ID): cv.entity_id,
    vol.Required(ATTR_TEMPERATURE): vol.Coerce(float),
})
@websocket_api.async_response
async def websocket_panel_reset_temporary_temperature(
    hass: HomeAssistant, connection, msg: dict[str, Any]
) -> None:
    """End the temporary temperature of one allowed room, with the value that was confirmed."""
    entity_id = msg[ATTR_ENTITY_ID]
    _check_panel_write(hass, entity_id)
    attributes = hass.states.get(entity_id).attributes
    if msg[ATTR_TEMPERATURE] != reset_target(attributes):
        _LOGGER.debug("Panel write refused, the value changed since the confirmation: %s", entity_id)
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="panel_value_changed")
    await hass.services.async_call(
        DOMAIN,
        SERVICE_RESET_TEMPORARY_TEMPERATURE,
        {ATTR_ENTITY_ID: entity_id},
        blocking=True,
        context=connection.context(msg),
    )
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): "controme/panel/keep_temporary_temperature",
    vol.Required(ATTR_ENTITY_ID): cv.entity_id,
    vol.Required(ATTR_TEMPERATURE): vol.Coerce(float),
})
@websocket_api.async_response
async def websocket_panel_keep_temporary_temperature(
    hass: HomeAssistant, connection, msg: dict[str, Any]
) -> None:
    """Make the confirmed temporary temperature of one allowed room its permanent target."""
    entity_id = msg[ATTR_ENTITY_ID]
    _check_panel_write(hass, entity_id)
    attributes = hass.states.get(entity_id).attributes
    temperature = attributes.get(ATTR_TEMPERATURE)
    if temperature is None or not (attributes.get("raise_until") or attributes.get("temporary_mode")):
        _LOGGER.debug("Panel write refused, no temporary temperature running: %s", entity_id)
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="panel_no_temporary")
    if msg[ATTR_TEMPERATURE] != temperature:
        _LOGGER.debug("Panel write refused, the value changed since the confirmation: %s", entity_id)
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="panel_value_changed")
    # Not climate.set_temperature: with the option "temporary" it would start a new temporary value
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_PERMANENT_TEMPERATURE,
        {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: temperature},
        blocking=True,
        context=connection.context(msg),
    )
    connection.send_result(msg["id"])


def reset_target(attributes) -> Any:
    """Return the value the reset sends: a remembered switching point, the permanent target
    reported by Controme, or the value before the raise (same order as the climate entity)."""
    for key in ("schedule_return_target", "permanent_target_temperature"):
        if attributes.get(key) is not None:
            return attributes[key]
    return attributes.get("raise_previous_target")


def _strict_bool(value: Any) -> bool:
    """Only true or false, no strings or numbers."""
    if not isinstance(value, bool):
        raise vol.Invalid("enabled must be true or false")
    return value


def _schedule_manager(hass: HomeAssistant, entry: ConfigEntry):
    return getattr(getattr(entry, "runtime_data", None), "schedule_manager", None)


@callback
@websocket_api.websocket_command({vol.Required("type"): "controme/panel/schedules"})
def websocket_panel_schedules(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Send the schedules of all rooms by entity ID (switching points only, nothing else)."""
    schedules: dict[str, Any] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        manager = _schedule_manager(hass, entry) if entry.state is ConfigEntryState.LOADED else None
        if manager is not None:
            schedules.update(manager.entity_schedules())
    connection.send_result(msg["id"], {"schedules": schedules})


@websocket_api.websocket_command({
    vol.Required("type"): "controme/panel/save_schedule",
    vol.Required(ATTR_ENTITY_ID): cv.entity_id,
    vol.Required("enabled"): _strict_bool,
    vol.Required("days"): validate_days,
})
@websocket_api.async_response
async def websocket_panel_save_schedule(hass: HomeAssistant, connection, msg: dict[str, Any]) -> None:
    """Store the weekly schedule of one allowed room, nothing is sent to Controme here."""
    entity_id = msg[ATTR_ENTITY_ID]
    _check_panel_write(hass, entity_id)
    registered = er.async_get(hass).async_get(entity_id)
    entry = hass.config_entries.async_get_entry(registered.config_entry_id)
    manager = _schedule_manager(hass, entry)
    if manager is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="panel_entry_not_loaded")
    await manager.async_save_room(registered.unique_id, msg["enabled"], msg["days"])
    connection.send_result(msg["id"])


@callback
def async_setup_websocket(hass: HomeAssistant) -> None:
    """Register the WebSocket commands of the panel (once, independent of config entries)."""
    websocket_api.async_register_command(hass, websocket_panel_config)
    websocket_api.async_register_command(hass, websocket_panel_set_temporary_temperature)
    websocket_api.async_register_command(hass, websocket_panel_reset_temporary_temperature)
    websocket_api.async_register_command(hass, websocket_panel_keep_temporary_temperature)
    websocket_api.async_register_command(hass, websocket_panel_schedules)
    websocket_api.async_register_command(hass, websocket_panel_save_schedule)
