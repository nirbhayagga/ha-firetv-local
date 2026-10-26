"""Client for a Fire TV's local remote API, the one Amazon's Fire TV phone app uses.

The API listens on HTTPS port 8080 (self-signed certificate) only after it's started through the
device's DIAL service on port 8009. Pairing shows a PIN on the TV and returns a client token; no
Amazon account or internet connection is involved.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import json
from typing import Any
from urllib.parse import quote

import aiohttp

API_PORT = 8080
DIAL_PORT = 8009
API_KEY = "0987654321"  # the same on every Fire TV
REQUEST_TIMEOUT = 8
WAKE_TIMEOUT = 15

# Remote buttons sent as a key-down and key-up pair, so they can be held down between the two.
HELD_KEYS = {
    "up": "dpad_up",
    "down": "dpad_down",
    "left": "dpad_left",
    "right": "dpad_right",
    "select": "select",
    "menu": "menu",
    "volume_up": "volume_up",
    "volume_down": "volume_down",
}
# Remote buttons sent as one request.
TAP_KEYS = {"home": "home", "back": "back", "mute": "mute", "guide": "epg", "sleep": "sleep"}
# Media actions; "play" toggles play/pause, and is Next/Go on Amazon's on-screen keyboard.
MEDIA_KEYS = {"play_pause": "play", "pause": "pause"}
# Media scans, by direction. The body is the one most other clients send: a press is keyDownUp, and a
# hold is keyDown and keyUp. Others send durationInSeconds, which kept scanning on a Fire OS 8 stick and
# was refused with "backward". Unverified on Fire OS 6.
SCAN_KEYS = {"rewind": "back", "fast_forward": "forward"}
COMMANDS = (*HELD_KEYS, *TAP_KEYS, *MEDIA_KEYS, *SCAN_KEYS)


class FireTVError(Exception):
    """The Fire TV refused a request."""


class CannotConnect(FireTVError):
    """The Fire TV is off, asleep, or its remote API isn't answering."""


class InvalidAuth(FireTVError):
    """The Fire TV no longer accepts the pairing token."""


class InvalidPin(FireTVError):
    """The PIN didn't match the one on the TV."""


class PinScreenDisabled(FireTVError):
    """Amazon's PIN screen app (com.amazon.storm.lightning.tutorial) is disabled on the device."""


@dataclass(frozen=True)
class App:
    """An app from Amazon's app list."""

    package: str
    name: str
    icon: str | None


class FireTVClient:
    """Talks to one Fire TV."""

    def __init__(self, session: aiohttp.ClientSession, host: str, token: str | None = None) -> None:
        self._session = session
        self.host = host
        self.token = token

    async def is_awake(self) -> bool:
        """Whether the device answers on its DIAL port, which doesn't start the remote API."""
        try:
            async with self._session.get(
                f"http://{self.host}:{DIAL_PORT}/apps/FireTVRemote",
                timeout=aiohttp.ClientTimeout(total=5),
            ) as res:
                return res.status == 200
        except (aiohttp.ClientError, TimeoutError):
            return False

    async def wake(self) -> None:
        """Starts the remote API and waits until it listens."""
        try:
            async with self._session.post(
                f"http://{self.host}:{DIAL_PORT}/apps/FireTVRemote",
                data=b"",
                headers={"Content-Type": "text/plain"},
                timeout=aiohttp.ClientTimeout(total=5),
            ):
                pass
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CannotConnect(f"{self.host} isn't answering: {err}") from err
        loop = asyncio.get_running_loop()
        deadline = loop.time() + WAKE_TIMEOUT
        while loop.time() < deadline:
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection(self.host, API_PORT), 1)
            except (OSError, TimeoutError):
                await asyncio.sleep(0.5)
                continue
            writer.close()
            await writer.wait_closed()
            return
        raise CannotConnect(f"the remote API on {self.host} didn't start")

    async def request(
        self, method: str, path: str, body: Any = None, auth: bool = True, wake: bool = True
    ) -> Any:
        """Returns the parsed reply. If the remote API isn't listening, it's started first when
        wake is set; starting it also turns the screen on."""
        try:
            return await self._request(method, path, body, auth)
        except aiohttp.ClientConnectorError as err:
            if not wake:
                raise CannotConnect(f"the remote API on {self.host} isn't running") from err
            await self.wake()
        try:
            return await self._request(method, path, body, auth)
        except aiohttp.ClientConnectorError as err:
            raise CannotConnect(f"the remote API on {self.host} isn't answering") from err

    async def _request(self, method: str, path: str, body: Any, auth: bool) -> Any:
        headers = {"X-Api-Key": API_KEY, "Content-Type": "application/json; charset=utf-8"}
        if auth:
            headers["X-Client-Token"] = self.token or ""
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
        try:
            async with self._session.request(
                method,
                f"https://{self.host}:{API_PORT}{path}",
                data=data,
                headers=headers,
                ssl=False,  # self-signed
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as res:
                raw = await res.read()
                status = res.status
        except aiohttp.ClientConnectorError:
            raise
        except TimeoutError as err:
            # The API server sometimes stops answering until the device restarts it.
            raise CannotConnect(f"{self.host} didn't answer in time") from err
        except aiohttp.ClientError as err:
            raise CannotConnect(f"{self.host}: {err}") from err
        try:
            reply = json.loads(raw) if raw else None
        except ValueError:
            reply = raw.decode("utf-8", "replace")
        if auth and status in (401, 403):
            raise InvalidAuth("the Fire TV no longer accepts this pairing")
        if not 200 <= status < 300:
            detail = reply.get("description") if isinstance(reply, dict) else reply
            if "ActivityNotFound" in str(detail):
                raise PinScreenDisabled(str(detail))
            raise FireTVError(f"{status}: {str(detail)[:200]}")
        return reply

    async def show_pin(self, name: str) -> None:
        """Shows a pairing PIN on the TV."""
        await self.request("POST", "/v1/FireTV/pin/display", {"friendlyName": name}, auth=False)

    async def verify_pin(self, pin: str) -> str:
        """Returns the client token for the PIN on the TV, and keeps it."""
        token = None
        for _ in range(3):
            reply = await self.request("POST", "/v1/FireTV/pin/verify", {"pin": pin}, auth=False)
            token = reply.get("description") if isinstance(reply, dict) else None
            if token != "OK":  # "OK" means the token isn't ready yet
                break
            await asyncio.sleep(1)
        if not token or token == "OK":
            raise InvalidPin
        self.token = token
        return token

    async def status(self, wake: bool = True) -> dict[str, Any]:
        """{"osVersion": the Fire OS build number, e.g. "0033018557316", "platformType": "android",
        "turnstileVersion": the remote API's version}"""
        reply = await self.request("GET", "/v1/FireTV/status", wake=wake)
        return reply if isinstance(reply, dict) else {}

    async def properties(self, wake: bool = True) -> dict[str, Any]:
        """What the device says it supports, e.g. {"volumeSupport": "NotSupported" | "MaybeSupported" |
        "Supported", "powerSupport": ..., "platformType": "android"}. Seen on Fire OS 7 and 8 sticks;
        unverified on Fire OS 6."""
        reply = await self.request("GET", "/v1/FireTV/properties", wake=wake)
        return reply if isinstance(reply, dict) else {}

    async def press(self, command: str, hold: float = 0) -> None:
        """Presses a remote button from COMMANDS. hold keeps one from HELD_KEYS or SCAN_KEYS down
        that many seconds; the others are a single request, so they're just pressed."""
        if command in HELD_KEYS:
            path = "/v1/FireTV?action=" + HELD_KEYS[command]
            await self._hold(path, lambda action: {"keyActionType": action}, hold)
        elif command in TAP_KEYS:
            await self.request("POST", "/v1/FireTV?action=" + TAP_KEYS[command])
        elif command in MEDIA_KEYS:
            await self.request("POST", "/v1/media?action=" + MEDIA_KEYS[command])
        elif command in SCAN_KEYS:
            direction = SCAN_KEYS[command]

            def scan(action: str) -> dict[str, Any]:
                return {"direction": direction, "keyAction": {"keyActionType": action}}

            if hold:
                await self._hold("/v1/media?action=scan", scan, hold)
            else:
                await self.request("POST", "/v1/media?action=scan", scan("keyDownUp"))
        else:
            raise ValueError(f"unknown command {command}")

    async def _hold(self, path: str, body: Callable[[str], dict[str, Any]], hold: float) -> None:
        """Sends a key-down, waits hold seconds, and sends the key-up."""
        await self.request("POST", path, body("keyDown"))
        try:
            if hold:
                await asyncio.sleep(hold)
        finally:  # also when the wait is cancelled, so the key isn't left down
            await self.request("POST", path, body("keyUp"))

    async def keyboard(self) -> dict[str, Any]:
        """{"state": "hidden" | "visible" | "text", "text": ...}"""
        return await self.request("GET", "/v1/FireTV/keyboard") or {}

    async def set_text(self, text: str) -> None:
        """Replaces the text in the open text box."""
        await self.request("POST", "/v1/FireTV/keyboard", {"text": text})

    async def apps(self, wake: bool = True) -> list[App]:
        """Apps Amazon's list marks installed: Appstore apps, not sideloaded ones. The mark can be
        out of date."""
        reply = await self.request("GET", "/v1/FireTV/appsV2", wake=wake) or []
        if isinstance(reply, dict):
            reply = next((v for v in reply.values() if isinstance(v, list)), [])
        apps = [
            App(a["appId"], a.get("name") or a["appId"], a.get("tvIconArt") or None)
            for a in reply
            if a.get("appId") and a.get("isInstalled") and not a.get("isShortcutApp")
        ]
        return sorted(apps, key=lambda a: a.name.lower())

    async def launch(self, package: str) -> None:
        await self.request("POST", "/v1/FireTV/app/" + quote(package, safe=""))
