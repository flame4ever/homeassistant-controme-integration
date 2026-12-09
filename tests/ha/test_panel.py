"""The sidebar panel: static path, registration, removal."""
from unittest.mock import AsyncMock, patch

from homeassistant.components import frontend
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
