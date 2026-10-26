"""When the sleep timer ends, and when the TV last booted, as the firetv-reclaim watchdog saw it."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FireTVConfigEntry, FireTVCoordinator, WatchdogCoordinator
from .entity import FireTVEntity, WatchdogEntity, setup_watchdog_platform

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([SleepTimerEndsSensor(entry.runtime_data.tv)])
    setup_watchdog_platform(entry, async_add_entities, lambda watchdog: [LastBootSensor(watchdog)])


class LastBootSensor(WatchdogEntity, SensorEntity):
    """Kept while the TV is asleep, when the watchdog can't read it."""

    _attr_translation_key = "last_boot"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: WatchdogCoordinator) -> None:
        super().__init__(coordinator, "last_boot")
        self._read()

    def _read(self) -> None:
        if booted := (self.coordinator.data.status or {}).get("booted"):
            self._attr_native_value = datetime.fromtimestamp(booted, UTC)

    @callback
    def _handle_coordinator_update(self) -> None:
        self._read()
        super()._handle_coordinator_update()


class SleepTimerEndsSensor(FireTVEntity, SensorEntity):
    """When the sleep timer puts the TV to sleep; unknown while it's off."""

    _attr_translation_key = "sleep_timer_ends"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_assumed_state = False

    def __init__(self, coordinator: FireTVCoordinator) -> None:
        super().__init__(coordinator, "sleep_timer_ends")

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.sleep_timer.ends
