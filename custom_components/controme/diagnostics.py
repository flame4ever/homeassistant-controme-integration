"""Diagnostics of a Controme config entry, without the address and the credentials."""
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_API_URL, CONF_PASSWORD, CONF_USER
from .coordinator import ContromeConfigEntry

TO_REDACT = {CONF_API_URL, CONF_USER, CONF_PASSWORD}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ContromeConfigEntry
) -> dict[str, Any]:
    """Return the configuration and the last data read from Controme."""
    diagnostics: dict[str, Any] = {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
            "state": str(entry.state),
        },
    }
    # An entry that is not loaded (e.g. Controme was not reachable at the start) has no data
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None:
        return diagnostics
    return {
        **diagnostics,
        "last_update_success": coordinator.last_update_success,
        # Rooms with temperatures, sensors and outputs as Controme reports them
        "data": coordinator.data,
        "scenes": coordinator.scenes,
        "room_icons": {
            f"{floor_id}/{room_id}": icon for (floor_id, room_id), icon in coordinator.room_icons.items()
        },
    }
