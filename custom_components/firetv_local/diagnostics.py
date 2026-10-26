"""Diagnostics: the entry, and what the integration has read from the Fire TV and the watchdog.
The pairing token, the addresses and the watchdog's password are redacted."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_TOKEN
from homeassistant.core import HomeAssistant

from .const import CONF_WATCHDOG_PASSWORD, CONF_WATCHDOG_URL
from .coordinator import FireTVConfigEntry

# unique_id is the TV's MAC address
TO_REDACT = {CONF_HOST, CONF_TOKEN, CONF_WATCHDOG_PASSWORD, CONF_WATCHDOG_URL, "unique_id"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: FireTVConfigEntry) -> dict[str, Any]:
    tv = entry.runtime_data.tv
    watchdog = entry.runtime_data.watchdog
    timer = tv.sleep_timer
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "tv": {
            "state": asdict(tv.data) if tv.data else None,
            "is_on": tv.is_on,
            "assumed_on": tv.assumed_on,
            "live_state": tv.live_state(),
            "status": tv.status,
            "capabilities": tv.capabilities,
            "amazon_apps": [asdict(app) for app in tv.amazon_apps],
            "sleep_timer_ends": timer.ends.isoformat() if timer.ends else None,
        },
        # Its errors are left out: they can name its address. The log has them.
        "watchdog": asdict(watchdog.data) if watchdog and watchdog.data else None,
    }
