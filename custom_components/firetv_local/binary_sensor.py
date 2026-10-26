"""Whether Home and the remote's buttons open your choices: the watchdog's helper is running."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FireTVConfigEntry, WatchdogCoordinator
from .entity import WatchdogEntity, setup_watchdog_platform

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_watchdog_platform(entry, async_add_entities, lambda watchdog: [HelperSensor(watchdog)])


class HelperSensor(WatchdogEntity, BinarySensorEntity):
    _attr_translation_key = "home_redirect"
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: WatchdogCoordinator) -> None:
        super().__init__(coordinator, "home_redirect")

    @property
    def is_on(self) -> bool | None:
        """Unknown while the TV is asleep, or while another computer holds its ADB connection, and
        when no helper is wanted (nothing is set to open, as in the watchdog's minimal preset)."""
        status = self.coordinator.data.status
        if not status or not status.get("reachable") or status.get("helper_wanted") is False:
            return None
        return status.get("helper")
