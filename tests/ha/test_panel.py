"""The sidebar panel: static path, registration, removal."""
from unittest.mock import AsyncMock, patch

from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.setup import async_setup_component

from custom_components.controme import panel
from custom_components.controme.const import DOMAIN

from .conftest import ENTRY_DATA
from pytest_homeassistant_custom_component.common import MockConfigEntry


async def _http(hass) -> AsyncMock:
    assert await async_setup_component(hass, "http", {})
    return AsyncMock()


async def test_panel_registered_once_with_cache_busting_url(hass):
    static = await _http(hass)
    with patch.object(hass.http, "async_register_static_paths", static):
        await panel.async_setup_panel(hass)
        await panel.async_setup_panel(hass)

    # The static path cannot be removed again, so it is registered only once
    assert static.await_count == 1
    (config,) = static.await_args.args[0]
    assert config.url_path == "/controme_static"
    assert config.path == str(panel.FRONTEND_DIR)
    assert config.cache_headers is True

    registered = hass.data[frontend.DATA_PANELS]["controme-dashboard"]
    assert registered.sidebar_title == "Controme"
    assert registered.sidebar_icon == "mdi:radiator"
    assert registered.require_admin is False
    custom = registered.config["_panel_custom"]
    assert custom["name"] == "controme-panel"
    assert custom["module_url"] == f"/controme_static/controme-panel.js?v={panel._frontend_hash()}"
    assert len(panel._frontend_hash()) == 12


async def test_panel_removed_and_registered_again(hass):
    static = await _http(hass)
    with patch.object(hass.http, "async_register_static_paths", static):
        await panel.async_setup_panel(hass)
        panel.async_remove_panel(hass)
        assert not frontend.async_panel_exists(hass, "controme-dashboard")
        # Removing a panel that is not there does nothing
        panel.async_remove_panel(hass)
        await panel.async_setup_panel(hass)
    assert frontend.async_panel_exists(hass, "controme-dashboard")
    assert static.await_count == 1


async def test_panel_file_missing_only_warns(hass, caplog):
    static = await _http(hass)
    with (
        patch.object(hass.http, "async_register_static_paths", static),
        patch.object(panel, "_frontend_hash", side_effect=FileNotFoundError("gone")),
    ):
        await panel.async_setup_panel(hass)
    assert not frontend.async_panel_exists(hass, "controme-dashboard")
    assert static.await_count == 0
    assert "Controme panel not available" in caplog.text


async def test_panel_follows_the_config_entries(hass, loaded_entry, controme):
    """The panel comes with the first entry and goes with the last one."""
    assert frontend.async_panel_exists(hass, "controme-dashboard")

    controme_2 = type(controme)(controme.mock, controme.reads["temps"]["json"], house="2")
    assert controme_2.house == "2"
    second = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "haus_id": "2"})
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()
    assert frontend.async_panel_exists(hass, "controme-dashboard")

    assert await hass.config_entries.async_unload(second.entry_id)
    await hass.async_block_till_done()
    assert not frontend.async_panel_exists(hass, "controme-dashboard")

    # A reload brings it back
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    assert frontend.async_panel_exists(hass, "controme-dashboard")


async def _set_sidebar(hass, entry, shown: bool) -> None:
    """Store the option like the options flow; the entry reloads afterwards."""
    hass.config_entries.async_update_entry(entry, options={} if shown else {"panel_sidebar": False})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def _sidebar(hass):
    registered = hass.data[frontend.DATA_PANELS]["controme-dashboard"]
    return registered.sidebar_title, registered.sidebar_icon


async def test_panel_without_a_sidebar_entry_stays_reachable(hass, loaded_entry):
    assert _sidebar(hass) == ("Controme", "mdi:radiator")
    await _set_sidebar(hass, loaded_entry, False)
    # Registered at the same address with the same element, only without title and icon
    assert _sidebar(hass) == (None, None)
    registered = hass.data[frontend.DATA_PANELS]["controme-dashboard"]
    assert registered.config["_panel_custom"]["name"] == "controme-panel"
    assert registered.require_admin is False

    await _set_sidebar(hass, loaded_entry, True)
    assert _sidebar(hass) == ("Controme", "mdi:radiator")


async def test_sidebar_entry_of_several_entries(hass, loaded_entry, controme):
    """One panel for all entries: in the sidebar as long as one loaded entry wants it."""
    type(controme)(controme.mock, controme.reads["temps"]["json"], house="2")
    second = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "haus_id": "2"}, options={"panel_sidebar": False})
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    assert _sidebar(hass) == ("Controme", "mdi:radiator")

    # The first entry hides it too
    await _set_sidebar(hass, loaded_entry, False)
    assert _sidebar(hass) == (None, None)
    # One of them shows it again
    await _set_sidebar(hass, second, True)
    assert _sidebar(hass) == ("Controme", "mdi:radiator")

    # The entry that wanted it is unloaded, the other decides alone
    assert await hass.config_entries.async_unload(second.entry_id)
    await hass.async_block_till_done()
    assert _sidebar(hass) == (None, None)
    # An entry that is only not loaded at the moment still counts, a disabled one does not
    assert panel.sidebar_wanted(hass) is True
    await hass.config_entries.async_set_disabled_by(second.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()
    assert panel.sidebar_wanted(hass) is False
    assert panel.sidebar_wanted(hass, without=loaded_entry) is True
