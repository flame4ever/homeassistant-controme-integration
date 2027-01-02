"""Support for Controme climate devices."""
import json
import logging
import math
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import (
    ATTR_TEMPERATURE,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .api import (
    ContromeAuthError,
    SCENES_REQUEST_TIMEOUT,
    async_get_json,
    async_post,
    room_write_url,
    scene_write_url,
    scenes_read_url,
)
from .coordinator import ContromeConfigEntry
from .helpers import (
    check_scene_for_room,
    find_room,
    floor_info,
    is_synthetic_room,
    iter_rooms,
    parse_mode_end,
    room_outputs,
    room_labels,
    scenes_for_room,
    to_float,
)
from .schedule import next_switch
from .const import (
    DOMAIN,
    CONF_API_URL,
    CONF_HAUS_ID,
    CONF_USER,
    CONF_PASSWORD,
    CONF_RELAY_OUTPUTS,
    CONF_SET_TEMPERATURE_MODE,
    CONF_TEMPORARY_DURATION,
    SET_TEMPERATURE_TEMPORARY,
    MIN_TEMPERATURE,
    MAX_TEMPERATURE,
    TEMPERATURE_STEP,
)

_LOGGER = logging.getLogger(__name__)
# Send temperature changes to the Controme system one at a time
PARALLEL_UPDATES = 1
# Controme reports a temporary temperature only after some seconds, refresh afterwards
DELAYED_REFRESH_SECONDS = 10
# A running raise only counts as ended by another value after Controme had this long to report it
RAISE_REPORT_SECONDS = 30

# Home Assistant 2026.11 renamed the temperature attributes of climate entities to
# "native_..."; the old names stop working in 2027.11. Older versions only read the old ones
NATIVE_TEMPERATURES = hasattr(ClimateEntity, "native_temperature_unit")

# Controme documents "heating", "cooling", "off" and "on"; some firmwares report
# capitalized strings ("Heating") or integers. Controme does not document the integers,
# they follow the IP-Symcon module: 0 = cooling, 1 = off, 2 = heating, 3 = on. This order
# also explains the swap of "off" and "cooling" when writing that issue #22 describes.
BETRIEBSART_TO_HVAC_MODE = {
    "heating": HVACMode.HEAT,
    "on": HVACMode.HEAT,
    "cooling": HVACMode.COOL,
    "off": HVACMode.OFF,
    0: HVACMode.COOL,
    1: HVACMode.OFF,
    2: HVACMode.HEAT,
    3: HVACMode.HEAT,
}

def betriebsart_to_hvac_mode(betriebsart: Any) -> HVACMode:
    """Map a Controme betriebsart to an HVAC mode, defaulting to heating."""
    if isinstance(betriebsart, str):
        betriebsart = betriebsart.strip().lower()
        # Digit strings ("0", "1", "2") are treated like the integer values
        if betriebsart.isascii() and betriebsart.isdigit():
            betriebsart = int(betriebsart)
    # bool is a subclass of int, so True/False must not match 1/0; other types
    # (e.g. lists) are not hashable and cannot be looked up
    if isinstance(betriebsart, (str, int)) and not isinstance(betriebsart, bool):
        hvac_mode = BETRIEBSART_TO_HVAC_MODE.get(betriebsart)
        if hvac_mode is not None:
            return hvac_mode
    _LOGGER.debug("Unknown betriebsart %r, using heating", betriebsart)
    return HVACMode.HEAT

def temporary_mode(value: Any) -> bool:
    """Interpret "is_temporary_mode" (bool, or strings like "true"/"false")."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)

async def async_setup_entry(hass: HomeAssistant, entry: ContromeConfigEntry, async_add_entities):
    """Set up the Controme climate platform, rooms that Controme reports later are added too."""
    coordinator = entry.runtime_data
    house_id = entry.data[CONF_HAUS_ID]
    known: set[str] = set()

    @callback
    def _async_add_new_rooms() -> None:
        """Add a climate entity for every room that has none yet."""
        climate_devices = []
        registry = er.async_get(hass)
        # Process all floors and rooms
        for floor_id, room_id, room in iter_rooms(coordinator.data):
            unique_id = f"{house_id}_{floor_id}_{room_id}_climate"
            # A room whose device was deleted is no longer registered and is created again
            if unique_id in known and registry.async_get_entity_id("climate", DOMAIN, unique_id) is not None:
                continue
            known.add(unique_id)
            room_name = room.get("name") or f"Room {room_id}"
            room["floor_id"] = floor_id
            room["room_id"] = room_id

            device_info = DeviceInfo(
                identifiers={(DOMAIN, f"{house_id}_{floor_id}_{room_id}")},
                name=room_name,
                manufacturer="Controme",
                model="Room",
                via_device_id=coordinator.hub_device_id,
            )

            climate_devices.append(
                ContromeClimate(
                    coordinator,
                    entry,
                    room,
                    device_info,
                )
            )

        if climate_devices:
            async_add_entities(climate_devices)

    _async_add_new_rooms()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_rooms))

class ContromeClimate(CoordinatorEntity, ClimateEntity, RestoreEntity):
    """Representation of a Controme Climate device."""

    _attr_has_entity_name = True
    # The entity takes the name of its room device
    _attr_name = None
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    if not NATIVE_TEMPERATURES:
        # Home Assistant before 2026.11 reads the temperatures under the old names
        _attr_temperature_unit = UnitOfTemperature.CELSIUS

        @property
        def current_temperature(self) -> float | None:
            """Return the current temperature."""
            return self._attr_native_current_temperature

        @property
        def target_temperature(self) -> float | None:
            """Return the target temperature."""
            return self._attr_native_target_temperature

    _attr_target_temperature_step = TEMPERATURE_STEP
    _attr_min_temp = MIN_TEMPERATURE
    _attr_max_temp = MAX_TEMPERATURE
    # The mode follows the Controme betriebsart, switching it is not implemented
    _attr_hvac_modes = [HVACMode.HEAT]
    _attr_hvac_mode = HVACMode.HEAT
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE
    # The scene list rarely changes and the attributes for the panel only describe the
    # room or change with every update, keep them out of the recorder database
    _unrecorded_attributes = frozenset({
        "scenes", "floor_id", "floor_index", "room_id", "floor_name", "room_icon", "outputs",
        "raise_until", "raise_previous_target",
        "schedule_enabled", "schedule_next", "schedule_next_temperature", "schedule_return_target",
    })

    def __init__(self, coordinator, config_entry, room_data, device_info):
        """Initialize the climate device."""
        super().__init__(coordinator)
        self._base_url = config_entry.data[CONF_API_URL].rstrip('/')
        self._device_info = device_info
        self._room_id = room_data.get("room_id", room_data.get("id"))
        room_name = room_data.get("name") or f"Room {self._room_id}"
        self._floor_id = room_data.get("floor_id")
        self._house_id = config_entry.data[CONF_HAUS_ID]
        self._user = config_entry.data[CONF_USER]
        self._password = config_entry.data[CONF_PASSWORD]
        self._entry_id = config_entry.entry_id
        options = config_entry.options
        # climate.set_temperature sets a temporary target instead of the permanent one
        self._set_temporary = options.get(CONF_SET_TEMPERATURE_MODE) == SET_TEMPERATURE_TEMPORARY
        # Its duration in minutes, None = the default duration of Controme
        self._temporary_duration = options.get(CONF_TEMPORARY_DURATION)
        self._relay_outputs = bool(options.get(CONF_RELAY_OUTPUTS))
        self._attr_unique_id = f"{config_entry.data[CONF_HAUS_ID]}_{self._floor_id}_{self._room_id}_climate"
        self.entity_id = f"climate.controme_{slugify(room_name)}"
        # Floors without rooms and rooms without ID have no real room ID to send to
        self._synthetic_room = is_synthetic_room(coordinator.data, room_data)
        self._room_present = True
        self._unsub_delayed_refresh = None
        # The firmware does not report a running raise, so it is remembered here
        self._raise: dict[str, Any] | None = None
        # A switching point of the schedule that came during a temporary value,
        # it is set when the temporary value ends (or ends it with the reset)
        self._schedule_return: float | None = None
        self._schedule_task = None
        # Counts the successful target writes, a failed schedule write only retries if none came since
        self._target_writes = 0
        self._schedule_retrying = False
        self._update_from_data(room_data)

    def _update_from_data(self, data):
        """Update attrs from data."""
        self._attr_native_current_temperature = to_float(data.get("temperatur"))
        self._attr_native_target_temperature = to_float(data.get("solltemperatur"))
        self._attr_current_humidity = to_float(data.get("luftfeuchte"))
        # Only the current mode is offered, as it cannot be switched from Home Assistant
        self._attr_hvac_mode = betriebsart_to_hvac_mode(data.get("betriebsart"))
        self._attr_hvac_modes = [self._attr_hvac_mode]
        self._attr_hvac_action = self._hvac_action_from_outputs(data.get("ausgang"))
        self._temporary_attributes = self._temporary_attributes_from_data(data)
        self._room_scenes = self._room_scenes_from_coordinator()
        self._panel_attributes = self._panel_attributes_from_data(data)
        self._sync_raise()

    def _sync_raise(self) -> None:
        """Forget a raise once Controme reports another value (ended early or changed elsewhere)."""
        if self._raise is None or self._attr_native_target_temperature == self._raise["temperature"]:
            return
        if dt_util.utcnow() - self._raise["since"] >= timedelta(seconds=RAISE_REPORT_SECONDS):
            self._raise = None
        else:
            # Controme has not reported the raise yet, keeping and renewing need its value
            self._attr_native_target_temperature = self._raise["temperature"]

    def _panel_attributes_from_data(self, data) -> dict[str, Any]:
        """Return the room description for the dashboard panel, leaving out what is unknown."""
        attributes = {"floor_id": self._floor_id, "room_id": self._room_id}
        floor_index, floor_name = floor_info(self.coordinator.data, self._floor_id)
        if floor_index is not None:
            attributes["floor_index"] = floor_index
        if floor_name is not None:
            attributes["floor_name"] = floor_name
        room_icon = self.coordinator.room_icons.get((self._floor_id, self._room_id))
        if room_icon is not None:
            attributes["room_icon"] = room_icon
        # Only if /outs/ reported outputs for this room
        outputs = room_outputs(data.get("ausgang"), self._relay_outputs)
        if outputs:
            attributes["outputs"] = outputs
        return attributes

    @callback
    def _handle_scenes_update(self) -> None:
        """Show the new scene list; the room data is not taken again, it is older than a set target."""
        self._room_scenes = self._room_scenes_from_coordinator()
        self.async_write_ha_state()

    def _room_scenes_from_coordinator(self) -> list[dict[str, Any]] | None:
        """Return the scenes activate_scene would allow for this room, None while the list is unknown."""
        scenes = self.coordinator.scenes
        if not isinstance(scenes, list):
            return None
        labels, target_label = self._scene_labels()
        return scenes_for_room(scenes, target_label, [label for _f, _r, label in labels])

    @staticmethod
    def _temporary_attributes_from_data(data) -> dict[str, Any]:
        """Return the temporary mode attributes, only for fields /temps/ actually reports."""
        attributes = {}
        if "is_temporary_mode" in data:
            attributes["temporary_mode"] = temporary_mode(data["is_temporary_mode"])
        if "mode_end_datetime" in data:
            attributes["temporary_until"] = parse_mode_end(data["mode_end_datetime"])
        if "perm_solltemperatur" in data:
            attributes["permanent_target_temperature"] = to_float(data["perm_solltemperatur"])
        return attributes

    def _hvac_action_from_outputs(self, ausgang: Any) -> HVACAction | None:
        """Derive the HVAC action from the room's output (valve) values."""
        if self._attr_hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        values = [to_float(value) for value in ausgang.values()] if isinstance(ausgang, dict) else []
        values = [value for value in values if value is not None]
        # Rooms without outputs (or without output data) have no known action
        if not values:
            return None
        if any(value > 0 for value in values):
            return HVACAction.COOLING if self._attr_hvac_mode == HVACMode.COOL else HVACAction.HEATING
        return HVACAction.IDLE

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        room = find_room(self.coordinator.data, self._floor_id, self._room_id)
        if room is None:
            self._room_present = False
        else:
            self._room_present = True
            self._update_from_data(room)
            self._apply_schedule_return_if_ended()
        self.async_write_ha_state()

    def _temporary_running(self) -> bool:
        """Return True while a raise of this integration or a reported temporary value runs."""
        return self._raise is not None or self._temporary_attributes.get("temporary_mode") is True

    @callback
    def _apply_schedule_return_if_ended(self) -> None:
        """Set the remembered switching point once the temporary value has ended.

        Only while the schedule is still active and the panel may still change the room;
        otherwise the remembered value is dropped.
        """
        if self._schedule_return is None or self._temporary_running():
            return
        temperature = self._schedule_return
        self._schedule_return = None
        manager = self._schedule_manager()
        if manager is None or not manager.may_switch(self._attr_unique_id, self.entity_id):
            _LOGGER.debug("Schedule value %s for room %s dropped, the schedule may not switch it", temperature, self._room_id)
            return
        if temperature == self._attr_native_target_temperature:
            return
        _LOGGER.debug("Temporary value of room %s ended, setting the schedule value %s", self._room_id, temperature)
        self._schedule_task = self.hass.async_create_task(self._async_set_schedule_value(temperature))

    async def _async_set_schedule_value(self, temperature: float) -> None:
        """Write a switching point as permanent target; after an error it is tried again with the next update."""
        writes = self._target_writes
        try:
            await self.async_set_permanent_temperature(temperature)
            self._schedule_retrying = False
        except HomeAssistantError as err:
            # Warn once, the retries with every update only at debug level
            log = _LOGGER.debug if self._schedule_retrying else _LOGGER.warning
            log("Schedule value %s °C for room %s could not be set: %s", temperature, self._room_id, err)
            # Not again if another target was set in the meantime
            if self._schedule_return is None and self._target_writes == writes:
                self._schedule_return = temperature
                self._schedule_retrying = True
        finally:
            self._schedule_task = None

    @callback
    def async_clear_schedule_return(self) -> None:
        """Forget a remembered switching point (schedule switched off or removed)."""
        if self._schedule_return is not None:
            self._schedule_return = None
            self.async_write_ha_state()

    @callback
    def _cancel_schedule_task(self) -> None:
        """Cancel a pending write of a switching point (removal or unload)."""
        if self._schedule_task is not None and not self._schedule_task.done():
            self._schedule_task.cancel()
        self._schedule_task = None

    def _schedule_manager(self):
        return getattr(self.coordinator, "schedule_manager", None)

    async def async_apply_schedule(self, temperature: float) -> None:
        """Apply a due switching point (called by the schedule every minute it is due).

        During a temporary value the point becomes the value to return to, the
        temporary value keeps running. Otherwise it is set as permanent target.
        """
        if self._synthetic_room or not self.available:
            _LOGGER.debug("Schedule value %s not applied, room %s is not available", temperature, self._room_id)
            return
        if self._temporary_running():
            self._schedule_return = temperature
            self.async_write_ha_state()
            return
        if temperature == self._attr_native_target_temperature:
            return
        await self.async_set_permanent_temperature(temperature)

    @property
    def available(self) -> bool:
        """Return if the coordinator is up and the room is still reported."""
        # CoordinatorEntity.available only reflects the last coordinator update
        return super().available and self._room_present

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the temporary mode attributes if Controme reports them, the scenes and room data."""
        attributes = {**self._temporary_attributes, **self._panel_attributes}
        if self._raise is not None:
            attributes["raise_until"] = self._raise["until"].isoformat()
            attributes["raise_previous_target"] = self._raise["previous"]
        attributes.update(self._schedule_attributes())
        if self._room_scenes is not None:
            attributes["scenes"] = self._room_scenes
        return attributes

    def _schedule_attributes(self) -> dict[str, Any]:
        """Return whether the room has an active schedule, its next point and a remembered value."""
        attributes: dict[str, Any] = {}
        manager = self._schedule_manager()
        schedule = manager.get(self._attr_unique_id) if manager is not None else None
        if schedule is not None:
            attributes["schedule_enabled"] = schedule["enabled"]
            upcoming = next_switch(schedule, dt_util.now())
            if upcoming is not None:
                attributes["schedule_next"] = upcoming[0].isoformat()
                attributes["schedule_next_temperature"] = upcoming[1]
        if self._schedule_return is not None:
            attributes["schedule_return_target"] = self._schedule_return
        return attributes

    async def _async_write(self, endpoint: str, data: dict[str, Any]) -> str:
        """Send a write request for this room via the central API helper."""
        try:
            return await async_post(self.hass, self._base_url, endpoint, data, self._user, self._password)
        except ContromeAuthError:
            # Changed in Controme or not checked during the setup: ask for new ones
            entry = self.hass.config_entries.async_get_entry(self._entry_id)
            if entry is not None:
                entry.async_start_reauth(self.hass)
            raise

    def _check_real_room(self) -> None:
        """Raise ServiceValidationError for floors without rooms and rooms without ID."""
        if self._synthetic_room:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_a_room",
                translation_placeholders={"room_id": str(self._room_id)},
            )

    def _check_entry_loaded(self) -> None:
        """Raise a translated ServiceValidationError unless the config entry is loaded."""
        service.async_get_config_entry(self.hass, DOMAIN, self._entry_id)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Reject mode changes, the betriebsart can only be changed in Controme.

        The firmware rejects the documented betriebsart write (HTTP 400), so
        nothing is sent; selecting the current mode does nothing.
        """
        if hvac_mode != self._attr_hvac_mode:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="hvac_mode_not_supported",
                translation_placeholders={"mode": str(hvac_mode)},
            )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature (climate.set_temperature).

        The permanent target, or with the option "temporary" a temporary one.
        """
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None:
            return
        if self._set_temporary:
            await self.async_set_temporary_temperature(temperature, self._temporary_duration)
            return
        await self.async_set_permanent_temperature(temperature)

    async def async_set_permanent_temperature(self, temperature: float) -> None:
        """Set the permanent target temperature (service controme.set_permanent_temperature).

        This ends a temporary value. The schedule and "keep" of the panel use it too,
        whatever the option for climate.set_temperature says.
        """
        self._check_real_room()

        await self._async_write(
            room_write_url(self._base_url, self._house_id, "soll", self._room_id),
            {"soll": str(float(temperature))},
        )

        # Set local value immediately for responsive UI
        self._attr_native_target_temperature = temperature
        self._target_writes += 1
        self._raise = None
        # A new permanent target replaces a remembered switching point
        self._schedule_return = None
        self.async_write_ha_state()

        # Request a data refresh to update all entities
        await self.coordinator.async_request_refresh()

    async def async_set_temporary_temperature(
        self, temperature: float, duration: int | None = None
    ) -> None:
        """Set a temporary target temperature (service controme.set_temporary_temperature).

        Without a duration Controme uses its default duration ("default").
        """
        self._check_entry_loaded()
        self._check_real_room()
        # A new raise during a running one still returns to the value before the first one
        previous = self._raise["previous"] if self._raise else self._attr_native_target_temperature
        await self._async_write(
            room_write_url(self._base_url, self._house_id, "ziel", self._room_id),
            {
                "ziel": str(float(temperature)),
                "duration": "default" if duration is None else str(duration),
            },
        )

        now = dt_util.utcnow()
        if duration is not None and previous is not None:
            until = now + timedelta(minutes=duration)
        else:
            # Without a duration the end stays unknown, a running raise keeps its value to return to
            until = self._raise["until"] if self._raise else None
        self._raise = None if until is None else {
            "temperature": temperature,
            "previous": previous,
            "until": until,
            "since": now,
        }
        # Show the value right away; Controme reports it only after a few seconds,
        # an immediate refresh would jump back to the old value
        self._attr_native_target_temperature = temperature
        self.async_write_ha_state()
        self._schedule_delayed_refresh()

    async def async_reset_temporary_temperature(self) -> None:
        """End a temporary temperature (service controme.reset_temporary_temperature).

        Controme has no reset call; a normal soll write ends the temporary value.
        The permanent target temperature reported by Controme ("perm_solltemperatur"),
        or else the value before a raise of this integration, is sent again, so the
        permanent value itself does not change. Without one of them nothing is sent.
        """
        self._check_entry_loaded()
        self._check_real_room()
        room = find_room(self.coordinator.data, self._floor_id, self._room_id) or {}
        if "is_temporary_mode" in room and not temporary_mode(room["is_temporary_mode"]):
            _LOGGER.debug("Room %s has no temporary temperature, nothing to reset", self._room_id)
            return
        # A switching point that came during the temporary value wins over the old target
        permanent = self._schedule_return
        if permanent is None:
            permanent = to_float(room.get("perm_solltemperatur"))
        if permanent is None and self._raise is not None:
            permanent = self._raise["previous"]
        if permanent is None or not math.isfinite(permanent):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="temporary_reset_unavailable",
                translation_placeholders={"room_id": str(self._room_id)},
            )

        await self._async_write(
            room_write_url(self._base_url, self._house_id, "soll", self._room_id),
            {"soll": str(permanent)},
        )
        # Controme reports the end of the temporary value only after some seconds
        self._attr_native_target_temperature = permanent
        self._raise = None
        self._schedule_return = None
        self.async_write_ha_state()
        self._schedule_delayed_refresh()

    async def async_activate_scene(self, scene_id: int, duration: int | None = None) -> None:
        """Activate a Controme scene for this room (service controme.activate_scene).

        Only scenes that list exactly this room are sent, with room_id of this
        room; without a duration the scene stays active until the next switch.
        """
        self._check_entry_loaded()
        self._check_real_room()

        scenes = await async_get_json(
            self.hass, scenes_read_url(self._base_url, self._house_id), SCENES_REQUEST_TIMEOUT
        )
        labels, target_label = self._scene_labels()
        problem = check_scene_for_room(scenes, scene_id, target_label, [label for _f, _r, label in labels])
        if problem is not None:
            key, placeholders = problem
            _LOGGER.debug("Scene %s not sent for room %s: %s", scene_id, self._room_id, key)
            # An unreadable scene list is a Controme problem, not a wrong user input
            if key == "scene_list_unavailable":
                raise HomeAssistantError(translation_domain=DOMAIN, translation_key=key)
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key=key,
                translation_placeholders=placeholders,
            )

        scene_data = {"room_id": str(self._room_id)}
        if duration is not None:
            scene_data["duration"] = str(duration)
        response_text = await self._async_write(
            scene_write_url(self._base_url, self._house_id, scene_id), scene_data
        )
        # The delayed refresh also reads the scene list again
        self.coordinator.invalidate_scenes()
        self._schedule_delayed_refresh()
        self._check_scene_roomlist(scene_id, response_text, labels)

    def _scene_labels(self) -> tuple[list, str]:
        """Return the (floor_id, room_id, "Etage / Raum") labels of all rooms and of this room."""
        labels = room_labels(self.coordinator.data)
        target_label = next(
            (label for floor_id, room_id, label in labels
             if floor_id == self._floor_id and room_id == self._room_id),
            "",
        )
        return labels, target_label

    def _check_scene_roomlist(self, scene_id: int, response_text: str, labels: list) -> None:
        """Raise if the scene response lists other rooms than this one.

        Controme answers with {"roomlist": {"<room id>": <temperature>, ...}, "time": ...};
        a missing or unreadable roomlist is only logged.
        """
        try:
            roomlist = json.loads(response_text).get("roomlist")
        except (ValueError, AttributeError):
            roomlist = None
        if not isinstance(roomlist, dict):
            _LOGGER.debug("Scene %s: no readable roomlist in the response", scene_id)
            return
        other_ids = [room_id for room_id in roomlist if str(room_id) != str(self._room_id)]
        if not other_ids:
            return
        names = {str(room_id): label for _floor_id, room_id, label in labels}
        other_rooms = ", ".join(names.get(str(room_id), f"Room {room_id}") for room_id in other_ids)
        _LOGGER.warning("Controme scene %s was applied to other rooms than %s: %s",
                        scene_id, self._room_id, other_rooms)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="scene_applied_to_other_rooms",
            translation_placeholders={"scene_id": str(scene_id), "rooms": other_rooms},
        )

    def _schedule_delayed_refresh(self) -> None:
        """Refresh the coordinator after DELAYED_REFRESH_SECONDS, replacing a pending refresh."""
        self._cancel_delayed_refresh()
        self._unsub_delayed_refresh = async_call_later(
            self.hass, DELAYED_REFRESH_SECONDS, self._async_delayed_refresh
        )

    async def _async_delayed_refresh(self, _now) -> None:
        """Refresh the coordinator data after a write."""
        self._unsub_delayed_refresh = None
        await self.coordinator.async_request_refresh()

    def _cancel_delayed_refresh(self) -> None:
        """Cancel a pending delayed refresh."""
        if self._unsub_delayed_refresh is not None:
            self._unsub_delayed_refresh()
            self._unsub_delayed_refresh = None

    async def async_added_to_hass(self) -> None:
        """Register the cancellation of a pending delayed refresh for removal/unload."""
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_delayed_refresh)
        self.async_on_remove(self._cancel_schedule_task)
        # The attribute "scenes" follows the scene list, which is read in the background
        self.async_on_remove(self.coordinator.async_add_scene_listener(self._handle_scenes_update))
        manager = self._schedule_manager()
        if manager is not None:
            self.async_on_remove(manager.async_register_room(self._attr_unique_id, self))
        await self._async_restore_raise()

    @property
    def extra_restore_state_data(self) -> RestoredExtraData | None:
        """Store a running raise and a remembered switching point, also while unavailable."""
        data: dict[str, Any] = {}
        if self._raise is not None:
            data.update({
                "temperature": self._raise["temperature"],
                "previous": self._raise["previous"],
                "until": self._raise["until"].isoformat(),
            })
        if self._schedule_return is not None:
            data["schedule_return"] = self._schedule_return
        return RestoredExtraData(data) if data else None

    async def _async_restore_raise(self) -> None:
        """Remember a raise across a restart as long as Controme still reports its value."""
        stored = await self.async_get_last_extra_data()
        if stored is None:
            return
        data = stored.as_dict()
        # A switching point that came during a temporary value: set with the next update
        # if the temporary value has ended in the meantime
        self._schedule_return = to_float(data.get("schedule_return"))
        temperature = to_float(data.get("temperature"))
        previous = to_float(data.get("previous"))
        try:
            until = datetime.fromisoformat(data.get("until"))
        except (TypeError, ValueError):
            return
        if temperature is None or previous is None or temperature != self._attr_native_target_temperature:
            return
        self._raise = {"temperature": temperature, "previous": previous, "until": until, "since": dt_util.utcnow()}
        self.async_write_ha_state()
