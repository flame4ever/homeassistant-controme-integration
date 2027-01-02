"""Config flow: every step, every error with recovery, every abort (options: test_options_flow.py)."""
import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.controme.config_flow import (
    is_ip_address,
    normalize_base_url,
    normalize_haus_id,
    replace_host,
)
from custom_components.controme.const import DOMAIN

from .conftest import BASE, ENTRY_DATA, PASSWORD, USER, Controme, read_url, write_url

SCAN = "custom_components.controme.config_flow.scan_network"
HOST = "controme.test"
FOUND = {"url": HOST, "title": f"Controme at {HOST}"}
MAC = "aabbccddeeff"
FORMATTED_MAC = "aa:bb:cc:dd:ee:ff"
DHCP_IP = "10.20.30.40"
CREDENTIALS = {"user": USER, "password": PASSWORD, "haus_id": "1"}
MANUAL = {"api_url": BASE, **CREDENTIALS}
# The choice after refused credentials
MENU = ["correct_credentials", "continue_anyway"]
TRANSLATIONS = json.loads(
    (Path(__file__).parents[2] / "custom_components" / "controme" / "translations" / "en.json")
    .read_text(encoding="utf-8")
)


@pytest.fixture(autouse=True)
def no_setup():
    """The flows are tested without setting up the entries they create."""
    with patch("custom_components.controme.async_setup_entry", AsyncMock(return_value=True)) as mock:
        yield mock


@pytest.fixture
def scan():
    """The network scan, it never runs for real."""
    with patch(SCAN, AsyncMock(return_value=[dict(FOUND)])) as mock:
        yield mock


async def _start(hass, method: str):
    """Start a user flow and choose automatic search or manual entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert not result["errors"]
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"discovery_method": method}
    )


def _assert_created(result, base: str = BASE, haus_id: str = "1") -> None:
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"api_url": base, "user": USER, "password": PASSWORD, "haus_id": haus_id}


# --- user -> manual entry -------------------------------------------------------------

async def test_manual_entry(hass, controme, no_setup):
    result = await _start(hass, "manual")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual_entry"
    assert not result["errors"]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(MANUAL))
    _assert_created(result)
    assert result["title"] == f"Controme ({BASE})"
    assert result["result"].unique_id is None
    assert no_setup.await_count == 1


async def test_manual_entry_normalizes_address_and_house(hass, controme):
    """No scheme, a trailing slash and leading zeros are stored normalized."""
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**MANUAL, "api_url": f" {HOST}/ ", "haus_id": "01"}
    )
    _assert_created(result)
    assert controme.gets("temps") == 1


@pytest.mark.parametrize("haus_id", ["abc", "1.5", "", "-1", "²"])
async def test_manual_entry_invalid_house_id_recovers(hass, controme, haus_id):
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**MANUAL, "haus_id": haus_id}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual_entry"
    assert result["errors"] == {"haus_id": "invalid_haus_id"}
    # Nothing was asked from Controme
    assert controme.gets("temps") == 0

    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(MANUAL))
    _assert_created(result)


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500},
        {"status": 404, "text": "not found"},
        {"json": {"error": "no list"}},
        {"text": "<html>no json</html>"},
        {"exc": aiohttp.ClientConnectionError("refused")},
        {"exc": TimeoutError()},
    ],
    ids=["http-500", "http-404", "not-a-list", "not-json", "connection-error", "timeout"],
)
async def test_manual_entry_cannot_connect_recovers(hass, controme, answer):
    controme.set("temps", **answer)
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(MANUAL))
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual_entry"
    assert result["errors"] == {"base": "cannot_connect"}

    controme.set("temps", json=[])
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(MANUAL))
    _assert_created(result)


async def test_manual_entry_already_configured(hass, controme, entry):
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(MANUAL))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert controme.gets("temps") == 0


@pytest.mark.parametrize(
    ("stored", "entered"),
    [
        ({"api_url": "http://CONTROME.test/", "haus_id": "1"}, MANUAL),
        ({"api_url": BASE, "haus_id": "01"}, MANUAL),
        ({"api_url": BASE}, MANUAL),
        ({"api_url": BASE, "haus_id": "main"}, {**MANUAL, "haus_id": "1"}),
    ],
    ids=["case-and-slash", "leading-zero", "no-house-id", "other-house"],
)
async def test_manual_entry_same_system_of_an_earlier_version(hass, controme, stored, entered):
    """Entries of earlier versions differ in case, a trailing slash or leading zeros."""
    MockConfigEntry(domain=DOMAIN, data={"user": USER, "password": PASSWORD, **stored}).add_to_hass(hass)
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(entered))
    if stored.get("haus_id") == "main":
        # Not the same house: the system is set up a second time
        _assert_created(result)
    else:
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "already_configured"


async def test_second_house_of_the_same_system(hass, controme, entry, aioclient_mock):
    Controme(aioclient_mock, [], house="2")
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**MANUAL, "haus_id": "2"}
    )
    _assert_created(result, haus_id="2")


# --- user -> automatic search ---------------------------------------------------------

async def test_auto_discovery_one_system(hass, controme, scan):
    result = await _start(hass, "auto")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "credentials"
    assert result["description_placeholders"] == {"system": FOUND["title"]}
    assert not result["errors"]
    assert scan.await_count == 1

    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(CREDENTIALS))
    _assert_created(result)
    assert result["title"] == f"Controme ({HOST})"


async def test_auto_discovery_credentials_errors_recover(hass, controme, scan):
    result = await _start(hass, "auto")
    # Showing the step again does not scan again
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "credentials"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**CREDENTIALS, "haus_id": "x"}
    )
    assert result["step_id"] == "credentials"
    assert result["errors"] == {"haus_id": "invalid_haus_id"}
    assert result["description_placeholders"] == {"system": FOUND["title"]}

    controme.set("temps", status=502)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(CREDENTIALS))
    assert result["step_id"] == "credentials"
    assert result["errors"] == {"base": "cannot_connect"}

    controme.set("temps", json=[])
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(CREDENTIALS))
    _assert_created(result)
    assert scan.await_count == 1


async def test_auto_discovery_already_configured(hass, controme, scan, entry):
    result = await _start(hass, "auto")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(CREDENTIALS))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_auto_discovery_several_systems(hass, controme, scan, aioclient_mock):
    other = "other.test"
    Controme(aioclient_mock, [], base=f"http://{other}")
    scan.return_value = [dict(FOUND), {"url": other, "title": f"Controme at {other}"}]

    result = await _start(hass, "auto")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "select_system"
    assert result["description_placeholders"] == {"count": "2"}
    # Showing the step again keeps both systems
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "select_system"
    assert result["description_placeholders"] == {"count": "2"}

    # A system that was not found cannot be chosen
    with pytest.raises(InvalidData) as invalid:
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"api_url": "evil.test", **CREDENTIALS}
        )
    assert "api_url" in invalid.value.schema_errors

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_url": other, **CREDENTIALS, "haus_id": "zwei"}
    )
    assert result["step_id"] == "select_system"
    assert result["errors"] == {"haus_id": "invalid_haus_id"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_url": other, **CREDENTIALS}
    )
    _assert_created(result, base=f"http://{other}")
    assert result["title"] == f"Controme ({other})"
    assert scan.await_count == 1


async def test_auto_discovery_several_systems_cannot_connect_recovers(hass, controme, scan):
    scan.return_value = [dict(FOUND), {"url": "other.test", "title": "Controme at other.test"}]
    controme.set("temps", exc=aiohttp.ClientConnectionError())
    result = await _start(hass, "auto")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_url": HOST, **CREDENTIALS}
    )
    assert result["step_id"] == "select_system"
    assert result["errors"] == {"base": "cannot_connect"}
    # The chosen system, the user and the house ID are kept, the password is not
    assert {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    } == {"api_url": HOST, "user": USER, "haus_id": "1"}

    controme.set("temps", json=[])
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_url": HOST, **CREDENTIALS}
    )
    _assert_created(result)


@pytest.mark.parametrize(
    "outcome",
    [[], aiohttp.ClientError("scan"), TimeoutError(), OSError("no network"), ValueError("bad")],
    ids=["nothing-found", "client-error", "timeout", "os-error", "value-error"],
)
async def test_auto_discovery_without_result_falls_back_to_manual_entry(hass, controme, scan, outcome):
    if isinstance(outcome, Exception):
        scan.side_effect = outcome
    else:
        scan.return_value = outcome
    result = await _start(hass, "auto")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual_entry"
    assert result["errors"] == {"base": "no_systems_found"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(MANUAL))
    _assert_created(result)


async def test_auto_discovery_scans_only_once_per_flow(hass, controme, scan):
    """A second call of the step in the same flow uses the systems of the first scan."""
    result = await _start(hass, "auto")
    flow = hass.config_entries.flow._progress[result["flow_id"]]
    again = await flow.async_step_auto_discovery()
    assert again["step_id"] == "credentials"
    assert scan.await_count == 1

    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(CREDENTIALS))
    _assert_created(result)


# --- dhcp -----------------------------------------------------------------------------

LOGIN_PAGE = "<html><head><title>Smart-Heat-OS - Login</title></head></html>"


def _dhcp(ip: str = DHCP_IP, hostname: str = "contromeminiserver") -> DhcpServiceInfo:
    return DhcpServiceInfo(ip=ip, hostname=hostname, macaddress=MAC)


async def _dhcp_flow(hass, info: DhcpServiceInfo | None = None):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=info or _dhcp()
    )


def _login_page(aioclient_mock, **answer) -> None:
    """The page that tells a Controme system apart."""
    aioclient_mock.get(f"http://{DHCP_IP}/accounts/m_login/", **(answer or {"text": LOGIN_PAGE}))


@pytest.fixture
def resolve():
    """Name resolution: no name is known unless a test sets `return_value`."""
    with patch(
        "custom_components.controme.config_flow.socket.gethostbyname", side_effect=OSError("unknown")
    ) as mock:
        yield mock


async def test_dhcp_new_system(hass, aioclient_mock):
    _login_page(aioclient_mock)
    system = Controme(aioclient_mock, [], base=f"http://{DHCP_IP}", house="3")
    result = await _dhcp_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "credentials"
    assert result["description_placeholders"] == {"system": f"Controme ({DHCP_IP})"}
    (progress,) = hass.config_entries.flow.async_progress()
    assert progress["context"]["title_placeholders"] == {"name": f"Controme ({DHCP_IP})"}
    assert progress["context"]["unique_id"] == FORMATTED_MAC
    # The house is not known yet, so the room data was not asked for
    assert system.gets("temps") == 0

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**CREDENTIALS, "haus_id": "nope"}
    )
    assert result["errors"] == {"haus_id": "invalid_haus_id"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**CREDENTIALS, "haus_id": "3"}
    )
    _assert_created(result, base=f"http://{DHCP_IP}", haus_id="3")
    assert result["title"] == f"Controme ({DHCP_IP})"
    assert result["result"].unique_id == FORMATTED_MAC


async def test_dhcp_same_system_seen_twice(hass, aioclient_mock):
    _login_page(aioclient_mock)
    Controme(aioclient_mock, [], base=f"http://{DHCP_IP}")
    first = await _dhcp_flow(hass)
    second = await _dhcp_flow(hass)
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "already_in_progress"

    result = await hass.config_entries.flow.async_configure(first["flow_id"], dict(CREDENTIALS))
    _assert_created(result, base=f"http://{DHCP_IP}")


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 503},
        {"text": "<title>Some router</title>"},
        {"exc": aiohttp.ClientConnectionError("refused")},
        {"exc": TimeoutError()},
    ],
    ids=["http-503", "other-device", "connection-error", "timeout"],
)
async def test_dhcp_not_a_controme_system(hass, aioclient_mock, answer):
    _login_page(aioclient_mock, **answer)
    result = await _dhcp_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ("http://10.20.30.99", f"http://{DHCP_IP}"),
        ("https://10.20.30.99:8443/controme", f"https://{DHCP_IP}:8443/controme"),
        (f"http://{DHCP_IP}", f"http://{DHCP_IP}"),
        # An entry set up by name keeps its name
        ("http://controme.fritz.box", "http://controme.fritz.box"),
    ],
    ids=["new-address", "keeps-scheme-port-path", "same-address", "set-up-by-name"],
)
async def test_dhcp_known_system_updates_the_address(hass, stored, expected):
    known = MockConfigEntry(
        domain=DOMAIN, data={**ENTRY_DATA, "api_url": stored}, unique_id=FORMATTED_MAC
    )
    known.add_to_hass(hass)
    result = await _dhcp_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert known.data == {**ENTRY_DATA, "api_url": expected}


async def test_dhcp_ignored_system_stays_ignored(hass):
    """An ignored discovery is an entry without data."""
    ignored = MockConfigEntry(
        domain=DOMAIN, data={}, unique_id=FORMATTED_MAC, source=config_entries.SOURCE_IGNORE
    )
    ignored.add_to_hass(hass)
    result = await _dhcp_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert ignored.data == {}


@pytest.mark.parametrize("stored", [f"http://{DHCP_IP}", f"http://{DHCP_IP}:8080/"], ids=["ip", "ip-with-port"])
async def test_dhcp_adopts_the_entry_set_up_with_this_address(hass, stored, resolve):
    """An entry without unique ID is found by its address and gets the hardware address."""
    manual = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "api_url": stored})
    manual.add_to_hass(hass)
    # Other systems and entries without address do not matter
    MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "api_url": "http://10.20.30.77"}).add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, data={"haus_id": "7"}).add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "haus_id": "8"}).add_to_hass(hass)

    result = await _dhcp_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert manual.unique_id == FORMATTED_MAC
    assert manual.data["api_url"] == stored
    # The entry with a name was looked up, it is another system
    resolve.assert_called_once_with("controme.test")


@pytest.mark.parametrize(
    ("stored", "resolved"),
    [
        ("http://ContromeMiniServer.fritz.box", None),
        ("http://contromeminiserver", None),
        ("http://heating.example.test:8080", DHCP_IP),
    ],
    ids=["short-name-with-domain", "short-name", "name-resolves-to-the-address"],
)
async def test_dhcp_entry_set_up_by_name_is_not_offered_again(hass, stored, resolved, resolve):
    """Found by its name; the hardware address is only stored for entries set up by address."""
    if resolved:
        resolve.side_effect = None
        resolve.return_value = resolved
    named = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "api_url": stored})
    named.add_to_hass(hass)
    result = await _dhcp_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert named.unique_id is None
    assert named.data["api_url"] == stored


async def test_dhcp_entry_by_address_and_entry_by_name_adopt_nothing(hass, resolve):
    by_address = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "api_url": f"http://{DHCP_IP}"})
    by_name = MockConfigEntry(
        domain=DOMAIN, data={**ENTRY_DATA, "api_url": "http://contromeminiserver.lan", "haus_id": "2"}
    )
    by_address.add_to_hass(hass)
    by_name.add_to_hass(hass)
    result = await _dhcp_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert by_address.unique_id is None
    assert by_name.unique_id is None


async def test_dhcp_several_houses_on_one_system_adopt_nothing(hass):
    houses = [
        MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "api_url": f"http://{DHCP_IP}", "haus_id": haus_id})
        for haus_id in ("1", "2")
    ]
    for house in houses:
        house.add_to_hass(hass)
    result = await _dhcp_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert [house.unique_id for house in houses] == [None, None]


async def test_dhcp_same_address_with_another_unique_id_is_kept(hass):
    other = MockConfigEntry(
        domain=DOMAIN, data={**ENTRY_DATA, "api_url": f"http://{DHCP_IP}"}, unique_id="11:22:33:44:55:66"
    )
    other.add_to_hass(hass)
    result = await _dhcp_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert other.unique_id == "11:22:33:44:55:66"


async def test_dhcp_ignores_entries_of_other_systems(hass, aioclient_mock, resolve):
    """Another system, by address or by a name that resolves elsewhere, does not stop the discovery."""
    resolve.side_effect = None
    resolve.return_value = "10.20.30.1"
    MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA)).add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "api_url": "http://10.20.30.2"}).add_to_hass(hass)
    _login_page(aioclient_mock)
    Controme(aioclient_mock, [], base=f"http://{DHCP_IP}")
    result = await _dhcp_flow(hass)
    assert result["step_id"] == "credentials"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(CREDENTIALS))
    _assert_created(result, base=f"http://{DHCP_IP}")
    resolve.assert_called_once_with("controme.test")


# --- reauth ---------------------------------------------------------------------------

async def test_reauth(hass, controme, entry, no_setup):
    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"]["system"] == "Controme (test)"
    assert not result["errors"]

    controme.set("temps", status=500)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"user": "new-user", "password": "new-pw"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "cannot_connect"}
    assert entry.data == ENTRY_DATA

    controme.set("temps", json=[])
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"user": "new-user", "password": "new-pw"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == {**ENTRY_DATA, "user": "new-user", "password": "new-pw"}
    # The entry is loaded again with the new credentials
    assert no_setup.await_count == 1
    assert entry.state is ConfigEntryState.LOADED


# --- reconfigure ----------------------------------------------------------------------

async def test_reconfigure(hass, controme, entry, aioclient_mock, no_setup):
    new_base = "http://moved.test:8080"
    moved = Controme(aioclient_mock, [], base=new_base)
    moved.set("temps", exc=aiohttp.ClientConnectionError())

    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert not result["errors"]

    entered = {"api_url": "moved.test:8080/", "user": "other", "password": "other-pw"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(entered))
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["errors"] == {"base": "cannot_connect"}
    assert entry.data == ENTRY_DATA

    moved.set("temps", json=[])
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(entered))
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    # The house ID is part of all entity IDs and stays
    assert entry.data == {"api_url": new_base, "user": "other", "password": "other-pw", "haus_id": "1"}
    assert no_setup.await_count == 1


async def test_reconfigure_to_another_configured_system(hass, controme, entry):
    other = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "api_url": "http://other.test"})
    other.add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "haus_id": "2"}).add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_url": "http://OTHER.test/", "user": USER, "password": PASSWORD}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == ENTRY_DATA


@pytest.mark.parametrize(
    ("entered", "stored", "unique_id"),
    [
        ("http://moved.test", "http://moved.test", None),
        (f"{BASE}:8080/", f"{BASE}:8080", FORMATTED_MAC),
    ],
    ids=["other-host", "same-host-other-port"],
)
async def test_reconfigure_forgets_the_hardware_address_of_another_host(
    hass, aioclient_mock, entered, stored, unique_id
):
    """Another host may be another server, its hardware address is learned again."""
    entry = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "haus_id": "01"}, unique_id=FORMATTED_MAC)
    entry.add_to_hass(hass)
    Controme(aioclient_mock, [], base=stored, house="01")
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_url": entered, "user": USER, "password": PASSWORD}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {**ENTRY_DATA, "api_url": stored, "haus_id": "01"}
    assert entry.unique_id == unique_id


async def test_reconfigure_house_id_of_an_earlier_version(hass, controme):
    """A stored house ID with a leading zero is the same house as "1" of another entry."""
    entry = MockConfigEntry(domain=DOMAIN, data={**ENTRY_DATA, "api_url": "http://old.test", "haus_id": "01"})
    entry.add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA)).add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_url": BASE, "user": USER, "password": PASSWORD}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["api_url"] == "http://old.test"


async def test_reconfigure_same_address_new_password(hass, controme, entry):
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_url": BASE, "user": USER, "password": "changed"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {**ENTRY_DATA, "password": "changed"}


# --- translations ---------------------------------------------------------------------

def test_flow_errors_and_aborts_are_translated():
    config = TRANSLATIONS["config"]
    assert {"cannot_connect", "invalid_auth", "invalid_haus_id", "no_systems_found"} <= set(config["error"])
    assert {
        "already_configured", "already_in_progress", "cannot_connect", "reauth_successful",
        "reconfigure_successful",
    } <= set(config["abort"])
    assert config["flow_title"] == "{name}"
    assert {
        "user", "manual_entry", "credentials", "select_system", "reauth_confirm", "reconfigure",
        "credentials_refused",
    } <= set(config["step"])
    assert "init" in TRANSLATIONS["options"]["step"]


@pytest.mark.parametrize("language", ["en", "de"])
def test_the_menu_for_refused_credentials_is_translated(language):
    path = Path(__file__).parents[2] / "custom_components" / "controme" / "translations" / f"{language}.json"
    menu = json.loads(path.read_text(encoding="utf-8"))["config"]["step"]["credentials_refused"]
    assert menu["title"] and menu["description"]
    assert set(menu["menu_options"]) == set(MENU)


# --- helpers of the flow --------------------------------------------------------------

@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("controme.test", "http://controme.test"),
        (" http://controme.test/ ", "http://controme.test"),
        ("https://controme.test/prefix//", "https://controme.test/prefix"),
    ],
)
def test_normalize_base_url(value, expected):
    assert normalize_base_url(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", "1"), (" 007 ", "7"), (2, "2"), ("0", "0"), ("a", None), ("", None), ("1 2", None), ("٣", None)],
)
def test_normalize_haus_id(value, expected):
    assert normalize_haus_id(value) == expected


@pytest.mark.parametrize(
    ("host", "expected"),
    [("10.0.0.1", True), ("fe80::1", True), ("controme.test", False), ("10.0.0", False), ("", False)],
)
def test_is_ip_address(host, expected):
    assert is_ip_address(host) is expected


def test_replace_host():
    assert replace_host("http://old.test", "10.0.0.1") == "http://10.0.0.1"
    assert replace_host("https://old.test:8443/a/b", "new.test") == "https://new.test:8443/a/b"


def _suggested(result) -> dict:
    """What the form of a step is filled with."""
    return {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }


async def test_manual_entry_keeps_the_entered_values_after_an_error(hass, controme):
    """Address, user and house ID do not have to be typed again, the password does."""
    controme.set("temps", status=500)
    entered = {**MANUAL, "api_url": "http://controme.test/", "haus_id": "01"}
    result = await _start(hass, "manual")
    assert _suggested(result) == {}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], entered)
    assert result["errors"] == {"base": "cannot_connect"}
    assert _suggested(result) == {"api_url": "http://controme.test/", "user": USER, "haus_id": "01"}

    # The same holds for an input that is refused before anything is asked from Controme
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**entered, "haus_id": "abc"})
    assert result["errors"] == {"haus_id": "invalid_haus_id"}
    assert _suggested(result) == {"api_url": "http://controme.test/", "user": USER, "haus_id": "abc"}

    controme.set("temps", json=[])
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(MANUAL))
    _assert_created(result)


async def test_credentials_keep_the_entered_values_after_an_error(hass, controme, scan):
    scan.return_value = [dict(FOUND)]
    controme.set("temps", status=500)
    result = await _start(hass, "auto")
    assert result["step_id"] == "credentials"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(CREDENTIALS))
    assert result["errors"] == {"base": "cannot_connect"}
    # The address is not a field of this step and the password is never filled in
    assert _suggested(result) == {"user": USER, "haus_id": "1"}

    controme.set("temps", json=[])
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(CREDENTIALS))
    _assert_created(result)


# --- credential check -----------------------------------------------------------------

CHECK_URL = write_url("roomoffset", 99999)
NOT_CHECKED = "The Controme credentials could not be checked"
NEW = {"user": "new-user", "password": "new-pw"}
STEPS = ["credentials", "manual_entry", "select_system", "reauth_confirm", "reconfigure"]
# What the form keeps after an error
KEPT = {
    "credentials": {"user": "new-user", "haus_id": "1"},
    "manual_entry": {"api_url": BASE, "user": "new-user", "haus_id": "1"},
    "select_system": {"api_url": HOST, "user": "new-user", "haus_id": "1"},
    "reauth_confirm": {"user": "new-user"},
    "reconfigure": {"api_url": BASE, "user": "new-user"},
}
UNCLEAR = [
    {"status": 200, "text": "{}"},
    {"status": 401},
    {"status": 500},
    {"exc": TimeoutError()},
    {"exc": aiohttp.ClientConnectionError("new-user:new-pw")},
]
UNCLEAR_IDS = ["http-200", "http-401", "http-500", "timeout", "connection-error"]


@pytest.fixture(params=STEPS)
async def form(request, hass, controme, scan):
    """Every step that takes credentials: (step, flow ID, input, existing entry or None)."""
    step, entry = request.param, None
    if step in ("reauth_confirm", "reconfigure"):
        entry = MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA), title="Controme (test)")
        entry.add_to_hass(hass)
        start = entry.start_reauth_flow if step == "reauth_confirm" else entry.start_reconfigure_flow
        result = await start(hass)
    else:
        if step == "select_system":
            scan.return_value = [dict(FOUND), {"url": "other.test", "title": "Controme at other.test"}]
        result = await _start(hass, "manual" if step == "manual_entry" else "auto")
    assert result["step_id"] == step
    # Showing the form sends nothing
    assert controme.posts == []
    return step, result["flow_id"], {**KEPT[step], **NEW}, entry


async def _submit(hass, form):
    _step, flow_id, entered, _entry = form
    result = await hass.config_entries.flow.async_configure(flow_id, dict(entered))
    await hass.async_block_till_done()
    return result


def _assert_saved(result, form) -> None:
    """The new credentials are stored, in a new or in the existing entry."""
    step, _flow_id, _entered, entry = form
    if entry is None:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"] == {**ENTRY_DATA, **NEW}
    else:
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == ("reauth_successful" if step == "reauth_confirm" else "reconfigure_successful")
        assert entry.data == {**ENTRY_DATA, **NEW}


def _assert_not_saved(hass, result, form, error: str) -> None:
    """The form is shown again with everything but the password."""
    step, _flow_id, _entered, entry = form
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == step
    assert result["errors"] == {"base": error}
    assert _suggested(result) == KEPT[step]
    if entry is None:
        assert hass.config_entries.async_entries(DOMAIN) == []
    else:
        assert entry.data == ENTRY_DATA


CHECK = (CHECK_URL, {"offset": "0.00", "offset_name": "credential_check", **NEW})


def _assert_menu(hass, result, form) -> None:
    """The choice between correcting and continuing is shown, nothing is saved yet."""
    _step, _flow_id, _entered, entry = form
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "credentials_refused"
    assert result["menu_options"] == MENU
    # The result goes to the browser
    assert NEW["password"] not in str(result)
    if entry is None:
        assert hass.config_entries.async_entries(DOMAIN) == []
    else:
        assert entry.data == ENTRY_DATA


async def _choose(hass, form, option: str):
    result = await hass.config_entries.flow.async_configure(form[1], {"next_step_id": option})
    await hass.async_block_till_done()
    return result


@pytest.mark.parametrize("text", ["", "<h1>Not Found</h1>"], ids=["empty", "with-text"])
async def test_valid_credentials_are_saved(hass, controme, form, caplog, text):
    caplog.set_level(logging.DEBUG)
    controme.set_write(status=404, text=text)
    _assert_saved(await _submit(hass, form), form)
    assert controme.posts == [CHECK]
    assert NOT_CHECKED not in caplog.text
    assert NEW["password"] not in caplog.text


@pytest.mark.parametrize("text", ["", "<h1>Forbidden</h1>"], ids=["empty", "with-text"])
async def test_refused_credentials_can_be_corrected(hass, controme, form, caplog, text):
    caplog.set_level(logging.DEBUG)
    controme.set_write(status=403, text=text)
    _assert_menu(hass, await _submit(hass, form), form)
    # One request per submit
    assert controme.posts == [CHECK]

    # The form keeps everything but the password, showing it sends nothing
    _assert_not_saved(hass, await _choose(hass, form, "correct_credentials"), form, "invalid_auth")
    assert controme.posts == [CHECK]
    _assert_menu(hass, await _submit(hass, form), form)
    assert controme.posts == [CHECK, CHECK]

    controme.set_write(status=404)
    await _choose(hass, form, "correct_credentials")
    _assert_saved(await _submit(hass, form), form)
    assert controme.posts == [CHECK, CHECK, CHECK]
    assert NEW["password"] not in caplog.text


async def test_refused_credentials_can_be_saved_anyway(hass, controme, form, caplog):
    """Continuing asks Controme nothing at all, neither a write nor a read."""
    caplog.set_level(logging.DEBUG)
    controme.set_write(status=403)
    _assert_menu(hass, await _submit(hass, form), form)
    # Loading the page again shows the menu again
    _assert_menu(hass, await hass.config_entries.flow.async_configure(form[1]), form)
    requests = controme.mock.call_count

    _assert_saved(await _choose(hass, form, "continue_anyway"), form)
    assert controme.mock.call_count == requests
    assert controme.posts == [CHECK]
    assert NEW["password"] not in caplog.text


async def test_a_refused_check_starts_no_reauth(hass, controme, form):
    """Only the menu appears: the flow that is open stays the only one."""
    _step, flow_id, _entered, entry = form
    controme.set_write(status=403)
    with patch.object(ConfigEntry, "async_start_reauth") as start_reauth:
        _assert_menu(hass, await _submit(hass, form), form)
    start_reauth.assert_not_called()
    assert [flow["flow_id"] for flow in hass.config_entries.flow.async_progress()] == [flow_id]
    if entry is not None:
        assert [flow["flow_id"] for flow in entry.async_get_active_flows(
            hass, {config_entries.SOURCE_REAUTH, config_entries.SOURCE_RECONFIGURE}
        )] == [flow_id]


async def test_continue_after_the_system_was_set_up_elsewhere(hass, controme):
    """Another flow was faster while the menu was shown: no second entry."""
    controme.set_write(status=403)
    result = await _start(hass, "manual")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(MANUAL))
    assert result["type"] is FlowResultType.MENU
    MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA)).add_to_hass(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "continue_anyway"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reconfigure_continue_after_the_system_was_set_up_elsewhere(hass, controme):
    old = {**ENTRY_DATA, "api_url": "http://old.test"}
    entry = MockConfigEntry(domain=DOMAIN, data=dict(old))
    entry.add_to_hass(hass)
    controme.set_write(status=403)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_url": BASE, "user": USER, "password": PASSWORD}
    )
    assert result["type"] is FlowResultType.MENU
    MockConfigEntry(domain=DOMAIN, data=dict(ENTRY_DATA)).add_to_hass(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "continue_anyway"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == old


@pytest.mark.parametrize("answer", UNCLEAR, ids=UNCLEAR_IDS)
async def test_credentials_that_cannot_be_checked_are_saved(hass, controme, form, caplog, answer):
    caplog.set_level(logging.DEBUG)
    controme.set_write(**answer)
    _assert_saved(await _submit(hass, form), form)
    assert controme.posts == [CHECK]
    assert caplog.text.count(NOT_CHECKED) == 1
    assert NEW["password"] not in caplog.text


async def test_nothing_is_sent_if_the_room_of_the_check_exists(hass, controme, form, temps, caplog):
    temps[0]["raeume"].append({"id": 99999, "name": "Attic"})
    controme.set_write(status=403)
    _assert_saved(await _submit(hass, form), form)
    assert controme.posts == []
    assert caplog.text.count(NOT_CHECKED) == 1


@pytest.mark.parametrize(
    "answer",
    [{"status": 500}, {"json": {"error": "no list"}}, {"text": "<html>"}, {"exc": TimeoutError()}],
    ids=["http-500", "not-a-list", "not-json", "timeout"],
)
async def test_nothing_is_sent_if_the_read_fails(hass, controme, form, answer):
    controme.set("temps", **answer)
    _assert_not_saved(hass, await _submit(hass, form), form, "cannot_connect")
    assert controme.posts == []
