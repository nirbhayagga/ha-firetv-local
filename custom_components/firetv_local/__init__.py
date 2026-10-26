"""Fire TV Local: control a Fire TV through its own local remote API, without an Amazon account."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import FireTVClient
from .const import CONF_WATCHDOG_PASSWORD, CONF_WATCHDOG_URL, WATCHDOG_DEVICE
from .coordinator import FireTVConfigEntry, FireTVCoordinator, FireTVData, WatchdogCoordinator
from .watchdog import WatchdogClient

# The watchdog's platforms add nothing unless its address is set in the options.
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.REMOTE,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: FireTVConfigEntry) -> bool:
    session = async_get_clientsession(hass)
    host = entry.data[CONF_HOST]
    tv = FireTVCoordinator(hass, entry, FireTVClient(session, host, entry.data[CONF_TOKEN]))
    await tv.async_config_entry_first_refresh()
    watchdog = None
    if url := entry.options.get(CONF_WATCHDOG_URL):
        client = WatchdogClient(
            session, url, entry.options.get(CONF_WATCHDOG_PASSWORD, ""), WATCHDOG_DEVICE.format(host=host)
        )
        watchdog = WatchdogCoordinator(hass, entry, client)
        await watchdog.async_refresh()  # the TV works without it, so a stopped watchdog doesn't block setup
    entry.runtime_data = FireTVData(tv, watchdog)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FireTVConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
