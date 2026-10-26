"""Makes the firetv-reclaim watchdog apply the TV's settings again, or update its apps."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FireTVConfigEntry, WatchdogCoordinator
from .entity import WatchdogEntity, setup_watchdog_platform

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_watchdog_platform(
        entry, async_add_entities, lambda watchdog: [ApplyButton(watchdog), UpdateAppsButton(watchdog)]
    )


class ApplyButton(WatchdogEntity, ButtonEntity):
    _attr_translation_key = "apply"

    def __init__(self, coordinator: WatchdogCoordinator) -> None:
        super().__init__(coordinator, "apply")

    async def async_press(self) -> None:
        await self.coordinator.apply()


class UpdateAppsButton(WatchdogEntity, ButtonEntity):
    """Installs newer releases of the apps the watchdog keeps installed (its log says which)."""

    _attr_translation_key = "update_apps"

    def __init__(self, coordinator: WatchdogCoordinator) -> None:
        super().__init__(coordinator, "update_apps")

    async def async_press(self) -> None:
        await self.coordinator.update()
