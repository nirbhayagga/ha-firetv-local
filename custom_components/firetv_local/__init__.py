"""Fire TV Local: control a Fire TV through its own local remote API, without an Amazon account."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import async_get_platforms
from homeassistant.helpers.service import entity_service_call
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .api import FireTVClient
from .const import (
    ATTR_DURATION,
    ATTR_ENTER,
    ATTR_NATIVE,
    ATTR_TEXT,
    CONF_WATCHDOG_PASSWORD,
    CONF_WATCHDOG_URL,
    DOMAIN,
    SERVICE_CLEAR_SLEEP_TIMER,
    SERVICE_SEND_TEXT,
    SERVICE_SET_SLEEP_TIMER,
    SLEEP_TIMER_MAX,
    SLEEP_TIMER_MIN,
    WATCHDOG_DEVICE,
)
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
    Platform.TEXT,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# The actions, each on one platform's entities: (platform, schema, the entity method)
SERVICES = {
    SERVICE_SEND_TEXT: (
        Platform.REMOTE,
        {vol.Required(ATTR_TEXT): cv.string, vol.Optional(ATTR_ENTER, default=False): cv.boolean},
        "async_send_text",
    ),
    SERVICE_SET_SLEEP_TIMER: (
        Platform.MEDIA_PLAYER,
        {
            vol.Required(ATTR_DURATION): vol.All(
                cv.time_period, vol.Range(min=SLEEP_TIMER_MIN, max=SLEEP_TIMER_MAX)
            ),
            vol.Optional(ATTR_NATIVE, default=False): cv.boolean,
        },
        "async_set_sleep_timer",
    ),
    SERVICE_CLEAR_SLEEP_TIMER: (Platform.MEDIA_PLAYER, {}, "async_clear_sleep_timer"),
}


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Registers the actions, so they're there (and validated) whether or not a TV is set up yet."""
    for name, (platform, fields, method) in SERVICES.items():

        def entities(platform: Platform = platform) -> dict[str, Entity]:
            return {
                entity_id: entity
                for p in async_get_platforms(hass, DOMAIN)
                if p.domain == platform
                for entity_id, entity in p.entities.items()
            }

        async def handle(call: ServiceCall, entities=entities, method: str = method) -> None:
            # The dict, not the function: Home Assistant 2025.9 doesn't take a callable here.
            await entity_service_call(hass, entities(), method, call)

        hass.services.async_register(DOMAIN, name, handle, schema=cv.make_entity_service_schema(fields))
    return True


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
    watchdog = None
    if url := entry.options.get(CONF_WATCHDOG_URL):
        client = WatchdogClient(
            session, url, entry.options.get(CONF_WATCHDOG_PASSWORD, ""), WATCHDOG_DEVICE.format(host=host)
        )
        watchdog = WatchdogCoordinator(hass, entry, client)
        tv.watchdog = watchdog
        entry.async_on_unload(watchdog.async_add_listener(tv.watchdog_updated))
        # The TV works without it, so a slow or stopped watchdog doesn't hold up the setup: its
        # entities appear when its first answer comes.
        tv.watchdog_first_refresh = entry.async_create_background_task(
            hass, watchdog.async_refresh(), "watchdog first refresh"
        )
    else:
        WatchdogCoordinator.clear_issues(hass, entry)
    entry.runtime_data = FireTVData(tv, watchdog)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # After the platforms and the watchdog, so a timer that ended during a restart knows whether the
    # TV is on.
    await tv.sleep_timer.async_load()
    entry.async_on_unload(tv.sleep_timer.unload)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FireTVConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: FireTVConfigEntry) -> None:
    WatchdogCoordinator.clear_issues(hass, entry)
    await async_remove_store(hass, entry.entry_id)
