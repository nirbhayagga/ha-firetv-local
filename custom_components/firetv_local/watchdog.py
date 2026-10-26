"""Client for the firetv-reclaim watchdog, which keeps each Fire TV's Home button, remote buttons and apps.

The watchdog (github.com/nirbhayagga/firetv-reclaim) runs on a server with ADB access to the TVs and
applies their settings. Its phone page's requests read and change those settings.
"""

from __future__ import annotations

import base64
from typing import Any

import aiohttp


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

    async def _post(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            async with self._session.post(
                self._url + path,
                json={"device": self.device, **(body or {})},
                headers=self._headers,
                # Reading the TV's apps over ADB takes a few seconds.
                timeout=aiohttp.ClientTimeout(total=60),
            ) as res:
                if res.status == 401:
                    raise WatchdogInvalidAuth("wrong password")
                status = res.status
                try:
                    data = await res.json(content_type=None)
                except ValueError:
                    data = None
        except (aiohttp.ClientError, TimeoutError) as err:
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
        return await self._post("/settings", {"choices": choices})

    async def save(self, **fields: Any) -> dict[str, Any]:
        """Changes home_app, buttons, apps or remove; the watchdog applies them within seconds."""
        return await self._post("/settings/save", fields)

    async def apply(self) -> None:
        """Makes the watchdog apply all settings again now."""
        await self._post("/settings/apply")

    async def apps(self) -> list[dict[str, str]]:
        """The TV's launchable apps, read over ADB, so sideloaded apps and launchers' HDMI shortcuts
        are there too: [{"id": "<package>/<activity>", "name": ..., "icon": URL or ""}]."""
        data = await self._post("/apps")
        return [
            app
            for app in data.get("apps") or []
            if isinstance(app, dict) and isinstance(app.get("id"), str) and isinstance(app.get("name"), str)
        ]

    async def launch(self, app: str) -> None:
        """Opens a package or <package>/<activity> over ADB."""
        await self._post("/launch", {"id": app})
