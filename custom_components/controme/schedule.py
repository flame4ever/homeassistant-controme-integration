"""Weekly schedules of the rooms: edited in the panel, switched by this integration.

The Controme API has no call for the heating programs of the system, so the switching
points live in Home Assistant: one week per climate entity (keyed by its unique ID),
stored per config entry. At the start of every minute the due switching points are
applied, only to rooms the panel may change. Switching points missed while Home
Assistant was not running are not caught up.
"""
from datetime import datetime, time, timedelta
import logging
import re
from typing import Any, Callable

import voluptuous as vol
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .services import validate_temperature

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
# Monday first, like datetime.weekday()
DAYS_PER_WEEK = 7
MAX_POINTS_PER_DAY = 12
_TIME_PATTERN = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")


def validate_time(value: Any) -> str:
    """Return a switching time as "HH:MM" (24 h, leading zeros)."""
    if not isinstance(value, str) or not _TIME_PATTERN.fullmatch(value):
        raise vol.Invalid("time must be HH:MM")
    return value


def validate_point(value: Any) -> dict[str, Any]:
    """Return one switching point {"time", "temperature"}, nothing else."""
    if not isinstance(value, dict) or set(value) != {"time", "temperature"}:
        raise vol.Invalid("a switching point needs exactly time and temperature")
    return {"time": validate_time(value["time"]), "temperature": validate_temperature(value["temperature"])}


def validate_days(value: Any) -> list[list[dict[str, Any]]]:
    """Return the seven days (Monday first), each sorted by time without duplicate times."""
    if not isinstance(value, list) or len(value) != DAYS_PER_WEEK:
        raise vol.Invalid(f"days must be a list of {DAYS_PER_WEEK} days")
    days = []
    for day in value:
        if not isinstance(day, list) or len(day) > MAX_POINTS_PER_DAY:
            raise vol.Invalid(f"a day is a list of at most {MAX_POINTS_PER_DAY} switching points")
        points = sorted((validate_point(point) for point in day), key=lambda point: point["time"])
        times = [point["time"] for point in points]
        if len(set(times)) != len(times):
            raise vol.Invalid("a time may appear only once per day")
        days.append(points)
    return days


def _at(day, point: dict[str, Any], tzinfo) -> datetime:
    hours, minutes = (int(part) for part in point["time"].split(":"))
    return datetime.combine(day, time(hours, minutes), tzinfo=tzinfo)


def due_temperature(schedule: dict[str, Any] | None, now: datetime) -> float | None:
    """Return the temperature of a switching point at this local minute, None if there is none."""
    if not schedule or not schedule.get("enabled"):
        return None
    minute = now.strftime("%H:%M")
    for point in schedule["days"][now.weekday()]:
        if point["time"] == minute:
            return point["temperature"]
    return None


def next_switch(schedule: dict[str, Any] | None, now: datetime) -> tuple[datetime, float] | None:
    """Return time and temperature of the next switching point after now (local), if any."""
    if not schedule or not schedule.get("enabled"):
        return None
    # Eight days, so a single point per week is found again on the same weekday
    for offset in range(DAYS_PER_WEEK + 1):
        day = now.date() + timedelta(days=offset)
        for point in schedule["days"][day.weekday()]:
            at = _at(day, point, now.tzinfo)
            if at > now:
                return at, point["temperature"]
    return None


def is_empty(days: list[list[dict[str, Any]]]) -> bool:
    """Return True if no day has a switching point."""
    return not any(days)


class ScheduleManager:
    """The schedules of one config entry: storage, the rooms and the minute switch."""

    def __init__(self, hass: HomeAssistant, entry_id: str, is_allowed: Callable[[str], bool]) -> None:
        self._hass = hass
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.schedules.{entry_id}")
        # May the panel change this room (entity ID)? Checked again at every switch
        self._is_allowed = is_allowed
        # Unique ID of the climate entity -> {"enabled": bool, "days": [...]}
        self.schedules: dict[str, dict[str, Any]] = {}
        # Unique ID -> climate entity, registered while the entity is in Home Assistant
        self._rooms: dict[str, Any] = {}
        self._unsub_tick: Callable[[], None] | None = None

    @staticmethod
    async def async_remove_stored(hass: HomeAssistant, entry_id: str) -> None:
        """Delete the stored schedules of a config entry that was removed."""
        await Store(hass, STORAGE_VERSION, f"{DOMAIN}.schedules.{entry_id}").async_remove()

    async def async_load(self) -> None:
        """Read the stored schedules, an unreadable room schedule is dropped with a warning."""
        data = await self._store.async_load() or {}
        rooms = data.get("rooms") if isinstance(data, dict) else None
        for unique_id, stored in (rooms or {}).items():
            try:
                self.schedules[unique_id] = {
                    "enabled": bool(stored["enabled"]),
                    "days": validate_days(stored["days"]),
                }
            except (vol.Invalid, KeyError, TypeError) as err:
                _LOGGER.warning("Stored Controme schedule of %s ignored: %s", unique_id, err)

    @callback
    def async_start(self) -> None:
        """Check the switching points at second 0 of every minute."""
        if self._unsub_tick is None:
            self._unsub_tick = async_track_time_change(self._hass, self._async_tick, second=0)

    @callback
    def async_stop(self) -> None:
        """Stop switching (unload of the config entry)."""
        if self._unsub_tick is not None:
            self._unsub_tick()
            self._unsub_tick = None

    @callback
    def async_register_room(self, unique_id: str, entity: Any) -> Callable[[], None]:
        """Register a climate entity, the returned function removes it again."""
        self._rooms[unique_id] = entity

        @callback
        def remove() -> None:
            if self._rooms.get(unique_id) is entity:
                del self._rooms[unique_id]

        return remove

    def may_switch(self, unique_id: str, entity_id: str) -> bool:
        """Return True if the room has an active schedule and the panel may change it."""
        schedule = self.schedules.get(unique_id)
        return bool(schedule and schedule["enabled"]) and self._is_allowed(entity_id)

    def get(self, unique_id: str) -> dict[str, Any] | None:
        """Return the schedule of a room, None if it has none."""
        return self.schedules.get(unique_id)

    def entity_schedules(self) -> dict[str, dict[str, Any]]:
        """Return the schedules of the registered rooms by their current entity ID."""
        return {
            self._rooms[unique_id].entity_id: schedule
            for unique_id, schedule in self.schedules.items()
            if unique_id in self._rooms
        }

    async def async_save_room(self, unique_id: str, enabled: bool, days: list[list[dict[str, Any]]]) -> None:
        """Store the schedule of one room; a schedule without switching points is removed."""
        if is_empty(days):
            self.schedules.pop(unique_id, None)
        else:
            self.schedules[unique_id] = {"enabled": enabled, "days": days}
        await self._store.async_save({"rooms": self.schedules})
        entity = self._rooms.get(unique_id)
        if entity is not None:
            # A switched off or removed schedule no longer sets a remembered value
            if not (self.schedules.get(unique_id) or {}).get("enabled"):
                entity.async_clear_schedule_return()
            entity.async_write_ha_state()

    async def _async_tick(self, now: datetime) -> None:
        """Apply the switching points of this minute, one room after the other."""
        local = dt_util.as_local(now)
        for unique_id, schedule in list(self.schedules.items()):
            temperature = due_temperature(schedule, local)
            if temperature is None:
                continue
            entity = self._rooms.get(unique_id)
            if entity is None:
                _LOGGER.debug("Schedule of %s not applied, the room is not loaded", unique_id)
                continue
            if not self._is_allowed(entity.entity_id):
                _LOGGER.debug("Schedule of %s paused, the panel may not change it", entity.entity_id)
                continue
            try:
                await entity.async_apply_schedule(temperature)
            except HomeAssistantError as err:
                _LOGGER.warning("Schedule of %s could not set %s °C: %s", entity.entity_id, temperature, err)
            except Exception:  # noqa: BLE001 - one room must not stop the others
                _LOGGER.exception("Schedule of %s failed", entity.entity_id)
