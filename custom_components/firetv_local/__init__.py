"""Fire TV Local: control a Fire TV through its own local remote API, without an Amazon account."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import FireTVClient
from .const import CONF_WATCHDOG_PASSWORD, CONF_WATCHDOG_URL, DOMAIN, WATCHDOG_DEVICE
from .coordinator import FireTVConfigEntry, FireTVCoordinator, FireTVData, WatchdogCoordinator
from .lan import async_get_mac
from .sleep_timer import async_remove_store
from .watchdog import WatchdogClient

# The watchdog's platforms add nothing unless its address is set in the options.
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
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
    # Entries made before the MAC address was read, or while it couldn't be, get it once it can.
    if (
        entry.unique_id is None
        and tv.data.reachable
        and (mac := await async_get_mac(hass, host))
        and hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, mac) is None
    ):
        hass.config_entries.async_update_entry(entry, unique_id=mac)
    # After the first refresh, so a timer that ended during a restart knows whether the TV is on.
    await tv.sleep_timer.async_load()
    entry.async_on_unload(tv.sleep_timer.unload)
    watchdog = None
    if url := entry.options.get(CONF_WATCHDOG_URL):
        client = WatchdogClient(
            session, url, entry.options.get(CONF_WATCHDOG_PASSWORD, ""), WATCHDOG_DEVICE.format(host=host)
        )
        watchdog = WatchdogCoordinator(hass, entry, client)
        await watchdog.async_refresh()  # the TV works without it, so a stopped watchdog doesn't block setup
        tv.watchdog = watchdog
        tv.watchdog_updated()  # adds its apps to the list
        entry.async_on_unload(watchdog.async_add_listener(tv.watchdog_updated))
    entry.runtime_data = FireTVData(tv, watchdog)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FireTVConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: FireTVConfigEntry) -> None:
    await async_remove_store(hass, entry.entry_id)
