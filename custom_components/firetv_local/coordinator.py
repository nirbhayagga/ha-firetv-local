"""Keeps track of whether a Fire TV is reachable and which apps it has."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
import re
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import App, CannotConnect, FireTVClient, FireTVError, InvalidAuth
from .const import APPS_REFRESH, CONF_EXTRA_APPS, CONF_HIDDEN_APPS, DOMAIN, LOGGER, SCAN_INTERVAL

type FireTVConfigEntry = ConfigEntry[FireTVCoordinator]

PACKAGE = re.compile(r"[A-Za-z][\w]*(\.[A-Za-z_][\w]*)+")


def parse_extra_apps(text: str) -> dict[str, str]:
    """Reads "Name = package" lines into {name: package}; raises ValueError on a bad line."""
    apps = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        name, sep, package = (part.strip() for part in line.partition("="))
        if not sep or not name or not PACKAGE.fullmatch(package):
            raise ValueError(line)
        apps[name] = package
    return apps


@dataclass(frozen=True)
class FireTVState:
    """What the entities show."""

    reachable: bool
    apps: dict[str, str]  # display name -> package


class FireTVCoordinator(DataUpdateCoordinator[FireTVState]):
    """Polls the device without waking it.

    The remote API can't tell whether the screen is on (a sleeping Fire TV stays on the network
    and keeps answering), so power is assumed: off after Home Assistant puts it to sleep, on after
    Home Assistant wakes it or sends a button, and off while it's unreachable.
    """

    config_entry: FireTVConfigEntry

    def __init__(self, hass: HomeAssistant, entry: FireTVConfigEntry, client: FireTVClient) -> None:
        super().__init__(hass, LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL)
        self.client = client
        self.assumed_on = True
        self.amazon_apps: list[App] = []
        self._apps_fetched = 0.0

    @property
    def is_on(self) -> bool:
        return self.data is not None and self.data.reachable and self.assumed_on

    async def _async_update_data(self) -> FireTVState:
        reachable = await self.client.is_awake()
        if reachable and time.monotonic() - self._apps_fetched > APPS_REFRESH.total_seconds():
            try:
                self.amazon_apps = await self.client.apps(wake=False)
                self._apps_fetched = time.monotonic()
            except InvalidAuth as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except CannotConnect:
                pass  # the API isn't running; the next command starts it
            except FireTVError as err:
                LOGGER.debug("Couldn't read the app list: %s", err)
        if not reachable:
            self.assumed_on = True  # it comes back on by itself, e.g. from the remote
        return FireTVState(reachable, self._app_names())

    def _app_names(self) -> dict[str, str]:
        hidden = set(self.config_entry.options.get(CONF_HIDDEN_APPS, []))
        apps = {a.name: a.package for a in self.amazon_apps if a.package not in hidden}
        with contextlib.suppress(ValueError):  # the options flow rejects bad lines
            apps.update(parse_extra_apps(self.config_entry.options.get(CONF_EXTRA_APPS, "")))
        return dict(sorted(apps.items(), key=lambda item: item[0].lower()))
