"""What the Home button and the remote's buttons open, set through the firetv-reclaim watchdog."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FireTVConfigEntry, WatchdogCoordinator
from .entity import WatchdogEntity, setup_watchdog_platform

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    def make(watchdog: WatchdogCoordinator) -> list[WatchdogEntity]:
        buttons = watchdog.data.choices.get("buttons", [])
        return [HomeAppSelect(watchdog), *(ButtonSelect(watchdog, b["key"], b["name"]) for b in buttons)]

    setup_watchdog_platform(entry, async_add_entities, make)


class TargetSelect(WatchdogEntity, SelectEntity):
    """An app, an HDMI input, or what the button normally does; the watchdog lists the choices."""

    _stock = "Stock"

    def _value(self) -> str:
        raise NotImplementedError

    async def _set(self, value: str) -> None:
        raise NotImplementedError

    def _targets(self) -> dict[str, str]:
        """Option -> the value the watchdog stores."""
        targets = {self._stock: ""}
        for target in self.coordinator.data.choices.get("targets", []):
            name = (
                target["name"] if target["name"] not in targets else f"{target['name']} ({target['value']})"
            )
            targets[name] = target["value"]
        if (value := self._value()) and value not in targets.values():
            targets[value] = value
        return targets

    @property
    def options(self) -> list[str]:
        return list(self._targets())

    @property
    def current_option(self) -> str | None:
        value = self._value()
        return next((name for name, target in self._targets().items() if target == value), None)

    async def async_select_option(self, option: str) -> None:
        await self._set(self._targets()[option])


class HomeAppSelect(TargetSelect):
    _attr_translation_key = "home_app"
    _stock = "Amazon home"

    def __init__(self, coordinator: WatchdogCoordinator) -> None:
        super().__init__(coordinator, "home_app")

    def _value(self) -> str:
        return self.settings.get("home_app", "")

    async def _set(self, value: str) -> None:
        await self.coordinator.save(home_app=value)


class ButtonSelect(TargetSelect):
    _attr_icon = "mdi:remote"

    def __init__(self, coordinator: WatchdogCoordinator, key: str, name: str) -> None:
        super().__init__(coordinator, f"button_{key.lower()}")
        self._key = key
        self._attr_name = name  # from the watchdog, e.g. "Alexa button"

    def _value(self) -> str:
        return self.settings.get("buttons", {}).get(self._key, "")

    async def _set(self, value: str) -> None:
        await self.coordinator.save(buttons={**self.settings.get("buttons", {}), self._key: value})
