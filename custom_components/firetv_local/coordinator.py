"""Keeps track of whether a Fire TV is reachable and which apps it has."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
import contextlib
from dataclasses import dataclass, replace
from datetime import timedelta
import re
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import App, CannotConnect, FireTVClient, FireTVError, InvalidAuth
from .const import (
    APPS_REFRESH,
    CHOICES_REFRESH,
    CHOICES_RETRY,
    CONF_EXTRA_APPS,
    CONF_HIDDEN_APPS,
    DOMAIN,
    LIVE_STATE_MAX_AGE,
    LIVE_STATE_SETTLE,
    LOGGER,
    NATIVE_SLEEP_TIMER_MINUTES,
    SCAN_INTERVAL,
    WAKE_ON_LAN_TIMEOUT,
    WATCHDOG_INTERVAL,
)
from .lan import async_send_magic_packet
from .sleep_timer import SleepTimer
from .watchdog import (
    WatchdogCannotConnect,
    WatchdogClient,
    WatchdogError,
    WatchdogInvalidAuth,
    WatchdogUnknownDevice,
)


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
    # display name -> package, or <package>/<activity> for an app only the watchdog lists
    apps: dict[str, str]
    icons: dict[str, str]  # package or <package>/<activity> -> icon URL


class FireTVCoordinator(DataUpdateCoordinator[FireTVState]):
    """Polls the device without waking it.

    The remote API can't tell whether the screen is on (a sleeping Fire TV stays on the network
    and keeps answering), so power is assumed: off after Home Assistant puts it to sleep, on after
    Home Assistant wakes it or sends a button, and off while it's unreachable. With the watchdog,
    what it last saw over ADB (screen, app, playback) is used instead while it's recent.
    """

    config_entry: FireTVConfigEntry

    def __init__(self, hass: HomeAssistant, entry: FireTVConfigEntry, client: FireTVClient) -> None:
        super().__init__(hass, LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL)
        self.client = client
        self.watchdog: WatchdogCoordinator | None = None  # set when the options have its address
        self.watchdog_first_refresh: asyncio.Task[None] | None = None  # runs while the TV sets up
        self.assumed_on = True
        self._commanded_at = 0.0  # when Home Assistant last turned the TV on or off (time.time())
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
        if self.data is None or not self.data.reachable:
            return False
        if (live := self.live_state()) is not None:
            return live["screen"] != "off"
        return self.assumed_on

    def live_state(self) -> dict[str, Any] | None:
        """What the watchdog last saw on the TV: {"screen": "on" | "screensaver" | "off", "app": package
        or None, "playback": "playing" | "paused" | "idle"}. None without a watchdog, when its reading is
        older than LIVE_STATE_MAX_AGE or than Home Assistant's last power command, or when it didn't
        read the screen (another computer had the TV's ADB connection). See LIVE_STATE_SETTLE."""
        status = self.watchdog.data.status if self.watchdog and self.watchdog.data else None
        if not status or "screen" not in status:
            return None
        checked = status.get("checked") or 0
        if checked < self._commanded_at + LIVE_STATE_SETTLE.total_seconds():
            return None
        if time.time() - checked > LIVE_STATE_MAX_AGE.total_seconds():
            return None
        return status

    def app_name(self, package: str | None) -> str | None:
        """The source name for a package, if it's in the list. A launcher's HDMI shortcuts share its
        package, so its own name wins over them."""
        if not package or not self.data:
            return None
        names = [name for name, target in self.data.apps.items() if target.split("/")[0] == package]
        if not names:
            return None
        return min(names, key=lambda name: (name.startswith("HDMI"), "/" in self.data.apps[name]))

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
        return FireTVState(reachable, self._app_names(), self._icons())

    @callback
    def watchdog_updated(self) -> None:
        """Passes a new watchdog reading on to the TV's entities: its app list, and the live state."""
        if self.data is not None:
            self.data = replace(self.data, apps=self._app_names(), icons=self._icons())
        # When the readings stop (the watchdog goes down, or another computer takes the TV's ADB
        # connection), the state falls back to the last one read, not to a guess from before them.
        if (live := self.live_state()) is not None:
            self.assumed_on = live["screen"] != "off"
        self.async_update_listeners()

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
        """Puts the TV to sleep, which also clears the sleep timer. Nothing is sent when the watchdog
        has just seen the screen off, as that would only start the remote API on a sleeping TV."""
        if (live := self.live_state()) is None or live["screen"] != "off":
            await self.client.press("sleep")
        self.assumed_on = False
        self._commanded_at = time.time()
        self.sleep_timer.clear()
        self.async_update_listeners()

    @property
    def mac(self) -> str | None:
        """The TV's MAC address, the entry's unique ID; None if Home Assistant couldn't read it."""
        return self.config_entry.unique_id

    async def wake(self) -> None:
        """Turns the TV on. From deep sleep, when it's off the network, that takes a Wake-on-LAN
        packet, so the MAC address has to be known."""
        was_reachable = self.data is None or self.data.reachable
        was_on = self.assumed_on
        # Shown as on from the start: waking from deep sleep takes a while, and a second turn-on
        # (or power) sent meanwhile would otherwise wake it again instead of toggling.
        self.assumed_on = True
        self._commanded_at = time.time()
        self._set_reachable(True)
        try:
            woken = False
            if self.mac and not was_reachable:
                await self._wake_on_lan()
                woken = True
            try:
                await self.client.wake()
            except CannotConnect:
                if not self.mac or woken:
                    raise
                await self._wake_on_lan()
                await self.client.wake()
        except CannotConnect:
            self.assumed_on = was_on
            self._set_reachable(was_reachable)
            raise
        self._commanded_at = time.time()
        self._set_reachable(True)  # a poll that ran while the packet was on its way found it off
        self.async_update_listeners()

    @callback
    def _set_reachable(self, reachable: bool) -> None:
        if self.data is not None and self.data.reachable != reachable:
            self.data = replace(self.data, reachable=reachable)
        self.async_update_listeners()

    async def press(self, command: str, hold: float = 0) -> None:
        """Presses a remote button. A TV in deep sleep is off the network, so it's woken first (with
        Wake-on-LAN), as its own remote's buttons do."""
        if self.data is not None and not self.data.reachable and self.mac:
            await self.wake()
        if hold:
            await self.client.press(command, hold)
        else:
            await self.client.press(command)

    async def _wake_on_lan(self) -> None:
        """Sends the packet and waits until the TV answers, or for WAKE_ON_LAN_TIMEOUT."""
        assert self.mac is not None
        await async_send_magic_packet(self.hass, self.mac, self.client.host)
        deadline = time.monotonic() + WAKE_ON_LAN_TIMEOUT.total_seconds()
        while time.monotonic() < deadline:
            if await self.client.is_awake():
                return
            await asyncio.sleep(1)

    async def launch(self, target: str) -> None:
        """Opens a package through the remote API, or a <package>/<activity> from the watchdog's list
        (e.g. a sideloaded app or an HDMI input) through the watchdog."""
        if "/" in target and self.watchdog is not None:
            await self.watchdog.launch(target)
        else:
            await self.client.launch(target.split("/")[0])

    async def launch_url(self, url: str) -> None:
        """Opens a link or a deep link on the TV, through the watchdog (the remote API can't)."""
        if self.watchdog is None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="url_needs_watchdog")
        await self.watchdog.launch_url(url)

    async def set_sleep_timer(self, duration: timedelta, native: bool = False) -> None:
        """Starts the sleep timer. With native, the TV's own timer is set too (through the watchdog,
        which drives the TV's quick menu), and ours only backs it up: when it ends, the TV is asked
        whether its timer is still running before anything is pressed."""
        if native:
            if self.watchdog is None:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="native_timer_needs_watchdog"
                )
            minutes = int(duration.total_seconds() // 60)
            if minutes not in NATIVE_SLEEP_TIMER_MINUTES or duration != timedelta(minutes=minutes):
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="native_timer_length",
                    translation_placeholders={
                        "lengths": ", ".join(str(m) for m in NATIVE_SLEEP_TIMER_MINUTES)
                    },
                )
            await self.watchdog.sleep_timer(minutes)
        self.sleep_timer.start(duration, native)

    async def clear_sleep_timer(self) -> None:
        """Clears the sleep timer, and the TV's own one if it was set with it."""
        native = self.sleep_timer.native
        self.sleep_timer.clear()
        if native and self.watchdog is not None:
            await self.watchdog.sleep_timer(0)

    async def _sleep_timer_ended(self, native: bool) -> None:
        """Puts the TV to sleep, unless it's already off. No one's waiting on it, so errors are logged."""
        if self.watchdog is not None and self.watchdog.data is None and self.watchdog_first_refresh:
            # A timer that ended during a restart: let the watchdog say whether the TV is on first.
            with contextlib.suppress(Exception):
                await asyncio.shield(self.watchdog_first_refresh)
        if native and self.watchdog is not None:
            # The TV's own timer has done it, or was turned off on the TV: nothing to press then.
            # If the watchdog can't say, ours goes ahead as the backup.
            try:
                status = await self.watchdog.client.status()
            except WatchdogError:
                status = None
            if status is not None and status.get("sleep_in") is None:
                return
        if not self.is_on:
            return
        try:
            await self.sleep()
        except InvalidAuth:
            self.config_entry.async_start_reauth(self.hass)
        except FireTVError as err:
            LOGGER.warning("The sleep timer couldn't put %s to sleep: %s", self.client.host, err)

    def extra_watchdog_apps(self) -> list[dict[str, str]]:
        """The watchdog's apps that Amazon's list leaves out: sideloaded apps, and launchers' HDMI
        shortcuts (which share the launcher's package, so they go by <package>/<activity>)."""
        if not self.watchdog or not self.watchdog.data:
            return []
        listed = {a.package for a in self.amazon_apps}
        return [
            app
            for app in self.watchdog.data.apps
            if app["name"].startswith("HDMI") or app["id"].split("/")[0] not in listed
        ]

    def _icons(self) -> dict[str, str]:
        icons = {a.package: a.icon for a in self.amazon_apps if a.icon}
        return icons | {a["id"]: a["icon"] for a in self.extra_watchdog_apps() if a.get("icon")}

    def _app_names(self) -> dict[str, str]:
        # Amazon's apps are hidden by package, the watchdog's by package or <package>/<activity>.
        hidden = set(self.config_entry.options.get(CONF_HIDDEN_APPS, []))
        apps = {a.name: a.package for a in self.amazon_apps if a.package not in hidden}
        for app in self.extra_watchdog_apps():
            hdmi = app["name"].startswith("HDMI")
            if app["id"] not in hidden and (hdmi or app["id"].split("/")[0] not in hidden):
                apps.setdefault(app["name"], app["id"])
        with contextlib.suppress(ValueError):  # the options flow rejects bad lines
            apps.update(parse_extra_apps(self.config_entry.options.get(CONF_EXTRA_APPS, "")))
        return dict(sorted(apps.items(), key=lambda item: item[0].lower()))


@dataclass(frozen=True)
class WatchdogState:
    """The TV's settings as the watchdog has them, and what each can be set to."""

    # home_app, buttons {key: target}, apps [names], remove [names], screensaver_start_min, screensaver_run_sec
    settings: dict[str, Any]
    # reachable, helper, helper_wanted, adb, booted, checked, and while asked, screen, app, playback;
    # None before its first check
    status: dict[str, Any] | None
    choices: dict[str, Any]  # targets, buttons, apps, remove
    apps: list[dict[str, str]]  # the TV's launchable apps: id (<package>/<activity>), name, icon


class WatchdogCoordinator(DataUpdateCoordinator[WatchdogState]):
    """Polls the firetv-reclaim watchdog for the TV's settings and health."""

    config_entry: FireTVConfigEntry

    def __init__(self, hass: HomeAssistant, entry: FireTVConfigEntry, client: WatchdogClient) -> None:
        super().__init__(
            hass, LOGGER, config_entry=entry, name=f"{DOMAIN} watchdog", update_interval=WATCHDOG_INTERVAL
        )
        self.client = client
        self._choices: dict[str, Any] = {}
        self._apps: list[dict[str, str]] = []
        self._choices_due = 0.0
        # Fields saved since the last poll began, and when: a poll that was already running when
        # they were saved brings back their old values, so they're kept on top of it.
        self._saved: dict[str, Any] = {}
        self._saved_at = 0.0

    async def _async_update_data(self) -> WatchdogState:
        started = time.monotonic()
        with_choices = started >= self._choices_due
        try:
            data = await self.client.settings(choices=with_choices)
        except WatchdogError as err:
            self._issues(err)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="watchdog_update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        self._issues(None)
        settings = data.get("settings") or {}
        if started < self._saved_at:
            settings = {**settings, **self._saved}
        else:
            self._saved = {}
        if with_choices:
            choices = data.get("choices") or {}
            complete = bool(choices.get("device"))  # False: the TV was asleep, so no installed apps
            if complete or not self._choices:
                self._choices = choices
            if complete:
                with contextlib.suppress(WatchdogError):  # an older watchdog, or the TV went to sleep
                    self._apps = await self.client.apps() or self._apps
            wait = CHOICES_REFRESH if complete else CHOICES_RETRY
            self._choices_due = time.monotonic() + wait.total_seconds()
        return WatchdogState(settings, data.get("status"), self._choices, self._apps)

    ISSUES = (
        ("watchdog_unknown_device", WatchdogUnknownDevice),
        ("watchdog_invalid_auth", WatchdogInvalidAuth),
    )

    @staticmethod
    @callback
    def clear_issues(hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Drops the entry's repair notices: the watchdog was taken out of its options, or the entry removed."""
        for key, _ in WatchdogCoordinator.ISSUES:
            ir.async_delete_issue(hass, DOMAIN, f"{key}_{entry.entry_id}")

    @callback
    def _issues(self, error: WatchdogError | None) -> None:
        """A repair notice while the watchdog doesn't know the TV (e.g. its address changed) or the
        password is wrong: a poll can't fix either, so they'd otherwise only show in the log."""
        entry = self.config_entry
        for key, kind in self.ISSUES:
            issue_id = f"{key}_{entry.entry_id}"
            if isinstance(error, kind):
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key=key,
                    translation_placeholders={"title": entry.title, "device": self.client.device},
                )
            else:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    async def save(self, **fields: Any) -> None:
        """Changes settings through the watchdog, which applies them within seconds."""
        await self._run(self.client.save(**fields))
        if "buttons" in fields:  # the watchdog drops buttons set back to stock
            fields["buttons"] = {key: target for key, target in fields["buttons"].items() if target}
        self._saved.update(fields)
        self._saved_at = time.monotonic()
        # Shown right away, so a second change made before the next poll builds on this one.
        self.async_set_updated_data(replace(self.data, settings={**self.data.settings, **fields}))

    async def apply(self) -> None:
        """Makes the watchdog apply all the settings again now."""
        await self._run(self.client.apply())

    async def update(self) -> None:
        """Makes the watchdog install newer releases of the apps it installed."""
        await self._run(self.client.update())

    async def launch(self, app: str) -> None:
        await self._run(self.client.launch(app))

    async def sleep_timer(self, minutes: int) -> None:
        await self._run(self.client.sleep_timer(minutes))

    async def launch_url(self, url: str) -> None:
        await self._run(self.client.launch_url(url))

    async def restart_remote(self) -> None:
        await self._run(self.client.restart_remote())

    async def _run[T](self, call: Awaitable[T]) -> T:
        try:
            return await call
        except WatchdogError as err:
            if isinstance(err, WatchdogCannotConnect):
                key = "watchdog_cannot_connect"
            elif isinstance(err, WatchdogInvalidAuth):
                key = "watchdog_invalid_auth"
            elif isinstance(err, WatchdogUnknownDevice):
                key = "watchdog_unknown_device"
            else:
                key = "watchdog_failed"
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=key,
                translation_placeholders={"error": str(err), "device": self.client.device},
            ) from err
