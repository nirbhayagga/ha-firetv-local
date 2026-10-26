"""Apps the firetv-reclaim watchdog keeps installed (APPS) or removed (REMOVE) on the TV."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FireTVConfigEntry, WatchdogCoordinator
from .entity import WatchdogEntity, setup_watchdog_platform

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    def make(watchdog: WatchdogCoordinator) -> list[WatchdogEntity]:
        choices = watchdog.data.choices
        # Whether an app is on the TV decides whether its switch starts out enabled, and that's only
        # known once the TV has been read (while asleep it can't be), so the rest wait for that.
        installed = set(watchdog.data.settings.get("apps", []))
        return [
            AppSwitch(watchdog, field, app)
            for field in ("apps", "remove")
            for app in choices.get(field, [])
            if choices.get("device") or field == "remove" or app["value"] in installed
        ]

    setup_watchdog_platform(entry, async_add_entities, make)


class AppSwitch(WatchdogEntity, SwitchEntity):
    """On: the watchdog installs the app (field "apps"), or uninstalls it (field "remove")."""

    def __init__(self, coordinator: WatchdogCoordinator, field: str, app: dict[str, Any]) -> None:
        kind = "install" if field == "apps" else "remove"
        super().__init__(coordinator, f"{kind}_{app['value']}")
        self._field = field
        self._app = app["value"]
        self._attr_translation_key = f"{kind}_app"
        self._attr_translation_placeholders = {"app": app["name"]}
        # The catalog is long; apps not on the TV start out hidden.
        self._attr_entity_registry_enabled_default = (
            field == "remove" or self.is_on or bool(app.get("installed"))
        )

    @property
    def is_on(self) -> bool:
        return self._app in self.settings.get(self._field, [])

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.save(**{self._field: [*self.settings.get(self._field, []), self._app]})

    async def async_turn_off(self, **kwargs: Any) -> None:
        names = [name for name in self.settings.get(self._field, []) if name != self._app]
        await self.coordinator.save(**{self._field: names})
