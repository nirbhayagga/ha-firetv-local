"""Keeps track of whether a Fire TV is reachable and which apps it has."""

from __future__ import annotations

from collections.abc import Awaitable
import contextlib
from dataclasses import dataclass, replace
import re
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import App, CannotConnect, FireTVClient, FireTVError, InvalidAuth
from .const import (
    APPS_REFRESH,
    CHOICES_REFRESH,
    CHOICES_RETRY,
    CONF_EXTRA_APPS,
    CONF_HIDDEN_APPS,
    DOMAIN,
    LOGGER,
    SCAN_INTERVAL,
    WATCHDOG_INTERVAL,
)
from .sleep_timer import SleepTimer
from .watchdog import WatchdogClient, WatchdogError


@dataclass
class FireTVData:
    """The entry's coordinators; watchdog is None unless its address is set in the options."""

    tv: FireTVCoordinator
    watchdog: WatchdogCoordinator | None


type FireTVConfigEntry = ConfigEntry[FireTVData]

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
    icons: dict[str, str]  # package -> icon URL, for the apps in Amazon's list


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
        # None until the list is read; time.monotonic() counts from boot, so 0 isn't long ago.
        self._apps_fetched: float | None = None
        # Read along with the app list; empty until the device answers.
        self.status: dict[str, Any] = {}
        self.capabilities: dict[str, Any] = {}
        self.sleep_timer = SleepTimer(
            hass, entry.entry_id, self._sleep_timer_ended, self.async_update_listeners
        )

    @property
    def is_on(self) -> bool:
        return self.data is not None and self.data.reachable and self.assumed_on

    @property
    def sw_version(self) -> str | None:
        """The Fire OS version, e.g. "Fire OS 6.7.1.1 (NS6711/5865)"."""
        version = self.status.get("osVersion")
        return version if isinstance(version, str) and version else None

    @property
    def volume_supported(self) -> bool:
        """False only when the device says so; anything else, including no answer, keeps volume."""
        return self.capabilities.get("isVolumeControlsSupported") is not False

    async def _async_update_data(self) -> FireTVState:
        reachable = await self.client.is_awake()
        fetched = self._apps_fetched
        if reachable and (fetched is None or time.monotonic() - fetched > APPS_REFRESH.total_seconds()):
            try:
                self.amazon_apps = await self.client.apps(wake=False)
                self._apps_fetched = time.monotonic()
            except InvalidAuth as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except CannotConnect:
                pass  # the API isn't running; the next command starts it
            except FireTVError as err:
                LOGGER.debug("Couldn't read the app list: %s", err)
            else:
                await self._read_device()
        if not reachable:
            self.assumed_on = True  # it comes back on by itself, e.g. from the remote
        icons = {a.package: a.icon for a in self.amazon_apps if a.icon}
        return FireTVState(reachable, self._app_names(), icons)

    async def _read_device(self) -> None:
        """Reads the Fire OS build for the device page, and what the device supports. Neither is
        needed, so an error or an empty reply keeps what was read before."""
        try:
            self.status = await self.client.status(wake=False) or self.status
            self.capabilities = await self.client.capabilities(wake=False) or self.capabilities
        except FireTVError as err:
            LOGGER.debug("Couldn't read the device's status or capabilities: %s", err)
        # Until the entities add the device, they pass the version themselves (FireTVEntity).
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(registry, self.config_entry.entry_id):
            if self.sw_version and device.sw_version != self.sw_version:
                registry.async_update_device(device.id, sw_version=self.sw_version)

    async def sleep(self) -> None:
        """Puts the TV to sleep, which also clears the sleep timer."""
        await self.client.press("sleep")
        self.assumed_on = False
        self.sleep_timer.clear()
        self.async_update_listeners()

    async def _sleep_timer_ended(self) -> None:
        """Puts the TV to sleep, unless it's already off. No one's waiting on it, so errors are logged."""
        if not self.is_on:
            return
        try:
            await self.sleep()
        except InvalidAuth:
            self.config_entry.async_start_reauth(self.hass)
        except FireTVError as err:
            LOGGER.warning("The sleep timer couldn't put %s to sleep: %s", self.client.host, err)

    def _app_names(self) -> dict[str, str]:
        hidden = set(self.config_entry.options.get(CONF_HIDDEN_APPS, []))
        apps = {a.name: a.package for a in self.amazon_apps if a.package not in hidden}
        with contextlib.suppress(ValueError):  # the options flow rejects bad lines
            apps.update(parse_extra_apps(self.config_entry.options.get(CONF_EXTRA_APPS, "")))
        return dict(sorted(apps.items(), key=lambda item: item[0].lower()))


@dataclass(frozen=True)
class WatchdogState:
    """The TV's settings as the watchdog has them, and what each can be set to."""

    settings: dict[str, Any]  # home_app, buttons {key: target}, apps [names], remove [names]
    status: dict[str, Any] | None  # reachable, helper, booted, checked; None before its first check
    choices: dict[str, Any]  # targets, buttons, apps, remove


class WatchdogCoordinator(DataUpdateCoordinator[WatchdogState]):
    """Polls the firetv-reclaim watchdog for the TV's settings and health."""

    config_entry: FireTVConfigEntry

    def __init__(self, hass: HomeAssistant, entry: FireTVConfigEntry, client: WatchdogClient) -> None:
        super().__init__(
            hass, LOGGER, config_entry=entry, name=f"{DOMAIN} watchdog", update_interval=WATCHDOG_INTERVAL
        )
        self.client = client
        self._choices: dict[str, Any] = {}
        self._choices_due = 0.0

    async def _async_update_data(self) -> WatchdogState:
        with_choices = time.monotonic() >= self._choices_due
        try:
            data = await self.client.settings(choices=with_choices)
        except WatchdogError as err:
            raise UpdateFailed(f"Watchdog: {err}") from err
        if with_choices:
            choices = data.get("choices") or {}
            complete = bool(choices.get("device"))  # False: the TV was asleep, so no installed apps
            if complete or not self._choices:
                self._choices = choices
            wait = CHOICES_REFRESH if complete else CHOICES_RETRY
            self._choices_due = time.monotonic() + wait.total_seconds()
        return WatchdogState(data.get("settings") or {}, data.get("status"), self._choices)

    async def save(self, **fields: Any) -> None:
        """Changes settings through the watchdog, which applies them within seconds."""
        await self._run(self.client.save(**fields))
        if "buttons" in fields:  # the watchdog drops buttons set back to stock
            fields["buttons"] = {key: target for key, target in fields["buttons"].items() if target}
        # Shown right away, so a second change made before the next poll builds on this one.
        self.async_set_updated_data(replace(self.data, settings={**self.data.settings, **fields}))

    async def apply(self) -> None:
        """Makes the watchdog apply all the settings again now."""
        await self._run(self.client.apply())

    async def _run[T](self, call: Awaitable[T]) -> T:
        try:
            return await call
        except WatchdogError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="watchdog_failed",
                translation_placeholders={"error": str(err)},
            ) from err
