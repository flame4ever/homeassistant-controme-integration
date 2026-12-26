"""Write access to the Controme API for single rooms, the reads it needs and the credential check."""
import logging
import re
from enum import Enum
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
REQUEST_TIMEOUT = ClientTimeout(total=10)  # 10 Sekunden Timeout
# Optional reads (system info, room icons) must not delay setup or updates for long
SHORT_REQUEST_TIMEOUT = ClientTimeout(total=5)
# A long scene list takes a Controme server more than 10 s
SCENES_REQUEST_TIMEOUT = ClientTimeout(total=30)
# Responses are only logged shortened
MAX_LOGGED_RESPONSE = 200

# Writes are only allowed for a single room: soll/ziel with a numeric room ID in the URL,
# scenes with a numeric scene ID in the URL and a numeric room_id in the body.
# Endpoints without a room (rooms/ or a scene without room_id) would change ALL rooms.
ROOM_WRITE_PATH = re.compile(r"^/set/json/v1/[0-9]+/(soll|ziel)/([0-9]+)/$")
SCENE_WRITE_PATH = re.compile(r"^/set/json/v1/[0-9]+/temperaturszenen/([0-9]+)/$")
NUMERIC_ID = re.compile(r"^[0-9]+$")

# The credential check writes to a room that does not exist: the number is far above the
# room IDs of a real house. If /temps/ lists the room anyway, nothing is sent. Controme
# checks the credentials before the room, so nothing is changed (seen on one real system,
# a NOVA 27 with one house).
CHECK_ROOM_ID = "99999"
CHECK_DATA = {"offset": "0.00", "offset_name": "credential_check"}
# The only offset write that is allowed, and only with exactly CHECK_DATA
CHECK_WRITE_PATH = re.compile(rf"^/set/json/v1/[0-9]+/roomoffset/{CHECK_ROOM_ID}/$")


class ContromeWriteError(HomeAssistantError):
    """A write failed, with the HTTP status if Controme answered."""

    status: int | None = None


class ContromeAuthError(ContromeWriteError):
    """Controme refused the credentials of a write."""


class CredentialCheck(Enum):
    """Result of the credential check."""

    VALID = "valid"
    INVALID = "invalid"
    UNVERIFIABLE = "unverifiable"


def room_write_url(base_url: str, house_id: Any, kind: str, room_id: Any) -> str:
    """Return the write URL of a room ("soll" or "ziel")."""
    return f"{base_url.rstrip('/')}/set/json/v1/{house_id}/{kind}/{room_id}/"


def scene_write_url(base_url: str, house_id: Any, scene_id: Any) -> str:
    """Return the write URL of a scene, the room is sent as room_id in the body."""
    return f"{base_url.rstrip('/')}/set/json/v1/{house_id}/temperaturszenen/{scene_id}/"


def scenes_read_url(base_url: str, house_id: Any) -> str:
    """Return the read URL of the scene list."""
    return f"{base_url.rstrip('/')}/get/json/v1/{house_id}/temperaturszenen/"


def rooms_read_url(base_url: str, house_id: Any) -> str:
    """Return the read URL of the room list (floors with rooms and their icon names)."""
    return f"{base_url.rstrip('/')}/get/json/v1/{house_id}/rooms/"


def info_read_url(base_url: str, house_id: Any) -> str:
    """Return the read URL of the system info (hw, sw-date, branch; empty on some firmwares)."""
    return f"{base_url.rstrip('/')}/get/json/v1/{house_id}/info/"


async def async_get_json(
    hass: HomeAssistant, endpoint: str, timeout: ClientTimeout = REQUEST_TIMEOUT
) -> Optional[Any]:
    """GET JSON from the read API (no credentials), returning None on errors."""
    session = async_get_clientsession(hass)
    try:
        async with session.get(endpoint, timeout=timeout) as response:
            if response.status != 200:
                _LOGGER.debug("Controme read failed: URL=%s, status=%s", endpoint, response.status)
                return None
            return await response.json(content_type=None)
    except (ClientError, TimeoutError, ValueError) as err:
        _LOGGER.debug("Controme read failed: URL=%s, Error=%s", endpoint, type(err).__name__)
        return None


def check_single_room_write(base_url: str, endpoint: str, data: Dict[str, Any]) -> None:
    """Raise a translated HomeAssistantError unless the write targets exactly one room.

    The only other write that is allowed is the credential check, with exactly its room
    and its data.

    The path is checked relative to the configured base URL, so base URLs with
    a path prefix (e.g. http://host/controme) work.
    """
    base = base_url.rstrip('/')
    relative = endpoint[len(base):] if endpoint.startswith(base + "/") else ""
    room_id = data.get("room_id")
    # fullmatch, because "$" would also accept a trailing newline
    allowed = bool(ROOM_WRITE_PATH.fullmatch(relative)) or (
        bool(SCENE_WRITE_PATH.fullmatch(relative))
        and isinstance(room_id, (str, int))
        and not isinstance(room_id, bool)
        and bool(NUMERIC_ID.fullmatch(str(room_id)))
    ) or (
        bool(CHECK_WRITE_PATH.fullmatch(relative)) and data == CHECK_DATA
    )
    # Query strings or fragments are never part of a room write
    if not allowed or urlsplit(endpoint).query or "#" in endpoint:
        _LOGGER.debug("Refusing Controme write without a single room: %s", endpoint)
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="invalid_write_target")


def _safe_for_log(data: Dict[str, Any]) -> Dict[str, Any]:
    """Return the form data without credentials."""
    return {key: value for key, value in data.items() if key not in ("user", "password")}


async def async_post(
    hass: HomeAssistant,
    base_url: str,
    endpoint: str,
    data: Dict[str, Any],
    user: str,
    password: str,
    *,
    status_only: bool = False,
) -> str:
    """POST form data plus credentials to a single room endpoint and return the response text.

    Raises a translated HomeAssistantError: invalid_write_target for writes that
    do not target exactly one room (nothing is sent), auth_failed or write_failed.

    With status_only (credential check) only the status of the first answer counts:
    redirects are not followed, and the text is neither read nor logged, because an error
    page may repeat the credentials. The address may contain a login and is not logged.
    """
    check_single_room_write(base_url, endpoint, data)
    session = async_get_clientsession(hass)
    logged_url = urlsplit(endpoint).path if status_only else endpoint
    options: dict[str, Any] = {"allow_redirects": False} if status_only else {}
    _LOGGER.debug("Controme write: URL=%s, Data=%s", logged_url, _safe_for_log(data))
    try:
        async with session.post(
            endpoint,
            data={**data, "user": user, "password": password},
            headers={
                'Content-Type': 'application/x-www-form-urlencoded',
                'Accept': 'application/json'
            },
            timeout=REQUEST_TIMEOUT,
            **options,
        ) as response:
            status = response.status
            response_text = "" if status_only else await response.text()
    except (ClientError, TimeoutError) as err:
        # Only the error type is passed on, the request data holds the credentials
        _LOGGER.debug("Controme write failed: URL=%s, Error=%s", logged_url, type(err).__name__)
        raise ContromeWriteError(
            translation_domain=DOMAIN,
            translation_key="write_failed",
            translation_placeholders={"error": type(err).__name__},
        ) from err

    _LOGGER.debug("Controme write response: status=%s, Response=%s",
                  status, response_text[:MAX_LOGGED_RESPONSE])
    if status in (401, 403):
        refused = ContromeAuthError(translation_domain=DOMAIN, translation_key="auth_failed")
        refused.status = status
        raise refused
    if status != 200:
        failed = ContromeWriteError(
            translation_domain=DOMAIN,
            translation_key="write_failed",
            translation_placeholders={"error": f"HTTP {status}"},
        )
        failed.status = status
        raise failed
    return response_text


def _has_check_room(floors: Any) -> bool:
    """Return True if the /temps/ data contains a room with the ID of the credential check."""
    return any(
        isinstance(room, dict) and str(room.get("id")).strip() == CHECK_ROOM_ID
        for floor in floors if isinstance(floor, dict) and isinstance(floor.get("raeume"), list)
        for room in floor["raeume"]
    )


async def async_check_credentials(
    hass: HomeAssistant,
    base_url: str,
    house_id: Any,
    user: str,
    password: str,
    floors: list[Any],
) -> CredentialCheck:
    """Ask Controme once whether it accepts the credentials, without changing a room.

    Only for the config flow, after /temps/ answered with these floors. The request is
    a write for a room that does not exist: every 403 means refused credentials, every 404
    accepted ones. Every other answer says nothing about the credentials.
    """
    if _has_check_room(floors):
        reason = f"room {CHECK_ROOM_ID} exists"
    elif not NUMERIC_ID.fullmatch(str(house_id)):
        reason = "the house ID is not a number"
    else:
        endpoint = f"{base_url.rstrip('/')}/set/json/v1/{house_id}/roomoffset/{CHECK_ROOM_ID}/"
        try:
            await async_post(hass, base_url, endpoint, CHECK_DATA, user, password, status_only=True)
            reason = "HTTP 200"
        except ContromeWriteError as err:
            if err.status == 403:
                return CredentialCheck.INVALID
            if err.status == 404:
                return CredentialCheck.VALID
            reason = f"HTTP {err.status}" if err.status else type(err.__cause__).__name__
        except HomeAssistantError:
            # Refused by the path check, e.g. an address with a query string: nothing was sent
            reason = "the address does not allow a write"
    # Neither the credentials nor the address, which may contain a login
    _LOGGER.warning("The Controme credentials could not be checked (%s)", reason)
    return CredentialCheck.UNVERIFIABLE
