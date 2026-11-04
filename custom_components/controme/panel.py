"""Registration of the Controme dashboard panel in the Home Assistant sidebar."""
import hashlib
import logging
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

PANEL_URL_PATH = "controme-dashboard"
PANEL_ELEMENT = "controme-panel"
PANEL_TITLE = "Controme"
PANEL_ICON = "mdi:radiator"
STATIC_URL = "/controme_static"
FRONTEND_DIR = Path(__file__).parent / "frontend"
FRONTEND_FILE = FRONTEND_DIR / "controme-panel.js"
# Static paths cannot be removed again, so they are only registered once per HA run
DATA_STATIC_REGISTERED = f"{DOMAIN}_panel_static_registered"


def _frontend_hash() -> str:
    """Return a short hash of the panel file for cache busting (blocking file access)."""
    return hashlib.sha256(FRONTEND_FILE.read_bytes()).hexdigest()[:12]


async def async_setup_panel(hass: HomeAssistant) -> None:
    """Register the static path once and the panel if it is not there (first entry, reload)."""
    try:
        version = await hass.async_add_executor_job(_frontend_hash)
    except OSError as err:
        # The panel is optional, the entities keep working without it
        _LOGGER.warning("Controme panel not available, cannot read its file: %s", err)
        return

    if not hass.data.get(DATA_STATIC_REGISTERED):
        # Set first, so a second entry that is set up at the same time does not register it again
        hass.data[DATA_STATIC_REGISTERED] = True
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(FRONTEND_DIR), cache_headers=True)]
        )

    if frontend.async_panel_exists(hass, PANEL_URL_PATH):
        return
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_ELEMENT,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=f"{STATIC_URL}/{FRONTEND_FILE.name}?v={version}",
        require_admin=False,
    )


def async_remove_panel(hass: HomeAssistant) -> None:
    """Remove the panel from the sidebar, the static path stays registered."""
    if frontend.async_panel_exists(hass, PANEL_URL_PATH):
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
