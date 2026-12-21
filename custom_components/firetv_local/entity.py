"""Shared entity code for Fire TV Local."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.const import CONF_HOST, EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import CannotConnect, FireTVError, InvalidAuth
from .const import DOMAIN
from .coordinator import FireTVConfigEntry, FireTVCoordinator, WatchdogCoordinator


class FireTVEntity(CoordinatorEntity[FireTVCoordinator]):
    """A Fire TV entity; its power state is assumed unless the watchdog has just read it (see
    FireTVCoordinator)."""

    _attr_has_entity_name = True
    _attr_assumed_state = True

    def __init__(self, coordinator: FireTVCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        # Built in one go: DeviceInfo became a dataclass that warns when its keys are set afterwards.
        extra: dict[str, Any] = {}
        if coordinator.mac:
            extra["connections"] = {(CONNECTION_NETWORK_MAC, coordinator.mac)}
        if coordinator.sw_version:  # left out when unknown, so it doesn't clear one read earlier
            extra["sw_version"] = coordinator.sw_version
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Amazon",
            model="Fire TV",
            **extra,
        )
        self._host = entry.data[CONF_HOST]

    @property
    def assumed_state(self) -> bool:
        return self._attr_assumed_state and self.coordinator.live_state() is None

    def _package(self, app: str) -> str:
        """The package (or <package>/<activity>) for an app name, or the value itself if it's one."""
        apps = self.coordinator.data.apps if self.coordinator.data else {}
        if app in apps:
            return apps[app]
        if "." in app and " " not in app:
            return app
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_app",
            translation_placeholders={"app": app},
        )

    async def _call[T](self, call: Awaitable[T], turns_on: bool = True) -> T:
        """Runs a client call, turning its errors into Home Assistant errors."""
        try:
            result = await call
        except InvalidAuth as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="invalid_auth") from err
        except CannotConnect as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"host": self._host, "error": str(err)},
            ) from err
        except FireTVError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="request_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        if turns_on and not self.coordinator.assumed_on:
            self.coordinator.assumed_on = True
            self.coordinator.async_update_listeners()
        return result

    async def _sleep(self) -> None:
        await self._call(self.coordinator.sleep(), turns_on=False)

    async def _wake(self) -> None:
        await self._call(self.coordinator.wake())

    async def _press(self, command: str, hold: float = 0) -> None:
        await self._call(self.coordinator.press(command, hold))


class WatchdogEntity(CoordinatorEntity[WatchdogCoordinator]):
    """A setting or health reading from the firetv-reclaim watchdog, on the same device as the TV."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: WatchdogCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        # The name too: on Home Assistant 2025.9 an entity added before the TV's own entities would
        # otherwise get an entity ID with "none" where the device name goes.
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title)

    @property
    def settings(self) -> dict[str, Any]:
        return self.coordinator.data.settings


def setup_watchdog_platform(
    entry: FireTVConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    make: Callable[[WatchdogCoordinator], list[WatchdogEntity]],
) -> None:
    """Adds a platform's watchdog entities, and new ones (e.g. a newly listed app) as they appear."""
    watchdog = entry.runtime_data.watchdog
    if watchdog is None:
        return
    known: set[str | None] = set()
    seen: tuple[Any, ...] | None = None

    @callback
    def add_new() -> None:
        nonlocal seen
        if not watchdog.data:
            return
        # Only when what decides the entities (the choices, the settings' fields) has changed, not
        # on every poll.
        data = watchdog.data
        current = (data.choices, frozenset(data.settings), frozenset(data.status or ()))
        if current == seen:
            return
        seen = current
        entities = [e for e in make(watchdog) if e.unique_id not in known]
        known.update(e.unique_id for e in entities)
        if entities:
            async_add_entities(entities)

    add_new()
    entry.async_on_unload(watchdog.async_add_listener(add_new))
