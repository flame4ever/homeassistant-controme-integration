"""The Controme integration."""
import logging
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.const import Platform
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from .coordinator import ContromeConfigEntry, ContromeDataUpdateCoordinator
from .api import SHORT_REQUEST_TIMEOUT, async_get_json, info_read_url
from .const import DOMAIN, CONF_HAUS_ID, CONF_API_URL
from .helpers import hub_versions, iter_rooms
from .panel import async_remove_panel, async_setup_panel
from .schedule import ScheduleManager
from .services import async_setup_services
from .websocket import allowed_entities, async_setup_websocket

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.CLIMATE, Platform.BINARY_SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Controme services and panel commands (once, independent of config entries)."""
    async_setup_services(hass)
    async_setup_websocket(hass)
    return True

async def async_setup_entry(hass: HomeAssistant, entry: ContromeConfigEntry) -> bool:
    """Set up Controme from a config entry."""
    coordinator = ContromeDataUpdateCoordinator(
        hass,
        entry,
        entry.data[CONF_API_URL],
        entry.data[CONF_HAUS_ID],
    )
    
    await coordinator.async_config_entry_first_refresh()

    # Software and hardware version of the hub, only set if /info/ reports them
    versions = await async_get_hub_versions(hass, entry.data[CONF_API_URL], entry.data[CONF_HAUS_ID])

    # Register the main Controme hub device, room devices link to it via its ID
    device_registry = dr.async_get(hass)
    hub_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.data[CONF_HAUS_ID])},
        manufacturer="Controme",
        name=f"Controme Home {entry.data[CONF_HAUS_ID]}",
        model="Thermostat API",
        **versions,
    )
    coordinator.hub_device_id = hub_device.id

    entry.runtime_data = coordinator

    # Before the platforms, so the climate entities find the schedules of their rooms
    schedules = ScheduleManager(
        hass, entry.entry_id, lambda entity_id: entity_id in allowed_entities(hass, entry)
    )
    await schedules.async_load()
    coordinator.schedule_manager = schedules
    entry.async_on_unload(schedules.async_stop)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_setup_panel(hass, entry)
    schedules.async_start()
    return True

async def async_get_hub_versions(hass: HomeAssistant, base_url: str, house_id: str) -> dict[str, str]:
    """Read /info/ once (no credentials, 5 s timeout) and return sw_version/hw_version.

    Errors, timeouts, unreadable JSON and an empty answer ({}) only return {},
    so the setup never fails because of the info.
    """
    info = await async_get_json(hass, info_read_url(base_url, house_id), SHORT_REQUEST_TIMEOUT)
    versions = hub_versions(info)
    if not versions:
        _LOGGER.debug("Controme /info/ reports no software or hardware version")
    return versions

async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ContromeConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow deleting the device of a room that Controme no longer reports.

    The hub and the rooms of the last update cannot be deleted. Devices are not removed
    automatically: a room missing from one answer would lose its settings in Home Assistant.
    """
    # Without the last data of Controme nothing can be told apart
    if entry.state is not ConfigEntryState.LOADED:
        return False
    house_id = entry.data[CONF_HAUS_ID]
    present = {house_id} | {
        f"{house_id}_{floor_id}_{room_id}"
        for floor_id, room_id, _room in iter_rooms(entry.runtime_data.data)
    }
    return not any(
        domain == DOMAIN and identifier in present for domain, identifier in device.identifiers
    )

async def async_remove_entry(hass: HomeAssistant, entry: ContromeConfigEntry) -> None:
    """Delete what belongs to a removed config entry only: its stored schedules."""
    await ScheduleManager.async_remove_stored(hass, entry.entry_id)

async def async_unload_entry(hass: HomeAssistant, entry: ContromeConfigEntry) -> bool:
    """Unload a config entry, the panel goes away with the last one."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    others = any(
        other.entry_id != entry.entry_id and other.state is ConfigEntryState.LOADED
        for other in hass.config_entries.async_entries(DOMAIN)
    )
    if unloaded and others:
        # The other entries decide alone now whether the panel is in the sidebar
        await async_setup_panel(hass, without=entry)
    elif unloaded:
        async_remove_panel(hass)
    return unloaded