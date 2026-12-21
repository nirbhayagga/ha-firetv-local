"""Client for the firetv-reclaim watchdog, which keeps each Fire TV's Home button, remote buttons and apps.

The watchdog (github.com/nirbhayagga/firetv-reclaim) runs on a server with ADB access to the TVs and
applies their settings. Its phone page's requests read and change those settings.
"""

from __future__ import annotations

import base64
from typing import Any

import aiohttp

# Seconds to wait for an answer. Reading the TV's apps or choices over ADB takes a few seconds, and
# longer when it has just woken; the sleep timer walks Amazon's quick menu step by step (about 10 s,
# twice that when a running timer is turned off first); the other requests only read or write a file.
TIMEOUT = 10
ADB_TIMEOUT = 60
MENU_TIMEOUT = 45


class WatchdogError(Exception):
    """The watchdog refused a request; the message says why."""


class WatchdogCannotConnect(WatchdogError):
    """The watchdog didn't answer."""


class WatchdogInvalidAuth(WatchdogError):
    """The watchdog's password (REMOTE_PASSWORD) is wrong."""


class WatchdogUnknownDevice(WatchdogError):
    """The watchdog doesn't look after this TV: it isn't in its DEVICES."""


class WatchdogClient:
    """Reads and changes one TV's settings through the watchdog."""

    def __init__(self, session: aiohttp.ClientSession, url: str, password: str, device: str) -> None:
        self._session = session
        self._url = url.rstrip("/")
        # The watchdog asks for a password only (REMOTE_PASSWORD); the user name is ignored.
        token = base64.b64encode(f"homeassistant:{password}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}"} if password else {}
        self.device = device  # ip:port, as in the watchdog's DEVICES

    async def _post(
        self, path: str, body: dict[str, Any] | None = None, wait: float = TIMEOUT
    ) -> dict[str, Any]:
        try:
            async with self._session.post(
                self._url + path,
                json={"device": self.device, **(body or {})},
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=wait),
            ) as res:
                if res.status == 401:
                    raise WatchdogInvalidAuth("wrong password")
                status = res.status
                try:
                    data = await res.json(content_type=None)
                except ValueError:
                    data = None
        except TimeoutError as err:
            raise WatchdogCannotConnect("no answer in time") from err
        except aiohttp.ClientConnectorError as err:
            # Its text names the host and port; the OS's reason ("Connection refused") is enough.
            reason = getattr(err.os_error, "strerror", None) or "connection failed"
            raise WatchdogCannotConnect(reason) from err
        except aiohttp.ClientError as err:
            raise WatchdogCannotConnect(str(err) or type(err).__name__) from err
        if not isinstance(data, dict):
            raise WatchdogError(f"unexpected reply (HTTP {status})")
        if status == 400 and data.get("error") == "unknown device":
            raise WatchdogUnknownDevice(self.device)
        if status >= 400:
            raise WatchdogError(data.get("error") or f"HTTP {status}")
        return data

    async def settings(self, choices: bool = True) -> dict[str, Any]:
        """{"settings": ..., "status": ..., "choices": ...}; choices read the TV over ADB, so ask rarely."""
        return await self._post("/settings", {"choices": choices}, ADB_TIMEOUT if choices else TIMEOUT)

    async def save(self, **fields: Any) -> dict[str, Any]:
        """Changes home_app, buttons, apps or remove; the watchdog applies them within seconds."""
        return await self._post("/settings/save", fields)

    async def apply(self) -> None:
        """Makes the watchdog apply all settings again now."""
        await self._post("/settings/apply")

    async def update(self) -> None:
        """Makes the watchdog install newer releases of the apps it keeps installed."""
        await self._post("/settings/update")

    async def apps(self) -> list[dict[str, str]]:
        """The TV's launchable apps, read over ADB, so sideloaded apps and launchers' HDMI shortcuts
        are there too: [{"id": "<package>/<activity>", "name": ..., "icon": URL or ""}]."""
        data = await self._post("/apps", wait=ADB_TIMEOUT)
        return [
            app
            for app in data.get("apps") or []
            if isinstance(app, dict) and isinstance(app.get("id"), str) and isinstance(app.get("name"), str)
        ]

    async def status(self) -> dict[str, Any]:
        """{"paired": whether the watchdog is paired with the TV's remote API, "keyboard": ...,
        "sleep_in": seconds until the TV's own sleep timer fires, read over ADB, or None}"""
        return await self._post("/status")

    async def sleep_timer(self, minutes: int) -> dict[str, Any]:
        """Sets the TV's own sleep timer through its quick menu, or turns it off with 0. The watchdog
        drives the menu with the remote API, so it has to be paired with the TV."""
        return await self._post("/sleeptimer", {"minutes": minutes}, MENU_TIMEOUT)

    async def launch(self, app: str) -> None:
        """Opens a package or <package>/<activity> over ADB."""
        await self._post("/launch", {"id": app}, ADB_TIMEOUT)

    async def launch_url(self, url: str, package: str | None = None) -> None:
        """Opens a link or a deep link in the app that handles it (or in package), over ADB."""
        body: dict[str, Any] = {"url": url}
        if package:
            body["id"] = package
        await self._post("/launch", body, ADB_TIMEOUT)

    async def restart_remote(self) -> None:
        """Restarts the TV's remote API, which sometimes stops answering until it's restarted."""
        await self._post("/restart-remote", wait=ADB_TIMEOUT)
