"""Options flow: the stale sensor threshold and the rooms the panel may change."""
import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.controme.const import DOMAIN

from .conftest import ENTRY_DATA, ROOM_10, ROOM_11, refresh, room, setup_entry

THRESHOLD = "stale_threshold"
ROOMS = "panel_write_entities"
MODE = "set_temperature_mode"
DURATION = "temporary_duration"
RELAY = "relay_outputs"
HIDDEN = "panel_hidden_entities"
HIDDEN_FLOORS = "panel_hidden_floors"
SIDEBAR = "panel_sidebar"
RETURNS = "return_sensors"
# What the form shows if nothing is hidden and no return sensor is chosen
SHOWN = {HIDDEN: [], HIDDEN_FLOORS: [], SIDEBAR: True, RETURNS: []}


def _suggested(result, field: str):
    """The value a field without a default shows."""
    key = next(key for key in result["data_schema"].schema if key == field)
    return (key.description or {}).get("suggested_value")


def _defaults(result) -> dict:
    """The default values of a form, the rooms sorted."""
    # Fields without a default (the duration) are left out
    defaults = {
        str(key): key.default() for key in result["data_schema"].schema
        if key.default is not vol.UNDEFINED
    }
    return {**defaults, ROOMS: sorted(defaults[ROOMS])}


async def _configure(hass, flow_id: str, user_input: dict):
    """Send the form; the update listener reloads the entry afterwards."""
    result = await hass.config_entries.options.async_configure(flow_id, user_input)
    await hass.async_block_till_done()
    return result


def _offered(result) -> list[str]:
    """The rooms the entity selector offers."""
    selector = next(value for key, value in result["data_schema"].schema.items() if key == ROOMS)
    return selector.config["include_entities"]


def _climates(hass) -> list[str]:
    return sorted(hass.states.async_entity_ids("climate"))


def _registry_id(hass, entity_id: str) -> str:
    return er.async_get(hass).async_get(entity_id).id


async def _submit(hass, entry, user_input: dict):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    result = await _configure(hass, result["flow_id"], user_input)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result


async def test_form_defaults(hass, loaded_entry):
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    # Without the option every room is offered and chosen
    assert _defaults(result) == {THRESHOLD: 15, ROOMS: _climates(hass), MODE: "permanent", RELAY: False, **SHOWN}
    assert _suggested(result, DURATION) is None
    assert sorted(_offered(result)) == _climates(hass)
    assert len(_climates(hass)) == 11

    result = await _configure(
        hass, result["flow_id"], {THRESHOLD: 15, ROOMS: _climates(hass)}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_every_room_chosen_stores_no_list(hass, loaded_entry):
    """Without a stored list rooms that Controme reports later are allowed too."""
    coordinator = loaded_entry.runtime_data
    result = await _submit(hass, loaded_entry, {THRESHOLD: 30.0, ROOMS: _climates(hass)})
    assert result["data"] == {THRESHOLD: 30}
    assert loaded_entry.options == {THRESHOLD: 30}
    assert isinstance(loaded_entry.options[THRESHOLD], int)
    # The update listener loaded the entry again, the new threshold is used
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert loaded_entry.runtime_data is not coordinator
    problem = hass.states.get("binary_sensor.controme_transmission_problem")
    assert problem.attributes["threshold_minutes"] == 30


async def test_some_rooms_chosen_are_stored_by_registry_id(hass, loaded_entry):
    result = await _submit(hass, loaded_entry, {THRESHOLD: 15, ROOMS: [ROOM_11, ROOM_10]})
    chosen = [_registry_id(hass, ROOM_10), _registry_id(hass, ROOM_11)]
    assert sorted(result["data"][ROOMS]) == sorted(chosen)
    assert result["data"][THRESHOLD] == 15

    # The form shows the stored choice again, all rooms stay on offer
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert _defaults(result)[ROOMS] == [ROOM_10, ROOM_11]
    assert sorted(_offered(result)) == _climates(hass)
    result = await _configure(
        hass, result["flow_id"], {THRESHOLD: 15, ROOMS: [ROOM_10]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][ROOMS] == [_registry_id(hass, ROOM_10)]


async def test_no_room_chosen_locks_every_room(hass, loaded_entry):
    result = await _submit(hass, loaded_entry, {THRESHOLD: 15, ROOMS: []})
    assert result["data"] == {THRESHOLD: 15, ROOMS: []}

    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert _defaults(result)[ROOMS] == []
    # The field can also be left out
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 15})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {THRESHOLD: 15, ROOMS: []}


async def test_rooms_of_other_integrations_cannot_be_chosen(hass, loaded_entry):
    foreign = er.async_get(hass).async_get_or_create("climate", "other", "x1")
    hass.states.async_set(foreign.entity_id, "heat")
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert foreign.entity_id not in _offered(result)
    with pytest.raises(InvalidData) as invalid:
        await hass.config_entries.options.async_configure(
            result["flow_id"], {THRESHOLD: 15, ROOMS: [ROOM_10, foreign.entity_id]}
        )
    assert "climate.other_x1" not in str(invalid.value.schema_errors).split("must be one of")[1]

    result = await _configure(
        hass, result["flow_id"], {THRESHOLD: 15, ROOMS: [ROOM_10]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][ROOMS] == [_registry_id(hass, ROOM_10)]


async def test_choice_of_an_earlier_version_by_entity_id(hass, entry, controme):
    """Earlier versions stored entity IDs; unknown IDs do not block the form."""
    hass.config_entries.async_update_entry(
        entry, options={THRESHOLD: 2, ROOMS: [ROOM_10, "climate.gone", "sensor.other"]}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    # A stored threshold below the minimum is shown raised to the minimum
    assert _defaults(result) == {THRESHOLD: 5, ROOMS: [ROOM_10], MODE: "permanent", RELAY: False, **SHOWN}
    result = await _configure(
        hass, result["flow_id"], {THRESHOLD: 5, ROOMS: [ROOM_10]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {THRESHOLD: 5, ROOMS: [_registry_id(hass, ROOM_10)]}


async def test_disabled_room_is_not_released_unseen(hass, loaded_entry):
    """A disabled room cannot be chosen, so choosing all others still stores a list."""
    er.async_get(hass).async_update_entity(ROOM_11, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    offered = _offered(result)
    assert ROOM_11 not in offered
    assert len(offered) == 10
    result = await _configure(
        hass, result["flow_id"], {THRESHOLD: 15, ROOMS: offered}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(result["data"][ROOMS]) == 10
    assert _registry_id(hass, ROOM_11) not in result["data"][ROOMS]


@pytest.mark.parametrize(
    ("options", "expected"),
    [({}, {THRESHOLD: 60}), ({ROOMS: ["abc"]}, {THRESHOLD: 60, ROOMS: ["abc"]}), ({ROOMS: []}, {THRESHOLD: 60, ROOMS: []})],
    ids=["no-choice", "stored-choice", "everything-locked"],
)
async def test_without_rooms_the_stored_choice_stays(hass, options, expected):
    """An entry that never loaded has no rooms to choose from."""
    entry = MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA), options=options)
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert _offered(result) == []
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 60})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == expected


@pytest.mark.parametrize("threshold", [4, 1441])
async def test_threshold_limits(hass, loaded_entry, threshold):
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    with pytest.raises(InvalidData) as invalid:
        await hass.config_entries.options.async_configure(result["flow_id"], {THRESHOLD: threshold})
    assert THRESHOLD in invalid.value.schema_errors

    result = await _configure(hass, result["flow_id"], {THRESHOLD: 1440})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {THRESHOLD: 1440}


# --- thermostat and outputs -----------------------------------------------------------

async def test_temporary_mode_duration_and_relay_outputs_are_stored(hass, loaded_entry):
    result = await _submit(hass, loaded_entry, {
        THRESHOLD: 15, ROOMS: _climates(hass), MODE: "temporary", DURATION: 90.0, RELAY: True,
    })
    assert result["data"] == {THRESHOLD: 15, MODE: "temporary", DURATION: 90, RELAY: True}
    assert isinstance(result["data"][DURATION], int)

    # The form shows the stored values again
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    defaults = _defaults(result)
    assert (defaults[MODE], defaults[RELAY]) == ("temporary", True)
    assert _suggested(result, DURATION) == 90

    # Emptied duration: Controme uses its default duration
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 15, ROOMS: _climates(hass), MODE: "temporary", RELAY: False})
    assert result["data"] == {THRESHOLD: 15, MODE: "temporary"}


async def test_defaults_of_the_new_options_are_not_stored(hass, loaded_entry):
    """Permanent and no relays are the defaults; a duration without "temporary" is dropped."""
    result = await _submit(hass, loaded_entry, {
        THRESHOLD: 15, ROOMS: _climates(hass), MODE: "permanent", DURATION: 90, RELAY: False,
    })
    assert result["data"] == {THRESHOLD: 15}
    # The new fields can be left out, e.g. by a script written for an older version
    result = await _submit(hass, loaded_entry, {THRESHOLD: 15, ROOMS: _climates(hass)})
    assert result["data"] == {THRESHOLD: 15}


@pytest.mark.parametrize("user_input", [{MODE: "eco"}, {DURATION: 0}, {DURATION: 1441}])
async def test_invalid_thermostat_options_are_refused(hass, loaded_entry, user_input):
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    with pytest.raises(InvalidData):
        await _configure(hass, result["flow_id"], {THRESHOLD: 15, MODE: "temporary", **user_input})


# --- hidden rooms and floors, sidebar -------------------------------------------------

def _floor_options(result) -> list[dict]:
    selector = next(value for key, value in result["data_schema"].schema.items() if key == HIDDEN_FLOORS)
    return selector.config["options"]


async def test_hidden_rooms_floors_and_sidebar_are_stored(hass, loaded_entry):
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    # The floors of Controme in its order, the IDs as text
    assert _floor_options(result) == [
        {"value": str(number), "label": f"Floor {number}"} for number in range(1, 6)
    ]
    result = await _configure(hass, result["flow_id"], {
        THRESHOLD: 15, ROOMS: _climates(hass), HIDDEN: [ROOM_11], HIDDEN_FLOORS: ["3"], SIDEBAR: False,
    })
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        THRESHOLD: 15, HIDDEN: [_registry_id(hass, ROOM_11)], HIDDEN_FLOORS: ["3"], SIDEBAR: False,
    }

    # The form shows the stored values again, the rooms by entity ID
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    defaults = _defaults(result)
    assert (defaults[HIDDEN], defaults[HIDDEN_FLOORS], defaults[SIDEBAR]) == ([ROOM_11], ["3"], False)

    # Nothing hidden and the sidebar entry shown are the defaults and not stored
    result = await _configure(hass, result["flow_id"], {
        THRESHOLD: 15, ROOMS: _climates(hass), HIDDEN: [], HIDDEN_FLOORS: [], SIDEBAR: True,
    })
    assert result["data"] == {THRESHOLD: 15}


async def test_hiding_does_not_change_the_allowlist(hass, loaded_entry):
    result = await _submit(hass, loaded_entry, {THRESHOLD: 15, ROOMS: [ROOM_10], HIDDEN: [ROOM_10, ROOM_11]})
    assert result["data"] == {
        THRESHOLD: 15,
        ROOMS: [_registry_id(hass, ROOM_10)],
        HIDDEN: [_registry_id(hass, ROOM_10), _registry_id(hass, ROOM_11)],
    }


async def test_disabled_room_stays_hidden(hass, loaded_entry):
    """A disabled room cannot be chosen; it is not shown again once it is enabled."""
    await _submit(hass, loaded_entry, {THRESHOLD: 15, ROOMS: _climates(hass), HIDDEN: [ROOM_10, ROOM_11]})
    er.async_get(hass).async_update_entity(ROOM_11, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert _defaults(result)[HIDDEN] == [ROOM_10]
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 15, HIDDEN: []})
    assert result["data"][HIDDEN] == [_registry_id(hass, ROOM_11)]


async def test_only_rooms_of_this_entry_can_be_hidden(hass, loaded_entry):
    er.async_get(hass).async_get_or_create("climate", "other", "x1")
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    selector = next(value for key, value in result["data_schema"].schema.items() if key == HIDDEN)
    assert sorted(selector.config["include_entities"]) == _climates(hass)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {THRESHOLD: 15, HIDDEN: ["climate.other_x1"]}
        )
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {THRESHOLD: 15, HIDDEN_FLOORS: ["99"]}
        )


async def test_without_data_the_hidden_choice_stays(hass):
    """An entry that never loaded offers no floors; what is stored is kept."""
    options = {HIDDEN: ["abc"], HIDDEN_FLOORS: ["3"], SIDEBAR: False}
    entry = MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA), options=options)
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert HIDDEN_FLOORS not in result["data_schema"].schema
    assert _defaults(result)[SIDEBAR] is False
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 60, SIDEBAR: False})
    assert result["data"] == {THRESHOLD: 60, **options}


async def test_floor_without_a_name_is_offered_by_its_id(hass, entry, controme):
    temps = [{**floor, "etagenname": ""} if floor["id"] == 2 else floor for floor in controme.reads["temps"]["json"]]
    controme.set("temps", json=[*temps, "no floor", {"etagenname": "No ID"}])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert [option["label"] for option in _floor_options(result)] == ["Floor 1", "2", "Floor 3", "Floor 4", "Floor 5"]


# --- return sensors -------------------------------------------------------------------

SENSOR_2 = "28_00_00_00_00_00_00_02"
SENSOR_3 = "28_00_00_00_00_00_00_03"
SENSOR_5 = "28_00_00_00_00_00_00_05"


def _return_options(result) -> dict:
    """The sensors the form offers as {ID: label}."""
    selector = next(value for key, value in result["data_schema"].schema.items() if key == RETURNS)
    return {option["value"]: option["label"] for option in selector.config["options"]}


async def test_return_sensors_on_offer(hass, entry, controme, temps):
    room(temps, 10)["sensoren"][1]["beschreibung"] = "Rücklauf Room 10"
    room(temps, 10)["sensoren"][2]["beschreibung"] = "LuftFeuchte Room 10"
    room(temps, 11)["sensoren"][2]["beschreibung"] = None
    temps.append({"id": 9, "etagenname": "Dach", "temperatur": 20.0, "sensoren": [
        {"name": "28_99", "beschreibung": "Estrich", "wert": 25.0}]})
    await setup_entry(hass, entry)
    offered = _return_options(await hass.config_entries.options.async_init(entry.entry_id))
    assert offered[SENSOR_5] == f"Floor 1 / Room 11: Sensor 5 Room 11 ({SENSOR_5})"
    assert offered["28_00_00_00_00_00_00_06"] == "Floor 1 / Room 11: 28_00_00_00_00_00_00_06"
    assert offered["28_99"] == "Dach: Estrich (28_99)"
    # Neither the room temperature sensors nor recognized return sensors nor humidity sensors
    assert not {"28_00_00_00_00_00_00_01", SENSOR_2, SENSOR_3, "28_00_00_00_00_00_00_04"} & set(offered)


async def test_return_sensors_are_stored_and_deselected(hass, loaded_entry):
    entity_id = "sensor.controme_room_11_return"
    assert hass.states.get(entity_id) is None
    result = await _submit(hass, loaded_entry, {THRESHOLD: 15, ROOMS: _climates(hass), RETURNS: [SENSOR_5]})
    assert result["data"] == {THRESHOLD: 15, RETURNS: [SENSOR_5]}
    # Saving reloads the entry, the entity is there
    assert hass.states.get(entity_id).state == "34.31"

    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert _defaults(result)[RETURNS] == [SENSOR_5]
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 15, ROOMS: _climates(hass), RETURNS: []})
    assert result["data"] == {THRESHOLD: 15}
    assert hass.states.get(entity_id).state == "unavailable"


async def test_chosen_return_sensor_that_is_not_reported_stays(hass, loaded_entry, temps):
    await _submit(hass, loaded_entry, {THRESHOLD: 15, ROOMS: _climates(hass), RETURNS: [SENSOR_5]})
    del room(temps, 11)["sensoren"][1]
    await refresh(hass, loaded_entry)
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert _defaults(result)[RETURNS] == [SENSOR_5]
    assert _return_options(result)[SENSOR_5] == SENSOR_5
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 20, ROOMS: _climates(hass), RETURNS: [SENSOR_5]})
    assert result["data"] == {THRESHOLD: 20, RETURNS: [SENSOR_5]}
    # It can be deselected too
    result = await _submit(hass, loaded_entry, {THRESHOLD: 20, ROOMS: _climates(hass), RETURNS: []})
    assert result["data"] == {THRESHOLD: 20}


async def test_chosen_humidity_sensor_can_be_deselected(hass, entry, controme, temps):
    """A humidity sensor is not offered, but one that is stored stays visible."""
    room(temps, 10)["sensoren"][2]["beschreibung"] = "LuftFeuchte Room 10"
    hass.config_entries.async_update_entry(entry, options={RETURNS: [SENSOR_3]})
    await setup_entry(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert _defaults(result)[RETURNS] == [SENSOR_3]
    assert _return_options(result)[SENSOR_3] == f"Floor 1 / Room 10: LuftFeuchte Room 10 ({SENSOR_3})"
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 15, ROOMS: _climates(hass), RETURNS: []})
    assert result["data"] == {THRESHOLD: 15}
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert SENSOR_3 not in _return_options(result)


async def test_chosen_return_sensor_that_is_recognized_now_stays(hass, entry, controme, temps):
    """It is no longer offered, but still a return sensor if its description changes back."""
    room(temps, 11)["sensoren"][1]["beschreibung"] = "Rücklauf Room 11"
    hass.config_entries.async_update_entry(entry, options={RETURNS: [SENSOR_5]})
    await setup_entry(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert SENSOR_5 not in _return_options(result)
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 15, ROOMS: _climates(hass), RETURNS: [SENSOR_2]})
    assert result["data"] == {THRESHOLD: 15, RETURNS: [SENSOR_2, SENSOR_5]}


async def test_without_data_the_chosen_return_sensors_stay(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA), options={RETURNS: [SENSOR_5]})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert RETURNS not in result["data_schema"].schema
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 60})
    assert result["data"] == {THRESHOLD: 60, RETURNS: [SENSOR_5]}


async def test_malformed_sensors_do_not_break_the_form(hass, entry, controme, temps):
    room(temps, 11)["sensoren"] += [
        None, "text", {}, {"name": None}, {"name": {"a": 1}}, {"name": " "}, {"name": 5},
        {"name": "28_91", "beschreibung": {"a": 1}, "wert": {"b": 2}, "raumtemperatursensor": {}},
    ]
    room(temps, 6)["sensoren"] = "text"
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    result = await hass.config_entries.options.async_init(entry.entry_id)
    offered = _return_options(result)
    assert offered["28_91"] == "Floor 1 / Room 11: 28_91"
    assert {name for name, label in offered.items() if "Room 11" in label} == {
        SENSOR_5, "28_00_00_00_00_00_00_06", "28_91"}
    result = await _configure(hass, result["flow_id"], {THRESHOLD: 15, ROOMS: _climates(hass), RETURNS: ["28_91"]})
    assert result["data"] == {THRESHOLD: 15, RETURNS: ["28_91"]}
    assert entry.state is ConfigEntryState.LOADED
    state = hass.states.get("sensor.controme_room_11_return")
    assert state.state == "unavailable"
