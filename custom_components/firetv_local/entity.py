"""Shared entity code for Fire TV Local."""

from __future__ import annotations

from collections.abc import Awaitable

from homeassistant.const import CONF_HOST
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import CannotConnect, FireTVError, InvalidAuth
from .const import DOMAIN
from .coordinator import FireTVCoordinator


class FireTVEntity(CoordinatorEntity[FireTVCoordinator]):
    """A Fire TV entity; its power state is assumed (see FireTVCoordinator)."""

    _attr_has_entity_name = True
    _attr_assumed_state = True

    def __init__(self, coordinator: FireTVCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Amazon",
            model="Fire TV",
        )
        self._host = entry.data[CONF_HOST]

    def _package(self, app: str) -> str:
        """The package for an app name, or the value itself if it's a package name."""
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
        await self._call(self.coordinator.client.press("sleep"), turns_on=False)
        self.coordinator.assumed_on = False
        self.coordinator.async_update_listeners()

    async def _wake(self) -> None:
        await self._call(self.coordinator.client.wake())
