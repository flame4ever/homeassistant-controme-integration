"""Support for the Controme binary sensors: transmission problem and open valves."""
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import CONF_HAUS_ID, DOMAIN
from .coordinator import ContromeConfigEntry
from .entity import ContromeTransmissionEntity
from .helpers import any_output_active, find_room, iter_rooms

# The binary sensor only reads coordinator data, so updates need no limit
PARALLEL_UPDATES = 0

async def async_setup_entry(hass: HomeAssistant, entry: ContromeConfigEntry, async_add_entities):
    """Set up the Controme binary sensor platform, rooms with outputs that come later are added too."""
    coordinator = entry.runtime_data
    async_add_entities([ContromeTransmissionProblemBinarySensor(coordinator, entry)])
    house_id = entry.data[CONF_HAUS_ID]
    known: set[str] = set()

    @callback
    def _async_add_new_rooms() -> None:
        """Add a "valve open" sensor for every room with outputs in /outs/ that has none yet."""
        registry = er.async_get(hass)
        sensors = []
        for floor_id, room_id, room in iter_rooms(coordinator.data):
            ausgang = room.get("ausgang")
            if not isinstance(ausgang, dict) or not ausgang:
                continue
            unique_id = f"{house_id}_{floor_id}_{room_id}_valve_open"
            # A sensor whose device was deleted is no longer registered and is created again
            if unique_id in known and registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id) is not None:
                continue
            known.add(unique_id)
            sensors.append(ContromeValveOpenBinarySensor(coordinator, entry, floor_id, room_id, room))
        if sensors:
            async_add_entities(sensors)

    _async_add_new_rooms()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_rooms))

class ContromeValveOpenBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """On while at least one output (valve) of the room is above 0.

    Relay systems only switch their outputs on and off, so this says more there than
    a valve position in percent.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "valve_open"
    _attr_device_class = BinarySensorDeviceClass.OPENING

    def __init__(self, coordinator, config_entry, floor_id, room_id, room_data):
        """Initialize the binary sensor on the device of its room."""
        super().__init__(coordinator)
        house_id = config_entry.data[CONF_HAUS_ID]
        self._floor_id = floor_id
        self._room_id = room_id
        room_name = room_data.get("name") or f"Room {room_id}"
        self._attr_unique_id = f"{house_id}_{floor_id}_{room_id}_valve_open"
        self.entity_id = f"binary_sensor.controme_{slugify(room_name)}_valve_open"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{house_id}_{floor_id}_{room_id}")},
            name=room_name,
            manufacturer="Controme",
            model="Room",
            via_device_id=coordinator.hub_device_id,
        )

    @property
    def _active(self) -> bool | None:
        room = find_room(self.coordinator.data, self._floor_id, self._room_id)
        return any_output_active(room.get("ausgang")) if room is not None else None

    @property
    def available(self) -> bool:
        """Return if the coordinator is up and /outs/ reported a numeric value for the room."""
        return super().available and self._active is not None

    @property
    def is_on(self) -> bool | None:
        """Return True if an output of the room is above 0."""
        return self._active

class ContromeTransmissionProblemBinarySensor(ContromeTransmissionEntity, BinarySensorEntity):
    """On if at least one Controme sensor has not transmitted within the threshold."""

    _platform_domain = "binary_sensor"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    # The list changes often and can be long, keep it out of the recorder database
    _unrecorded_attributes = frozenset({"stale_sensors"})

    def __init__(self, coordinator, config_entry):
        """Initialize the binary sensor on the hub device."""
        super().__init__(coordinator, config_entry, "transmission_problem")

    @property
    def is_on(self) -> bool:
        """Return True if at least one sensor is stale."""
        return self._stale_count > 0

    @property
    def extra_state_attributes(self):
        """Return the threshold and the (at most 20) oldest stale sensors."""
        return {
            "threshold_minutes": self._threshold_minutes,
            "stale_sensors": self._stale,
        }
