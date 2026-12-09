"""Weekly schedules: validation, storage, the switch at the minute and temporary values."""
import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from homeassistant.core import State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.controme import schedule
from custom_components.controme.climate import ContromeClimate
from custom_components.controme.const import DOMAIN

from .conftest import PASSWORD, ROOM_10, ROOM_11, USER, entity, refresh, room, setup_entry, write_url

CREDENTIALS = {"user": USER, "password": PASSWORD}
EMPTY_WEEK = [[] for _ in range(7)]
TZ = ZoneInfo("Europe/Berlin")
# Monday 06:00 and 22:00, Sunday 08:00
PLAN = {
    "enabled": True,
    "days": [
        [{"time": "06:00", "temperature": 21.0}, {"time": "22:00", "temperature": 18.0}],
        [], [], [], [], [],
        [{"time": "08:00", "temperature": 20.5}],
    ],
}


def _soll(temperature: float, room_id: int = 10) -> tuple[str, dict]:
    return write_url("soll", room_id), {"soll": str(float(temperature)), **CREDENTIALS}


def _attributes(hass, entity_id: str = ROOM_10) -> dict:
    return hass.states.get(entity_id).attributes


def _soon() -> datetime:
    """A full minute that starts in one to two minutes (local time)."""
    return (dt_util.now() + timedelta(minutes=2)).replace(second=0, microsecond=0)


def _week(at: datetime, temperature: float) -> list:
    """A week with one switching point at this time."""
    days = [[] for _ in range(7)]
    days[at.weekday()] = [{"time": at.strftime("%H:%M"), "temperature": temperature}]
    return days


def _stored(entry, rooms: dict) -> dict:
    return {f"controme.schedules.{entry.entry_id}": {"version": 1, "minor_version": 1, "key": "x", "data": {"rooms": rooms}}}


async def _save(hass, entry, entity_id: str, days: list, enabled: bool = True) -> None:
    unique_id = er.async_get(hass).async_get(entity_id).unique_id
    await entry.runtime_data.schedule_manager.async_save_room(unique_id, enabled, schedule.validate_days(days))
    await hass.async_block_till_done()


async def _reach(hass, freezer, at: datetime) -> None:
    """Let this minute begin."""
    freezer.move_to(at)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


# --- validation -----------------------------------------------------------------------

def test_days_are_sorted_and_normalized():
    days = schedule.validate_days(
        [[{"time": "22:00", "temperature": "18"}, {"time": "06:00", "temperature": 21}], *EMPTY_WEEK[1:]]
    )
    assert days == [
        [{"time": "06:00", "temperature": 21.0}, {"time": "22:00", "temperature": 18.0}], *EMPTY_WEEK[1:]
    ]
    full_day = [{"time": f"{hour:02d}:30", "temperature": 20.0} for hour in range(12)]
    assert schedule.validate_days([full_day, *EMPTY_WEEK[1:]])[0] == full_day
    assert schedule.is_empty(EMPTY_WEEK) is True
    assert schedule.is_empty(days) is False


@pytest.mark.parametrize(
    "days",
    [
        [], [[]] * 6, [[]] * 8, "week", None,
        [None, *EMPTY_WEEK[1:]],
        [[{"time": "06:00", "temperature": 21.0}] * 2, *EMPTY_WEEK[1:]],
        [[{"time": "6:00", "temperature": 21.0}], *EMPTY_WEEK[1:]],
        [[{"time": "24:00", "temperature": 21.0}], *EMPTY_WEEK[1:]],
        [[{"time": "06:60", "temperature": 21.0}], *EMPTY_WEEK[1:]],
        [[{"time": "06:00\n", "temperature": 21.0}], *EMPTY_WEEK[1:]],
        [[{"time": 600, "temperature": 21.0}], *EMPTY_WEEK[1:]],
        [[{"time": "06:00", "temperature": 21.3}], *EMPTY_WEEK[1:]],
        [[{"time": "06:00", "temperature": 31}], *EMPTY_WEEK[1:]],
        [[{"time": "06:00", "temperature": True}], *EMPTY_WEEK[1:]],
        [[{"time": "06:00"}], *EMPTY_WEEK[1:]],
        [[{"time": "06:00", "temperature": 21.0, "extra": 1}], *EMPTY_WEEK[1:]],
        [["06:00"], *EMPTY_WEEK[1:]],
        [[{"time": f"{hour:02d}:00", "temperature": 20.0} for hour in range(13)], *EMPTY_WEEK[1:]],
    ],
)
def test_invalid_days(days):
    with pytest.raises(vol.Invalid):
        schedule.validate_days(days)


def test_due_temperature_and_next_switch():
    monday = datetime(2026, 12, 7, 6, 0, tzinfo=TZ)
    assert monday.weekday() == 0
    assert schedule.due_temperature(PLAN, monday) == 21.0
    assert schedule.due_temperature(PLAN, monday.replace(second=59)) == 21.0
    assert schedule.due_temperature(PLAN, monday + timedelta(minutes=1)) is None
    assert schedule.due_temperature(PLAN, monday + timedelta(days=1)) is None
    assert schedule.next_switch(PLAN, monday) == (monday.replace(hour=22), 18.0)
    assert schedule.next_switch(PLAN, monday - timedelta(seconds=1)) == (monday, 21.0)
    # Tuesday to Saturday are empty, the next point is Sunday 08:00
    assert schedule.next_switch(PLAN, monday.replace(hour=23)) == (datetime(2026, 12, 13, 8, 0, tzinfo=TZ), 20.5)
    # A single point a week is found again a week later
    single = {"enabled": True, "days": [[{"time": "06:00", "temperature": 21.0}], *EMPTY_WEEK[1:]]}
    assert schedule.next_switch(single, monday) == (monday + timedelta(days=7), 21.0)

    off = {**PLAN, "enabled": False}
    for nothing in (off, None, {}, {"enabled": True, "days": EMPTY_WEEK}):
        assert schedule.due_temperature(nothing, monday) is None
        assert schedule.next_switch(nothing, monday) is None


# --- the switch -----------------------------------------------------------------------

async def test_switching_point_sets_the_permanent_target(hass, loaded_entry, controme, temps, freezer):
    at = _soon()
    await _save(hass, loaded_entry, ROOM_10, _week(at, 19.5))
    attributes = _attributes(hass)
    assert attributes["schedule_enabled"] is True
    assert attributes["schedule_next"] == at.isoformat()
    assert attributes["schedule_next_temperature"] == 19.5
    assert "schedule_enabled" not in _attributes(hass, ROOM_11)

    room(temps, 10)["solltemperatur"] = 19.5
    await _reach(hass, freezer, at)
    assert controme.posts == [_soll(19.5)]
    attributes = _attributes(hass)
    assert attributes["temperature"] == 19.5
    # The next point is the same one a week later
    assert attributes["schedule_next"] == (at + timedelta(days=7)).isoformat()

    # Later minutes do nothing
    await _reach(hass, freezer, at + timedelta(minutes=1))
    await _reach(hass, freezer, at + timedelta(minutes=2))
    assert controme.posts == [_soll(19.5)]


async def test_switching_points_of_several_rooms(hass, loaded_entry, controme, freezer):
    at = _soon()
    await _save(hass, loaded_entry, ROOM_10, _week(at, 19.5))
    await _save(hass, loaded_entry, ROOM_11, _week(at, 18.0))
    # Not due now, switched off, already the target
    await _save(hass, loaded_entry, "climate.controme_room_6", _week(at + timedelta(minutes=30), 17.0))
    await _save(hass, loaded_entry, "climate.controme_room_7", _week(at, 17.0), enabled=False)
    await _save(hass, loaded_entry, "climate.controme_room_8", _week(at, 22.0))
    assert _attributes(hass, "climate.controme_room_7")["schedule_enabled"] is False
    assert "schedule_next" not in _attributes(hass, "climate.controme_room_7")

    await _reach(hass, freezer, at)
    assert sorted(controme.posts) == sorted([_soll(19.5), _soll(18.0, 11)])


async def test_room_the_panel_may_not_change_is_not_switched(hass, loaded_entry, controme, freezer):
    at = _soon()
    await _save(hass, loaded_entry, ROOM_10, _week(at, 19.5))
    await _save(hass, loaded_entry, ROOM_11, _week(at, 18.0))
    # The choice is checked again at every switch
    hass.config_entries.async_update_entry(
        loaded_entry, options={"panel_write_entities": [er.async_get(hass).async_get(ROOM_11).id]}
    )
    await _reach(hass, freezer, at)
    assert controme.posts == [_soll(18.0, 11)]
    assert _attributes(hass)["temperature"] == 22.0


async def test_room_that_is_not_available_is_not_switched(hass, entry, controme, temps, freezer):
    temps.append({"id": 9, "etagenname": "Dach", "temperatur": 20.0, "solltemperatur": 19.0, "raeume": []})
    await setup_entry(hass, entry)
    at = _soon()
    await _save(hass, entry, ROOM_10, _week(at, 19.5))
    # A floor without rooms has no room ID to write to
    await _save(hass, entry, "climate.controme_room_9", _week(at, 19.5))
    temps[0]["raeume"].pop(0)
    await refresh(hass, entry)
    assert hass.states.get(ROOM_10).state == "unavailable"

    await _reach(hass, freezer, at)
    assert controme.posts == []


async def test_failed_write_is_logged_and_the_other_rooms_go_on(hass, loaded_entry, controme, freezer, caplog):
    at = _soon()
    await _save(hass, loaded_entry, ROOM_10, _week(at, 19.5))
    await _save(hass, loaded_entry, ROOM_11, _week(at, 18.0))
    controme.set_write(status=500)
    await _reach(hass, freezer, at)
    assert len(controme.posts) == 2
    assert f"Schedule of {ROOM_10} could not set 19.5 °C" in caplog.text
    assert f"Schedule of {ROOM_11} could not set 18.0 °C" in caplog.text
    assert _attributes(hass)["temperature"] == 22.0


async def test_unexpected_error_does_not_stop_the_other_rooms(hass, loaded_entry, controme, freezer, caplog):
    at = _soon()
    await _save(hass, loaded_entry, ROOM_10, _week(at, 19.5))
    await _save(hass, loaded_entry, ROOM_11, _week(at, 18.0))
    apply = AsyncMock(side_effect=[RuntimeError("boom"), None])
    with patch.object(ContromeClimate, "async_apply_schedule", apply):
        await _reach(hass, freezer, at)
    assert [call.args for call in apply.await_args_list] == [(19.5,), (18.0,)]
    assert f"Schedule of {ROOM_10} failed" in caplog.text


async def test_unloaded_entry_does_not_switch(hass, loaded_entry, controme, freezer):
    at = _soon()
    await _save(hass, loaded_entry, ROOM_10, _week(at, 19.5))
    manager = loaded_entry.runtime_data.schedule_manager
    # Starting twice does not switch twice
    manager.async_start()
    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    manager.async_stop()
    await _reach(hass, freezer, at)
    assert controme.posts == []


# --- storage --------------------------------------------------------------------------

async def test_stored_schedules_are_loaded(hass, entry, controme, hass_storage, freezer, caplog):
    at = _soon()
    valid = {"enabled": True, "days": _week(at, 19.5)}
    hass_storage.update(_stored(entry, {
        "1_1_10_climate": valid,
        # A room that Controme no longer reports keeps its schedule
        "1_1_999_climate": {"enabled": 1, "days": _week(at, 17.0)},
        # Unreadable entries are dropped, the others stay
        "1_1_11_climate": {"enabled": True, "days": _week(at, 99)},
        "1_2_6_climate": {"days": _week(at, 19.5)},
        "1_2_7_climate": "broken",
    }))
    await setup_entry(hass, entry)
    manager = entry.runtime_data.schedule_manager
    assert manager.schedules == {
        "1_1_10_climate": valid,
        "1_1_999_climate": {"enabled": True, "days": _week(at, 17.0)},
    }
    for dropped in ("1_1_11_climate", "1_2_6_climate", "1_2_7_climate"):
        assert f"Stored Controme schedule of {dropped} ignored" in caplog.text
    assert manager.entity_schedules() == {ROOM_10: valid}
    assert manager.get("1_1_10_climate") == valid
    assert manager.get("1_1_11_climate") is None
    assert manager.may_switch("1_1_10_climate", ROOM_10) is True
    assert manager.may_switch("1_1_11_climate", ROOM_11) is False
    assert _attributes(hass)["schedule_next_temperature"] == 19.5

    await _reach(hass, freezer, at)
    assert controme.posts == [_soll(19.5)]


@pytest.mark.parametrize("data", [None, [], {}, {"rooms": None}, {"rooms": {}}, "text"])
async def test_empty_or_unreadable_storage(hass, entry, controme, hass_storage, data):
    hass_storage.update(_stored(entry, {}))
    hass_storage[f"controme.schedules.{entry.entry_id}"]["data"] = data
    await setup_entry(hass, entry)
    assert entry.runtime_data.schedule_manager.schedules == {}


async def test_schedules_survive_a_reload(hass, loaded_entry, controme, hass_storage):
    at = _soon()
    await _save(hass, loaded_entry, ROOM_10, _week(at, 19.5))
    await _save(hass, loaded_entry, ROOM_11, _week(at, 18.0), enabled=False)
    await _save(hass, loaded_entry, ROOM_11, EMPTY_WEEK)
    assert hass_storage[f"controme.schedules.{loaded_entry.entry_id}"]["data"] == {
        "rooms": {"1_1_10_climate": {"enabled": True, "days": _week(at, 19.5)}}
    }
    assert await hass.config_entries.async_reload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert loaded_entry.runtime_data.schedule_manager.entity_schedules() == {
        ROOM_10: {"enabled": True, "days": _week(at, 19.5)}
    }
    assert _attributes(hass)["schedule_enabled"] is True


# --- switching points during a temporary temperature ----------------------------------

async def _raise(hass, temperature: float = 24.0) -> None:
    await hass.services.async_call(
        DOMAIN, "set_temporary_temperature",
        {"entity_id": ROOM_10, "temperature": temperature, "duration": 60}, blocking=True,
    )


async def _point_during_a_raise(hass, entry, controme, temps, freezer) -> None:
    """A raise to 24 °C runs, the schedule wants 19.5 °C: it becomes the value to return to."""
    at = _soon()
    await _save(hass, entry, ROOM_10, _week(at, 19.5))
    await _raise(hass)
    room(temps, 10)["solltemperatur"] = 24.0
    await _reach(hass, freezer, at)
    attributes = _attributes(hass)
    assert attributes["temperature"] == 24.0
    assert attributes["schedule_return_target"] == 19.5
    assert attributes["raise_previous_target"] == 22.0
    assert len(controme.posts) == 1


async def test_point_during_a_raise_is_set_when_the_raise_ends(hass, loaded_entry, controme, temps, freezer):
    await _point_during_a_raise(hass, loaded_entry, controme, temps, freezer)
    # Controme returned to the value before the raise
    room(temps, 10)["solltemperatur"] = 22.0
    await refresh(hass, loaded_entry)
    assert controme.posts[1:] == [_soll(19.5)]
    attributes = _attributes(hass)
    assert "schedule_return_target" not in attributes
    assert "raise_until" not in attributes


async def test_reset_of_the_raise_returns_to_the_point(hass, loaded_entry, controme, temps, freezer):
    await _point_during_a_raise(hass, loaded_entry, controme, temps, freezer)
    await hass.services.async_call(DOMAIN, "reset_temporary_temperature", {"entity_id": ROOM_10}, blocking=True)
    assert controme.posts[1:] == [_soll(19.5)]
    attributes = _attributes(hass)
    assert attributes["temperature"] == 19.5
    assert "schedule_return_target" not in attributes


async def test_new_target_replaces_the_remembered_point(hass, loaded_entry, controme, temps, freezer):
    await _point_during_a_raise(hass, loaded_entry, controme, temps, freezer)
    room(temps, 10)["solltemperatur"] = 21.0
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": ROOM_10, "temperature": 21.0}, blocking=True
    )
    await refresh(hass, loaded_entry)
    assert controme.posts[1:] == [_soll(21.0)]
    assert "schedule_return_target" not in _attributes(hass)


@pytest.mark.parametrize("change", ["switched-off", "removed", "not-allowed"])
async def test_remembered_point_is_dropped_with_its_schedule(hass, loaded_entry, controme, temps, freezer, change):
    await _point_during_a_raise(hass, loaded_entry, controme, temps, freezer)
    days = loaded_entry.runtime_data.schedule_manager.get("1_1_10_climate")["days"]
    if change == "switched-off":
        await _save(hass, loaded_entry, ROOM_10, days, enabled=False)
        assert "schedule_return_target" not in _attributes(hass)
    elif change == "removed":
        await _save(hass, loaded_entry, ROOM_10, EMPTY_WEEK)
        assert "schedule_return_target" not in _attributes(hass)
    else:
        hass.config_entries.async_update_entry(loaded_entry, options={"panel_write_entities": []})

    room(temps, 10)["solltemperatur"] = 22.0
    await refresh(hass, loaded_entry)
    assert len(controme.posts) == 1
    attributes = _attributes(hass)
    assert attributes["temperature"] == 22.0
    assert "schedule_return_target" not in attributes


async def test_failed_write_of_the_remembered_point_is_tried_again(
    hass, loaded_entry, controme, temps, freezer, caplog
):
    await _point_during_a_raise(hass, loaded_entry, controme, temps, freezer)
    controme.set_write(status=500)
    room(temps, 10)["solltemperatur"] = 22.0
    await refresh(hass, loaded_entry)
    assert len(controme.posts) == 2
    assert _attributes(hass)["schedule_return_target"] == 19.5
    assert caplog.text.count("Schedule value 19.5 °C for room 10 could not be set") == 1

    # With every update, without another warning
    await refresh(hass, loaded_entry)
    assert len(controme.posts) == 3
    assert [record.levelname for record in caplog.records if "could not be set" in record.message] == ["WARNING", "DEBUG"]

    controme.set_write(text="{}")
    await refresh(hass, loaded_entry)
    assert controme.posts[1:] == [_soll(19.5)] * 3
    assert _attributes(hass)["temperature"] == 19.5
    assert "schedule_return_target" not in _attributes(hass)
    room(temps, 10)["solltemperatur"] = 19.5
    await refresh(hass, loaded_entry)
    assert len(controme.posts) == 4


async def test_pending_write_of_the_remembered_point_is_cancelled_on_unload(
    hass, loaded_entry, controme, temps, freezer
):
    await _point_during_a_raise(hass, loaded_entry, controme, temps, freezer)
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow_post(*_args):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    room(temps, 10)["solltemperatur"] = 22.0
    with patch("custom_components.controme.climate.async_post", slow_post):
        await loaded_entry.runtime_data.async_refresh()
        await started.wait()
        assert await hass.config_entries.async_unload(loaded_entry.entry_id)
        await hass.async_block_till_done()
    assert cancelled.is_set()
    assert len(controme.posts) == 1


async def test_point_waits_for_a_temporary_value_reported_by_controme(hass, entry, controme, temps, freezer):
    room(temps, 10).update(is_temporary_mode=True, solltemperatur=25.0, perm_solltemperatur=21.0)
    await setup_entry(hass, entry)
    at = _soon()
    await _save(hass, entry, ROOM_10, _week(at, 19.5))
    await _reach(hass, freezer, at)
    assert controme.posts == []
    assert _attributes(hass)["schedule_return_target"] == 19.5

    room(temps, 10).update(is_temporary_mode=False, solltemperatur=21.0)
    await refresh(hass, entry)
    assert controme.posts == [_soll(19.5)]
    assert "schedule_return_target" not in _attributes(hass)


# --- restart --------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("remembered", "enabled", "posted"),
    [(19.5, True, True), (22.0, True, False), (19.5, False, False), (19.5, None, False)],
    ids=["set-after-restart", "already-the-target", "schedule-off", "no-schedule"],
)
async def test_remembered_point_is_restored(hass, entry, controme, hass_storage, remembered, enabled, posted):
    if enabled is not None:
        hass_storage.update(_stored(entry, {"1_1_10_climate": {"enabled": enabled, "days": PLAN["days"]}}))
    mock_restore_cache_with_extra_data(hass, [(State(ROOM_10, "heat"), {"schedule_return": remembered})])
    await setup_entry(hass, entry)
    assert _attributes(hass)["schedule_return_target"] == remembered

    # The temporary value ended while Home Assistant was off: set with the first update
    await refresh(hass, entry)
    assert controme.posts == ([_soll(19.5)] if posted else [])
    assert "schedule_return_target" not in _attributes(hass)


async def test_remembered_point_is_stored_for_a_restart(hass, loaded_entry, controme, temps, freezer):
    await _point_during_a_raise(hass, loaded_entry, controme, temps, freezer)
    stored = entity(hass, ROOM_10).extra_restore_state_data.as_dict()
    assert stored["schedule_return"] == 19.5
    assert stored["temperature"] == 24.0
    assert stored["previous"] == 22.0
