"""A sleep timer that puts the Fire TV to sleep at a set time, also across Home Assistant restarts."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SLEEP_TIMER_GRACE

STORAGE_VERSION = 1


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.sleep_timer.{entry_id}")


async def async_remove_store(hass: HomeAssistant, entry_id: str) -> None:
    """Deletes a removed entry's saved timer."""
    await _store(hass, entry_id).async_remove()


class SleepTimer:
    """When the TV goes to sleep, and the length the timer was set to; both None while it's off.

    The select, the sensor and the actions all set it here, and changed() updates them all. It's saved
    in Home Assistant's storage, so a restart doesn't lose it.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        ended: Callable[[bool], Awaitable[None]],
        changed: Callable[[], None],
    ) -> None:
        self._hass = hass
        self._store = _store(hass, entry_id)
        self._ended = ended  # puts the TV to sleep; told whether the TV's own timer was set too
        self._changed = changed
        self._cancel: CALLBACK_TYPE | None = None
        self.ends: datetime | None = None
        self.duration: timedelta | None = None
        self.native = False  # the TV's own timer was set as well, through the watchdog

    async def async_load(self) -> None:
        """Restores the timer from before a restart. One that ended while Home Assistant was down ends
        now, unless that was over SLEEP_TIMER_GRACE ago, when it's too late to expect; that one's dropped."""
        data = await self._store.async_load() or {}
        ends = dt_util.parse_datetime(data.get("ends") or "")
        if ends is None:
            return
        if dt_util.utcnow() - ends > SLEEP_TIMER_GRACE:
            self._set(None, None)
        else:
            self._set(ends, timedelta(seconds=data.get("duration", 0)), bool(data.get("native")))

    def start(self, duration: timedelta, native: bool = False) -> None:
        """Starts the timer, or starts it again with the new length."""
        self._set(dt_util.utcnow() + duration, duration, native)

    def clear(self) -> None:
        if self.ends is not None:
            self._set(None, None)

    @callback
    def unload(self) -> None:
        """Stops waiting, but keeps the saved timer for the next setup."""
        if self._cancel:
            self._cancel()
            self._cancel = None

    def _set(self, ends: datetime | None, duration: timedelta | None, native: bool = False) -> None:
        self.unload()
        self.ends, self.duration, self.native = ends, duration, native
        if ends is not None:  # a time that's past fires right away
            self._cancel = async_track_point_in_utc_time(self._hass, self._end, ends)
        self._store.async_delay_save(self._data)
        self._changed()

    def _data(self) -> dict[str, Any]:
        if self.ends is None or self.duration is None:
            return {}
        return {
            "ends": self.ends.isoformat(),
            "duration": self.duration.total_seconds(),
            "native": self.native,
        }

    async def _end(self, now: datetime) -> None:
        self._cancel = None
        native = self.native
        self._set(None, None)
        await self._ended(native)
