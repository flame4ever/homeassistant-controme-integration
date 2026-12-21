"""DataUpdateCoordinator for Controme integration."""
from datetime import timedelta
import logging
from typing import Any, Dict

from aiohttp import ClientError, ClientTimeout
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    SCENES_REQUEST_TIMEOUT,
    SHORT_REQUEST_TIMEOUT,
    async_get_json,
    rooms_read_url,
    scenes_read_url,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
REQUEST_TIMEOUT = ClientTimeout(total=10)
# The outputs are optional, so an unreachable /outs/ delays the update by at most 5 s
OUTS_REQUEST_TIMEOUT = ClientTimeout(total=5)
# Scenes change rarely: the list is read during setup, then at most every 10 minutes
# and with the next update after activate_scene
SCENES_REFRESH_SECONDS = 600
# The list is read in the background with SCENES_REQUEST_TIMEOUT, so a long list
# delays neither the setup nor an update
# The room icons from /rooms/ are only cosmetic and read as rarely as the scenes
ROOM_ICONS_REFRESH_SECONDS = 600

type ContromeConfigEntry = ConfigEntry["ContromeDataUpdateCoordinator"]

class ContromeDataUpdateCoordinator(DataUpdateCoordinator[Dict[str, Any]]):
    """Class to manage fetching Controme data."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        base_url: str,
        house_id: str,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=60),
        )
        # Entries of early versions may hold a trailing slash
        self._base_url = base_url.rstrip('/')
        self._house_id = house_id
        # Device registry ID of the Controme hub, set in async_setup_entry
        self.hub_device_id: str | None = None
        # Last scene list from /temperaturszenen/ (None until it was read once)
        self.scenes: list | None = None
        self._scenes_read_at: float | None = None
        self._scenes_task = None
        # Called when the scene list changed, see async_add_scene_listener
        self._scene_listeners: list = []
        # Icon names from /rooms/ by (floor ID, room ID), empty until they were read once
        self.room_icons: dict = {}
        self._room_icons_read_at: float | None = None
        # Weekly schedules of the rooms (schedule.ScheduleManager), set in async_setup_entry
        self.schedule_manager = None

    async def _async_update_data(self) -> Dict[str, Any]:
        """Fetch data from Controme API."""
        session = async_get_clientsession(self.hass)
        endpoint = f"{self._base_url}/get/json/v1/{self._house_id}/temps/"

        try:
            start_time = self.hass.loop.time()
            async with session.get(endpoint, timeout=REQUEST_TIMEOUT) as response:
                if response.status != 200:
                    raise UpdateFailed(
                        translation_domain=DOMAIN,
                        translation_key="update_failed",
                        translation_placeholders={"error": f"HTTP {response.status}"},
                    )
                data = await response.json(content_type=None)
            if not isinstance(data, list):
                # Rooms are read from a list of floors, anything else is not Controme room data
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="update_failed",
                    translation_placeholders={"error": "no list of floors"},
                )

            fetch_time = self.hass.loop.time() - start_time
            _LOGGER.debug("Finished fetching controme data in %.3f seconds (success: True)", fetch_time)
            
            # Log a sample of the data for debugging
            if data and isinstance(data, list) and len(data) > 0:
                _LOGGER.debug("Received data for %d floors", len(data))
                # Sample the first floor for debugging
                first_floor = data[0]
                if "raeume" in first_floor and first_floor["raeume"]:
                    sample_room = first_floor["raeume"][0]
                    # Log without sensitive values
                    safe_sample = {k: v for k, v in sample_room.items() 
                                if k not in ["password", "token"]}
                    _LOGGER.debug("Sample room data: %s", safe_sample)
            
        except (ClientError, TimeoutError, ValueError) as err:
            # UpdateFailed is logged by the coordinator itself, so no extra error log here
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err

        await self._async_add_outputs(session, data)
        self._async_update_scenes()
        await self._async_update_room_icons()
        return data

    def invalidate_scenes(self) -> None:
        """Read the scene list again with the next update (e.g. after activate_scene)."""
        self._scenes_read_at = None

    def _async_update_scenes(self) -> None:
        """Start reading the scene list in the background, throttled to SCENES_REFRESH_SECONDS.

        The update does not wait for it. While a read is running no second one starts;
        a failed read is retried after the same interval.
        """
        now = self.hass.loop.time()
        if self._scenes_read_at is not None and now - self._scenes_read_at < SCENES_REFRESH_SECONDS:
            return
        if self._scenes_task is not None and not self._scenes_task.done():
            return
        self._scenes_read_at = now
        self._scenes_task = self.config_entry.async_create_background_task(
            self.hass, self._async_read_scenes(), name=f"{DOMAIN} scene list"
        )

    async def _async_read_scenes(self) -> None:
        """Read the scene list and tell the entities if it changed.

        The scenes are optional: errors keep the last list and never fail an update.
        """
        scenes = await async_get_json(
            self.hass, scenes_read_url(self._base_url, self._house_id), SCENES_REQUEST_TIMEOUT
        )
        if not isinstance(scenes, list):
            _LOGGER.debug("Could not read the scene list, keeping the last one")
            return
        changed = scenes != self.scenes
        self.scenes = scenes
        if changed:
            for listener in list(self._scene_listeners):
                listener()

    def async_add_scene_listener(self, listener):
        """Call listener when the scene list changed; returns the function that ends this.

        Not the listeners of the coordinator: those take the room data as new, which is
        up to a minute old here and would undo a target that was just set.
        """
        self._scene_listeners.append(listener)

        def remove() -> None:
            if listener in self._scene_listeners:
                self._scene_listeners.remove(listener)

        return remove

    async def _async_add_outputs(self, session, data) -> None:
        """Add the output (valve) values of each room as "ausgang" to the room data.

        The outputs are optional, so errors only leave "ausgang" unset.
        """
        endpoint = f"{self._base_url}/get/json/v1/{self._house_id}/outs/"
        try:
            async with session.get(endpoint, timeout=OUTS_REQUEST_TIMEOUT) as response:
                if response.status != 200:
                    _LOGGER.debug("Could not fetch outputs: %s", response.status)
                    return
                outs = await response.json(content_type=None)
        except (ClientError, TimeoutError, ValueError) as err:
            _LOGGER.debug("Could not fetch outputs: %s", err)
            return

        if not isinstance(outs, list) or not isinstance(data, list):
            return
        # Malformed floors, room lists and rooms are skipped, so /outs/ never breaks the update
        outputs = {}
        for floor, room in _iter_floor_rooms(outs):
            key = _room_key(floor, room)
            if key is not None and isinstance(room.get("ausgang"), dict):
                outputs[key] = room["ausgang"]
        for floor, room in _iter_floor_rooms(data):
            key = _room_key(floor, room)
            if key in outputs:
                room["ausgang"] = outputs[key]

    async def _async_update_room_icons(self) -> None:
        """Read the room icons, throttled to ROOM_ICONS_REFRESH_SECONDS.

        The icons are optional: errors keep the last ones (none until the first
        successful read) and never fail the update.
        """
        now = self.hass.loop.time()
        if (
            self._room_icons_read_at is not None
            and now - self._room_icons_read_at < ROOM_ICONS_REFRESH_SECONDS
        ):
            return
        self._room_icons_read_at = now
        rooms = await async_get_json(
            self.hass, rooms_read_url(self._base_url, self._house_id), SHORT_REQUEST_TIMEOUT
        )
        if not isinstance(rooms, list):
            _LOGGER.debug("Could not read the room icons")
            return
        icons = {}
        for floor, room in _iter_floor_rooms(rooms):
            key = _room_key(floor, room)
            if key is not None and isinstance(room.get("icon"), str) and room["icon"]:
                icons[key] = room["icon"]
        self.room_icons = icons

def _iter_floor_rooms(floors: list):
    """Yield (floor, room) for all floors and rooms that are dicts."""
    for floor in floors:
        if not isinstance(floor, dict) or not isinstance(floor.get("raeume"), list):
            continue
        for room in floor["raeume"]:
            if isinstance(room, dict):
                yield floor, room

def _room_key(floor: dict, room: dict):
    """Return the (floor ID, room ID) key, or None if an ID cannot be used as key."""
    key = (floor.get("id"), room.get("id"))
    if all(part is None or isinstance(part, (int, str)) for part in key):
        return key
    return None
