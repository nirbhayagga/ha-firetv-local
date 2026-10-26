"""The screensaver timing the firetv-reclaim watchdog sets on the TV, with Aerial Views installed."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FireTVConfigEntry, WatchdogCoordinator
from .entity import WatchdogEntity, setup_watchdog_platform

PARALLEL_UPDATES = 1

# field: (unit, lowest, highest), as the watchdog accepts them
FIELDS = {
    "screensaver_start_min": (UnitOfTime.MINUTES, 1, 240),
    "screensaver_run_sec": (UnitOfTime.SECONDS, 0, 3600),  # 0: the TV doesn't go to sleep
}


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    def make(watchdog: WatchdogCoordinator) -> list[WatchdogEntity]:
        # An older watchdog doesn't have them
        return [ScreensaverNumber(watchdog, field) for field in FIELDS if field in watchdog.data.settings]

    setup_watchdog_platform(entry, async_add_entities, make)


class ScreensaverNumber(WatchdogEntity, NumberEntity):
    """How long the TV is idle before the screensaver starts, or how long it plays before the TV sleeps."""

    _attr_device_class = NumberDeviceClass.DURATION
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: WatchdogCoordinator, field: str) -> None:
        super().__init__(coordinator, field)
        self._field = field
        self._attr_translation_key = field
        self._attr_native_unit_of_measurement, self._attr_native_min_value, self._attr_native_max_value = (
            FIELDS[field]
        )

    @property
    def available(self) -> bool:
        # The watchdog sets the timing only while it keeps Aerial Views installed.
        return super().available and "aerialviews" in self.settings.get("apps", [])

    @property
    def native_value(self) -> int | None:
        return self.settings.get(self._field)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.save(**{self._field: int(value)})
