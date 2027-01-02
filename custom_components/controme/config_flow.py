"""Config flow for Controme integration."""
import ipaddress
import logging
import socket
from collections.abc import Mapping
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit
import voluptuous as vol
import aiohttp
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from .api import CredentialCheck, async_check_credentials
from .const import (
    DOMAIN,
    CONF_API_URL,
    CONF_HAUS_ID,
    CONF_USER,
    CONF_PASSWORD,
    DEFAULT_HAUS_ID,
    CONF_STALE_THRESHOLD,
    CONF_PANEL_HIDDEN_ENTITIES,
    CONF_PANEL_HIDDEN_FLOORS,
    CONF_PANEL_SIDEBAR,
    CONF_PANEL_WRITE_ENTITIES,
    CONF_RELAY_OUTPUTS,
    CONF_SET_TEMPERATURE_MODE,
    CONF_TEMPORARY_DURATION,
    SET_TEMPERATURE_PERMANENT,
    SET_TEMPERATURE_TEMPORARY,
    MIN_DURATION,
    MAX_DURATION,
    MIN_STALE_THRESHOLD,
    MAX_STALE_THRESHOLD,
)
from .entity import stale_threshold_minutes
from .helpers import scan_network, test_controme_host

_LOGGER = logging.getLogger(__name__)
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10)

# Schema for the initial choice step, option labels come from the translations
STEP_INIT_DATA_SCHEMA = vol.Schema({
    vol.Required("discovery_method"): SelectSelector(
        SelectSelectorConfig(
            options=["auto", "manual"],
            translation_key="discovery_method",
            mode=SelectSelectorMode.LIST,
        )
    ),
})

# The password is shown masked
PASSWORD_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)

# Schema for credential entry of a single discovered system
STEP_CREDENTIALS_DATA_SCHEMA = vol.Schema({
    vol.Required(CONF_USER): str,
    vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    vol.Required(CONF_HAUS_ID, default=DEFAULT_HAUS_ID): str,
})

# Schema for manual entry
STEP_USER_DATA_SCHEMA = vol.Schema({
    vol.Required(CONF_API_URL): str,
    vol.Required(CONF_USER): str,
    vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    vol.Required(CONF_HAUS_ID, default=DEFAULT_HAUS_ID): str,
})

# New credentials for an existing entry
STEP_REAUTH_DATA_SCHEMA = vol.Schema({
    vol.Required(CONF_USER): str,
    vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
})

# New address and credentials for an existing entry, the house ID is part of all entity IDs
STEP_RECONFIGURE_DATA_SCHEMA = vol.Schema({
    vol.Required(CONF_API_URL): str,
    vol.Required(CONF_USER): str,
    vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
})

def normalize_base_url(value: str) -> str:
    """Return the base URL with a scheme (http:// if missing) and without a trailing slash."""
    base_url = value.strip()
    if not base_url.startswith(("http://", "https://")):
        base_url = f"http://{base_url}"
    return base_url.rstrip('/')

def replace_host(base_url: str, host: str) -> str:
    """Return the base URL with another host, keeping the scheme, the port and the path."""
    parts = urlsplit(base_url)
    netloc = f"{host}:{parts.port}" if parts.port else host
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))

def is_ip_address(host: str) -> bool:
    """Return True if the host is an IP address and not a name."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True

def normalize_haus_id(value: Any) -> Optional[str]:
    """Return the house ID without leading zeros ("01" -> "1"), or None if it is not only digits."""
    haus_id = str(value).strip()
    # isdigit() alone also accepts e.g. superscripts, which int() rejects
    if not haus_id.isascii() or not haus_id.isdigit():
        return None
    return str(int(haus_id))

class ContromeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Controme."""

    VERSION = 1

    def __init__(self):
        """Initialize the config flow."""
        self._discovered_systems = []
        self._scan_already_run = False
        # The step and its input while the menu for refused credentials is shown
        self._refused_step = ""
        self._refused_input: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "ContromeOptionsFlow":
        """Return the options flow for the stale sensor threshold and the panel allowlist."""
        return ContromeOptionsFlow()

    async def async_step_user(self, user_input: Optional[dict[str, Any]] = None) -> ConfigFlowResult:
        """Handle the initial step."""
        if user_input is None:
            # Reset scan flag when starting a new flow
            self._scan_already_run = False
            # New initial step - ask for discovery method
            return self.async_show_form(
                step_id="user",
                data_schema=STEP_INIT_DATA_SCHEMA,
            )

        # User has made a choice on discovery method
        if user_input["discovery_method"] == "auto":
            # User chose automatic discovery, run it directly
            return await self.async_step_auto_discovery()

        # User chose manual entry
        return await self.async_step_manual_entry()

    async def async_step_auto_discovery(self, user_input: Optional[dict[str, Any]] = None) -> ConfigFlowResult:
        """Handle automatic discovery of Controme systems."""
        # Check if we've already run a scan in this flow
        if self._scan_already_run:
            _LOGGER.warning("Scan already run, using cached results")
            # Use cached results instead of running another scan
            return self._show_form_after_scan()
        
        # Mark that we're running a scan
        self._scan_already_run = True
        
        # Run the scan directly instead of using a progress task
        await self._async_scan_systems()
        
        # Show the appropriate form based on scan results
        return self._show_form_after_scan()

    def _show_form_after_scan(self) -> ConfigFlowResult:
        """Show the appropriate form based on scan results."""
        if self._discovered_systems:
            # If we found exactly one system, go directly to credentials entry
            if len(self._discovered_systems) == 1:
                return self._show_step_form("credentials")
            # If we found multiple systems, show selection screen
            return self._show_step_form("select_system")

        # No systems found, fall back to manual entry
        _LOGGER.warning("No Controme systems found during scan. Falling back to manual entry.")
        return self._show_step_form("manual_entry", {"base": "no_systems_found"})

    def _show_step_form(
        self,
        step_id: str,
        errors: Optional[dict[str, str]] = None,
        user_input: Optional[dict[str, Any]] = None,
    ) -> ConfigFlowResult:
        """Show the form of the given step, optionally with errors and the values entered before."""
        # After an error the form keeps what was typed, except the password
        entered = {key: value for key, value in (user_input or {}).items() if key != CONF_PASSWORD}

        def with_entered(schema: vol.Schema) -> vol.Schema:
            return self.add_suggested_values_to_schema(schema, entered) if entered else schema

        if step_id == "credentials":
            return self.async_show_form(
                step_id="credentials",
                description_placeholders={
                    "system": self._discovered_systems[0]["title"]
                },
                data_schema=with_entered(STEP_CREDENTIALS_DATA_SCHEMA),
                errors=errors
            )
        if step_id == "select_system":
            return self.async_show_form(
                step_id="select_system",
                description_placeholders={
                    "count": str(len(self._discovered_systems))
                },
                data_schema=with_entered(vol.Schema({
                    vol.Required(CONF_API_URL): vol.In({
                        system["url"]: system["title"]
                        for system in self._discovered_systems
                    }),
                    vol.Required(CONF_USER): str,
                    vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                    vol.Required(CONF_HAUS_ID, default=DEFAULT_HAUS_ID): str,
                })),
                errors=errors
            )
        # Manual entry
        return self.async_show_form(
            step_id="manual_entry",
            data_schema=with_entered(STEP_USER_DATA_SCHEMA),
            errors=errors
        )

    async def _async_scan_systems(self) -> None:
        """Perform the actual network scan."""
        try:
            _LOGGER.info("Starting network scan for Controme systems...")
            # Clear any previous results
            self._discovered_systems = []
            # Run the scan
            self._discovered_systems = await scan_network()
            _LOGGER.info("Network scan complete. Found %d systems", len(self._discovered_systems))
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as err:
            _LOGGER.error("Error scanning network: %s", err)
            self._discovered_systems = []

    async def async_step_credentials(self, user_input: Optional[dict[str, Any]] = None) -> ConfigFlowResult:
        """Handle credential entry for a discovered system."""
        if user_input is None:
            # Show the credentials form
            return self._show_step_form("credentials")

        # User has provided credentials
        system = self._discovered_systems[0]
        user_input[CONF_API_URL] = system["url"]

        # Test the connection and the credentials
        return await self._process_user_input(user_input, "credentials")

    async def async_step_manual_entry(self, user_input: Optional[dict[str, Any]] = None) -> ConfigFlowResult:
        """Handle manual entry of Controme system details."""
        if user_input is None:
            # Show the manual entry form directly
            return self._show_step_form("manual_entry")

        # User has provided manual details
        return await self._process_user_input(user_input, "manual_entry")

    async def _process_user_input(
        self, user_input: dict[str, Any], step_id: str
    ) -> ConfigFlowResult:
        """Check the user input of the given step and show it again on errors."""
        haus_id = normalize_haus_id(user_input.get(CONF_HAUS_ID, DEFAULT_HAUS_ID))
        if haus_id is None:
            # Only digits are allowed, show the calling step again
            return self._show_step_form(step_id, {CONF_HAUS_ID: "invalid_haus_id"}, user_input)
        base_url = normalize_base_url(user_input[CONF_API_URL])
        self._abort_if_already_configured(base_url, haus_id)

        error = await self._async_check_connection(base_url, haus_id, user_input)
        if error == "invalid_auth":
            return self._show_refused_menu(step_id, user_input)
        if error is not None:
            # Show the calling step again with the error
            return self._show_step_form(step_id, {"base": error}, user_input)
        return self._create_entry(user_input)

    def _abort_if_already_configured(self, base_url: str, haus_id: str) -> None:
        """Prevent setting up the same house of a Controme system twice."""
        self._async_abort_entries_match({CONF_API_URL: base_url, CONF_HAUS_ID: haus_id})
        # Entries of earlier versions may differ in case, a trailing slash or leading zeros
        if any(self._is_same_system(entry, base_url, haus_id) for entry in self._async_current_entries()):
            raise AbortFlow("already_configured")

    def _create_entry(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Create the entry from checked input."""
        return self.async_create_entry(
            title=f"Controme ({user_input[CONF_API_URL]})",
            data={
                CONF_API_URL: normalize_base_url(user_input[CONF_API_URL]),
                CONF_USER: user_input[CONF_USER],
                CONF_PASSWORD: user_input[CONF_PASSWORD],
                CONF_HAUS_ID: normalize_haus_id(user_input.get(CONF_HAUS_ID, DEFAULT_HAUS_ID)),
            }
        )

    def _show_refused_menu(self, step_id: str, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Let the user correct refused credentials of the given step or go on with them."""
        self._refused_step = step_id
        self._refused_input = user_input
        return self.async_show_menu(
            step_id="credentials_refused",
            menu_options=["correct_credentials", "continue_anyway"],
        )

    async def async_step_credentials_refused(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the menu again, e.g. after the browser was reloaded."""
        return self._show_refused_menu(self._refused_step, self._refused_input)

    async def async_step_correct_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the form again, filled with everything but the password."""
        errors = {"base": "invalid_auth"}
        if self._refused_step == "reauth_confirm":
            return self._show_reauth_form(errors, self._refused_input)
        if self._refused_step == "reconfigure":
            return self._show_reconfigure_form(errors, self._refused_input)
        return self._show_step_form(self._refused_step, errors, self._refused_input)

    async def async_step_continue_anyway(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the refused credentials without asking Controme again: reading works without them."""
        refused = self._refused_input
        if self._refused_step == "reauth_confirm":
            return self._save_reauth(refused)
        if self._refused_step == "reconfigure":
            return self._save_reconfigure(refused)
        # Another flow may have set up this system while the menu was shown
        self._abort_if_already_configured(
            normalize_base_url(refused[CONF_API_URL]),
            normalize_haus_id(refused.get(CONF_HAUS_ID, DEFAULT_HAUS_ID)),
        )
        return self._create_entry(refused)

    @staticmethod
    def _is_same_system(entry: ConfigEntry, base_url: str, haus_id: str) -> bool:
        """Return True if the entry is this house of this Controme system."""
        stored_haus_id = str(entry.data.get(CONF_HAUS_ID, DEFAULT_HAUS_ID))
        return (
            entry.data.get(CONF_API_URL, "").rstrip('/').lower() == base_url.lower()
            and (normalize_haus_id(stored_haus_id) or stored_haus_id) == haus_id
        )

    async def _async_check_connection(
        self, base_url: str, haus_id: str, user_input: dict[str, Any]
    ) -> str | None:
        """Return the error of the input (invalid_auth: refused credentials), or None to save it.

        The read API needs no login, so the credentials are checked with a request of their
        own. If that gives no clear answer the input is saved: a write that Controme refuses
        later starts the reauthentication.
        """
        floors = await self._async_read_floors(base_url, haus_id)
        if floors is None:
            return "cannot_connect"
        result = await async_check_credentials(
            self.hass, base_url, haus_id, user_input[CONF_USER], user_input[CONF_PASSWORD], floors
        )
        return "invalid_auth" if result is CredentialCheck.INVALID else None

    async def _async_read_floors(self, base_url: str, haus_id: str) -> list[Any] | None:
        """Return the floors the read API of this house answers with, or None on errors."""
        session = async_get_clientsession(self.hass)
        url = f"{base_url}/get/json/v1/{haus_id}/temps/"
        try:
            async with session.get(url, timeout=REQUEST_TIMEOUT) as response:
                if response.status != 200:
                    return None
                floors = await response.json(content_type=None)
                return floors if isinstance(floors, list) else None
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.error("Error testing connection: %s", err)
            return None

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """Handle a Controme mini server that Home Assistant saw in the network.

        A system that is already set up is not offered again; if it has a new address,
        the address of its entry is updated. The unique ID is the hardware address.
        """
        host = discovery_info.ip
        mac = format_mac(discovery_info.macaddress)
        entries = self._async_current_entries()
        await self.async_set_unique_id(mac)
        known = next((entry for entry in entries if entry.unique_id == mac), None)
        if known is not None:
            # An ignored discovery has no data. An entry set up by name keeps its name
            known_host = urlsplit(known.data.get(CONF_API_URL, "")).hostname
            if known_host and is_ip_address(known_host):
                self._abort_if_unique_id_configured(
                    updates={CONF_API_URL: replace_host(known.data[CONF_API_URL], host)}
                )
            self._abort_if_unique_id_configured()

        # Entries set up by hand have no unique ID yet, they are found by their address
        same_address = []
        same_name = False
        for entry in entries:
            entry_host = (urlsplit(entry.data.get(CONF_API_URL, "")).hostname or "").lower()
            if not entry_host:
                continue
            if entry_host == host:
                same_address.append(entry)
            elif not is_ip_address(entry_host) and (
                entry_host.split(".")[0] == discovery_info.hostname.lower()
                or await self._async_resolves_to(entry_host, host)
            ):
                same_name = True
        if same_address or same_name:
            # Only an entry set up with this very address takes the hardware address, and with
            # several houses on one system only one entry can carry it
            if len(same_address) == 1 and not same_name and same_address[0].unique_id is None:
                self.hass.config_entries.async_update_entry(same_address[0], unique_id=mac)
            return self.async_abort(reason="already_configured")

        # The login page tells a Controme system apart, whatever its house ID is
        if await test_controme_host(async_get_clientsession(self.hass), host) is None:
            return self.async_abort(reason="cannot_connect")
        self._discovered_systems = [{"url": host, "title": f"Controme ({host})"}]
        self.context["title_placeholders"] = {"name": f"Controme ({host})"}
        return self._show_step_form("credentials")

    async def _async_resolves_to(self, name: str, address: str) -> bool:
        """Return True if the host name resolves to this address."""
        try:
            return await self.hass.async_add_executor_job(socket.gethostbyname, name) == address
        except OSError:
            return False

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Ask for new credentials after Controme refused a write."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: Optional[dict[str, Any]] = None) -> ConfigFlowResult:
        """Store new credentials after checking them."""
        if user_input is None:
            return self._show_reauth_form()
        entry = self._get_reauth_entry()
        error = await self._async_check_connection(
            entry.data[CONF_API_URL], entry.data[CONF_HAUS_ID], user_input
        )
        if error == "invalid_auth":
            return self._show_refused_menu("reauth_confirm", user_input)
        if error is not None:
            return self._show_reauth_form({"base": error}, user_input)
        return self._save_reauth(user_input)

    def _show_reauth_form(
        self, errors: dict[str, str] | None = None, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the form for new credentials, filled with the user name."""
        entry = self._get_reauth_entry()
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                STEP_REAUTH_DATA_SCHEMA, {CONF_USER: (user_input or entry.data).get(CONF_USER)}
            ),
            description_placeholders={"system": entry.title},
            errors=errors or {},
        )

    def _save_reauth(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Store the new credentials in the entry."""
        return self.async_update_reload_and_abort(
            self._get_reauth_entry(),
            data_updates={
                CONF_USER: user_input[CONF_USER],
                CONF_PASSWORD: user_input[CONF_PASSWORD],
            },
        )

    async def async_step_reconfigure(self, user_input: Optional[dict[str, Any]] = None) -> ConfigFlowResult:
        """Change the address or the credentials of an existing entry."""
        if user_input is None:
            return self._show_reconfigure_form()
        base_url = normalize_base_url(user_input[CONF_API_URL])
        self._abort_if_other_entry_matches(base_url)
        error = await self._async_check_connection(
            base_url, self._get_reconfigure_entry().data[CONF_HAUS_ID], user_input
        )
        if error == "invalid_auth":
            return self._show_refused_menu("reconfigure", user_input)
        if error is not None:
            return self._show_reconfigure_form({"base": error}, user_input)
        return self._save_reconfigure(user_input)

    def _show_reconfigure_form(
        self, errors: dict[str, str] | None = None, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the form for the connection, filled with everything but the password."""
        suggested = user_input or self._get_reconfigure_entry().data
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                STEP_RECONFIGURE_DATA_SCHEMA,
                {CONF_API_URL: suggested.get(CONF_API_URL), CONF_USER: suggested.get(CONF_USER)},
            ),
            errors=errors or {},
        )

    def _abort_if_other_entry_matches(self, base_url: str) -> None:
        """Abort if another entry is the house of the reconfigured entry at this address."""
        entry = self._get_reconfigure_entry()
        haus_id = entry.data[CONF_HAUS_ID]
        same_house = normalize_haus_id(haus_id) or haus_id
        if any(
            other.entry_id != entry.entry_id and self._is_same_system(other, base_url, same_house)
            for other in self._async_current_entries()
        ):
            raise AbortFlow("already_configured")

    def _save_reconfigure(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        """Store the new connection in the entry."""
        entry = self._get_reconfigure_entry()
        base_url = normalize_base_url(user_input[CONF_API_URL])
        # Another flow may have set up this system while the menu was shown
        self._abort_if_other_entry_matches(base_url)
        moved = urlsplit(base_url).hostname != urlsplit(entry.data[CONF_API_URL]).hostname
        return self.async_update_reload_and_abort(
            entry,
            # Another host may be another server: its hardware address is learned again
            unique_id=None if moved else entry.unique_id,
            data_updates={
                CONF_API_URL: base_url,
                CONF_USER: user_input[CONF_USER],
                CONF_PASSWORD: user_input[CONF_PASSWORD],
            },
        )

    async def async_step_select_system(self, user_input: Optional[dict[str, Any]] = None) -> ConfigFlowResult:
        """Handle system selection step."""
        if user_input is not None:
            return await self._process_user_input(user_input, "select_system")

        return self._show_step_form("select_system")

class ContromeOptionsFlow(config_entries.OptionsFlowWithReload):
    """Handle the Controme options, saving reloads.

    Stale sensor threshold, panel allowlist, hidden rooms and floors, the sidebar entry,
    what climate.set_temperature sets and relay outputs.
    """

    async def async_step_init(self, user_input: Optional[dict[str, Any]] = None) -> ConfigFlowResult:
        """Show and store the options."""
        if user_input is not None:
            # The number selector returns a float, the threshold is stored in whole minutes.
            # The selector returns entity IDs, stored are the registry IDs of this entry's rooms
            selected = set(user_input.get(CONF_PANEL_WRITE_ENTITIES) or [])
            rooms = self._climate_entries()
            chosen = [room.id for room in rooms if room.entity_id in selected]
            data: dict[str, Any] = {CONF_STALE_THRESHOLD: int(user_input[CONF_STALE_THRESHOLD])}
            # Only what differs from the default is stored
            if user_input.get(CONF_SET_TEMPERATURE_MODE) == SET_TEMPERATURE_TEMPORARY:
                data[CONF_SET_TEMPERATURE_MODE] = SET_TEMPERATURE_TEMPORARY
                # Without a duration Controme uses its default duration
                if user_input.get(CONF_TEMPORARY_DURATION) is not None:
                    data[CONF_TEMPORARY_DURATION] = int(user_input[CONF_TEMPORARY_DURATION])
            if user_input.get(CONF_RELAY_OUTPUTS):
                data[CONF_RELAY_OUTPUTS] = True
            # Disabled rooms cannot be chosen, they count here so that they are not released unseen
            total = len(self._climate_entries(include_disabled=True))
            previous = self.config_entry.options.get(CONF_PANEL_WRITE_ENTITIES)
            if not total:
                # Nothing to choose from: the stored choice stays as it is
                if previous is not None:
                    data[CONF_PANEL_WRITE_ENTITIES] = list(previous)
            elif len(chosen) != total:
                data[CONF_PANEL_WRITE_ENTITIES] = chosen
            # Every room chosen: the option stays out, so rooms that are added later are allowed too
            # Hidden rooms and floors: only what the panel shows, stored only if something is hidden
            hidden_selected = set(user_input.get(CONF_PANEL_HIDDEN_ENTITIES) or [])
            hidden = [room.id for room in rooms if room.entity_id in hidden_selected]
            # Rooms that cannot be chosen at the moment (disabled, or none at all) stay hidden
            offered = {room.id for room in rooms}
            still_there = {room.id for room in self._climate_entries(include_disabled=True)} - offered
            hidden += [
                stored_id
                for stored_id in self.config_entry.options.get(CONF_PANEL_HIDDEN_ENTITIES) or []
                if stored_id in still_there or not total
            ]
            if hidden:
                data[CONF_PANEL_HIDDEN_ENTITIES] = hidden
            if self._floors():
                hidden_floors = [str(floor_id) for floor_id in user_input.get(CONF_PANEL_HIDDEN_FLOORS) or []]
            else:
                # Nothing to choose from (no data of Controme): the stored choice stays
                hidden_floors = list(self.config_entry.options.get(CONF_PANEL_HIDDEN_FLOORS) or [])
            if hidden_floors:
                data[CONF_PANEL_HIDDEN_FLOORS] = hidden_floors
            if user_input.get(CONF_PANEL_SIDEBAR) is False:
                data[CONF_PANEL_SIDEBAR] = False
            return self.async_create_entry(data=data)

        # self.config_entry is provided by OptionsFlow, entries without the option use the default
        # Stored values below the minimum are shown raised to the minimum
        threshold = stale_threshold_minutes(self.config_entry.options)
        rooms = self._climate_entries()
        # Registry IDs or, from an earlier version, entity IDs; others cannot block saving
        # Without the option every room is allowed
        option = self.config_entry.options.get(CONF_PANEL_WRITE_ENTITIES)
        stored = set(option or [])
        hidden = set(self.config_entry.options.get(CONF_PANEL_HIDDEN_ENTITIES) or [])
        floors = self._floors()
        hidden_floors = {str(floor_id) for floor_id in self.config_entry.options.get(CONF_PANEL_HIDDEN_FLOORS) or []}
        # Without data of Controme there are no floors to choose from, the field is left out
        floor_field = {
            vol.Optional(
                CONF_PANEL_HIDDEN_FLOORS,
                default=[floor_id for floor_id, _name in floors if floor_id in hidden_floors],
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[SelectOptionDict(value=floor_id, label=name) for floor_id, name in floors],
                    multiple=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        } if floors else {}
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(CONF_STALE_THRESHOLD, default=threshold): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_STALE_THRESHOLD,
                        max=MAX_STALE_THRESHOLD,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                # All rooms by default; an emptied list locks every room
                vol.Optional(
                    CONF_PANEL_WRITE_ENTITIES,
                    default=[
                        room.entity_id for room in rooms
                        if option is None or {room.id, room.entity_id} & stored
                    ],
                ): EntitySelector(
                    EntitySelectorConfig(
                        domain="climate",
                        integration=DOMAIN,
                        multiple=True,
                        include_entities=[room.entity_id for room in rooms],
                    )
                ),
                # No room by default; hiding only concerns what the panel shows
                vol.Optional(
                    CONF_PANEL_HIDDEN_ENTITIES,
                    default=[room.entity_id for room in rooms if room.id in hidden],
                ): EntitySelector(
                    EntitySelectorConfig(
                        domain="climate",
                        integration=DOMAIN,
                        multiple=True,
                        include_entities=[room.entity_id for room in rooms],
                    )
                ),
                **floor_field,
                vol.Required(
                    CONF_PANEL_SIDEBAR,
                    default=self.config_entry.options.get(CONF_PANEL_SIDEBAR, True) is not False,
                ): BooleanSelector(),
                vol.Required(
                    CONF_SET_TEMPERATURE_MODE,
                    default=(
                        SET_TEMPERATURE_TEMPORARY
                        if self.config_entry.options.get(CONF_SET_TEMPERATURE_MODE) == SET_TEMPERATURE_TEMPORARY
                        else SET_TEMPERATURE_PERMANENT
                    ),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[SET_TEMPERATURE_PERMANENT, SET_TEMPERATURE_TEMPORARY],
                        translation_key=CONF_SET_TEMPERATURE_MODE,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                # Left empty, Controme uses its default duration
                vol.Optional(
                    CONF_TEMPORARY_DURATION,
                    description={"suggested_value": self.config_entry.options.get(CONF_TEMPORARY_DURATION)},
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_DURATION,
                        max=MAX_DURATION,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_RELAY_OUTPUTS,
                    default=bool(self.config_entry.options.get(CONF_RELAY_OUTPUTS)),
                ): BooleanSelector(),
            }),
        )

    def _floors(self) -> list[tuple[str, str]]:
        """Return (floor ID as text, name) of the floors Controme reported last, in its order."""
        coordinator = getattr(self.config_entry, "runtime_data", None)
        floors = []
        for floor in getattr(coordinator, "data", None) or []:
            if not isinstance(floor, dict) or floor.get("id") is None:
                continue
            name = floor.get("etagenname")
            floor_id = str(floor["id"])
            floors.append((floor_id, name if isinstance(name, str) and name else floor_id))
        return floors

    def _climate_entries(self, include_disabled: bool = False) -> list[er.RegistryEntry]:
        """Return the enabled climate entities of this config entry, on request also the disabled."""
        registry = er.async_get(self.hass)
        return [
            entry
            for entry in er.async_entries_for_config_entry(registry, self.config_entry.entry_id)
            if entry.domain == "climate" and entry.platform == DOMAIN
            and (include_disabled or entry.disabled_by is None)
        ]
