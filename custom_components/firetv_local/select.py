"""The sleep timer, and what the Home button and the remote's buttons open, set through the
firetv-reclaim watchdog."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SLEEP_TIMER_PRESETS
from .coordinator import FireTVConfigEntry, FireTVCoordinator, WatchdogCoordinator
from .entity import FireTVEntity, WatchdogEntity, setup_watchdog_platform

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([SleepTimerSelect(entry.runtime_data.tv)])

    def make(watchdog: WatchdogCoordinator) -> list[WatchdogEntity]:
        buttons = watchdog.data.choices.get("buttons", [])
        return [HomeAppSelect(watchdog), *(ButtonSelect(watchdog, b["key"], b["name"]) for b in buttons)]

    setup_watchdog_platform(entry, async_add_entities, make)


class TargetSelect(WatchdogEntity, SelectEntity):
    """An app, an HDMI input, or what the button normally does; the watchdog lists the choices.

    The apps and inputs are options by name, as the watchdog names them; the stock option is a key
    the translations label (stock, or amazon_home for the Home button).
    """

    _stock = "stock"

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
    _stock = "amazon_home"

    def __init__(self, coordinator: WatchdogCoordinator) -> None:
        super().__init__(coordinator, "home_app")

    def _value(self) -> str:
        return self.settings.get("home_app", "")

    async def _set(self, value: str) -> None:
        await self.coordinator.save(home_app=value)


class ButtonSelect(TargetSelect):
    _attr_translation_key = "button"

    def __init__(self, coordinator: WatchdogCoordinator, key: str, name: str) -> None:
        super().__init__(coordinator, f"button_{key.lower()}")
        self._key = key
        self._attr_translation_placeholders = {"button": name}  # from the watchdog, e.g. "Alexa button"

    def _value(self) -> str:
        return self.settings.get("buttons", {}).get(self._key, "")

    async def _set(self, value: str) -> None:
        await self.coordinator.save(buttons={**self.settings.get("buttons", {}), self._key: value})


SLEEP_TIMER_OFF = "off"


def duration_label(duration: timedelta) -> str:
    """The length as H:MM:SS, e.g. 0:30:00: the same form the set_sleep_timer action takes, and one
    that needs no translating."""
    seconds = int(duration.total_seconds())
    return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"


class SleepTimerSelect(FireTVEntity, SelectEntity):
    """Starts the sleep timer, or clears it with off. A length set with the action joins the options."""

    _attr_translation_key = "sleep_timer"
    _attr_assumed_state = False

    def __init__(self, coordinator: FireTVCoordinator) -> None:
        super().__init__(coordinator, "sleep_timer")

    def _lengths(self) -> dict[str, timedelta]:
        lengths = {timedelta(minutes=minutes) for minutes in SLEEP_TIMER_PRESETS}
        if (current := self.coordinator.sleep_timer.duration) is not None:
            lengths.add(current)
        return {duration_label(length): length for length in sorted(lengths)}

    @property
    def options(self) -> list[str]:
        return [SLEEP_TIMER_OFF, *self._lengths()]

    @property
    def current_option(self) -> str:
        duration = self.coordinator.sleep_timer.duration
        return SLEEP_TIMER_OFF if duration is None else duration_label(duration)

    async def async_select_option(self, option: str) -> None:
        if option == SLEEP_TIMER_OFF:
            await self.coordinator.clear_sleep_timer()
        else:
            await self.coordinator.set_sleep_timer(self._lengths()[option])
