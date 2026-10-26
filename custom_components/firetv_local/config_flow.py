"""Config flow for Fire TV Local: pair with the PIN the TV shows."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_TOKEN
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import voluptuous as vol

from .api import CannotConnect, FireTVClient, FireTVError, InvalidAuth, InvalidPin, PinScreenDisabled
from .const import (
    CONF_EXTRA_APPS,
    CONF_HIDDEN_APPS,
    CONF_PIN,
    CONF_WATCHDOG_PASSWORD,
    CONF_WATCHDOG_URL,
    DEFAULT_NAME,
    DOMAIN,
    LOGGER,
    PAIRING_NAME,
    WATCHDOG_DEVICE,
)
from .coordinator import FireTVConfigEntry, parse_extra_apps
from .lan import async_get_mac, async_resolve
from .watchdog import (
    WatchdogCannotConnect,
    WatchdogClient,
    WatchdogError,
    WatchdogInvalidAuth,
    WatchdogUnknownDevice,
)

PIN_SCHEMA = vol.Schema({vol.Required(CONF_PIN): str})
HOST_SCHEMA = vol.Schema({vol.Required(CONF_HOST): str})


class FireTVConfigFlow(ConfigFlow, domain=DOMAIN):
    """Asks for the address, shows a PIN on the TV, and pairs with it."""

    VERSION = 1

    def __init__(self) -> None:
        self._host = ""
        self._client: FireTVClient | None = None

    @staticmethod
    @callback
    def async_get_options_flow(entry: FireTVConfigEntry) -> FireTVOptionsFlow:
        return FireTVOptionsFlow()

    async def _show_pin(self, host: str) -> str | None:
        """Shows a PIN on the TV; returns an error key, or None."""
        self._client = FireTVClient(async_get_clientsession(self.hass), host)
        try:
            await self._client.wake()  # also turns the screen on, so the PIN can be read
            await self._client.show_pin(PAIRING_NAME)
        except PinScreenDisabled:
            return "pin_screen_disabled"
        except CannotConnect:
            return "cannot_connect"
        except FireTVError:
            LOGGER.exception("Couldn't show a PIN on %s", host)
            return "unknown"
        self._host = host
        return None

    async def _check_host(self, host: str) -> str | None:
        """Finds the TV at host (an address or a name) and claims it for this flow, before anything
        shows on its screen: a TV that's already set up, or being set up from discovery, aborts here.
        Returns an error key, or None, with the TV's IP address in self._host."""
        try:
            host = await async_resolve(self.hass, host)
        except OSError:
            return "cannot_connect"
        self._async_abort_entries_match({CONF_HOST: host})
        for flow in self._async_in_progress(include_uninitialized=True):
            if flow["context"].get("host") == host:
                raise AbortFlow("already_in_progress")
        # Reaching it puts its MAC address in the ARP cache. The address identifies the TV when its
        # IP address changes, and wakes it from deep sleep.
        if not await FireTVClient(async_get_clientsession(self.hass), host).is_awake():
            return "cannot_connect"
        if mac := await async_get_mac(self.hass, host):
            await self.async_set_unique_id(mac)
            self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self._host = host
        self.context["host"] = host
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            error = await self._check_host(host) or await self._show_pin(self._host)
            if error is None:
                return await self.async_step_pin()
            errors["base"] = error
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(HOST_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """A device named amazon-… joined the network, or a known Fire TV got a new address."""
        host = discovery_info.ip
        await self.async_set_unique_id(format_mac(discovery_info.macaddress))
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self._async_abort_entries_match({CONF_HOST: host})
        # Echo speakers are named amazon-… too; only a Fire TV answers for its remote app on DIAL.
        if not await FireTVClient(async_get_clientsession(self.hass), host).is_awake():
            return self.async_abort(reason="not_firetv")
        self._host = host
        self.context["host"] = host
        self.context["title_placeholders"] = {"host": host}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if (error := await self._show_pin(self._host)) is None:
                return await self.async_step_pin()
            errors["base"] = error
        return self.async_show_form(
            step_id="discovery_confirm", errors=errors, description_placeholders={"host": self._host}
        )

    async def async_step_pin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None and self._client is not None:
            try:
                token = await self._client.verify_pin(user_input[CONF_PIN].strip())
            except InvalidPin:
                errors["base"] = "invalid_pin"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except FireTVError:
                LOGGER.exception("Pairing with %s failed", self._host)
                errors["base"] = "unknown"
            else:
                if self.source == SOURCE_REAUTH:
                    return self.async_update_reload_and_abort(
                        self._get_reauth_entry(), data_updates={CONF_TOKEN: token}
                    )
                return self.async_create_entry(
                    title=DEFAULT_NAME, data={CONF_HOST: self._host, CONF_TOKEN: token}
                )
        return self.async_show_form(
            step_id="pin",
            data_schema=PIN_SCHEMA,
            errors=errors,
            description_placeholders={"host": self._host},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._host = entry_data[CONF_HOST]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if (error := await self._show_pin(self._host)) is None:
                return await self.async_step_pin()
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm", errors=errors, description_placeholders={"host": self._host}
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Changes the address, e.g. after the router gave the Fire TV a new one."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            try:
                host = await async_resolve(self.hass, host)
                await FireTVClient(async_get_clientsession(self.hass), host, entry.data[CONF_TOKEN]).status()
            except InvalidAuth:
                errors["base"] = "not_paired"
            except (CannotConnect, OSError):
                errors["base"] = "cannot_connect"
            except FireTVError:
                LOGGER.exception("Couldn't check %s", host)
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_HOST: host})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema({vol.Required(CONF_HOST, default=entry.data[CONF_HOST]): str}),
            errors=errors,
        )


class FireTVOptionsFlow(OptionsFlowWithReload):
    """Hides apps Amazon's list gets wrong, adds sideloaded ones, and connects the watchdog."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        options = self.config_entry.options
        if user_input is not None:
            try:
                parse_extra_apps(user_input.get(CONF_EXTRA_APPS, ""))
            except ValueError:
                errors[CONF_EXTRA_APPS] = "invalid_extra_apps"
            url = user_input.get(CONF_WATCHDOG_URL, "").strip()
            # The saved password isn't shown, so an empty field keeps it.
            password = user_input.get(CONF_WATCHDOG_PASSWORD) or options.get(CONF_WATCHDOG_PASSWORD, "")
            if url:
                user_input[CONF_WATCHDOG_URL] = url
                user_input[CONF_WATCHDOG_PASSWORD] = password
                # Checked when it's new or changed, so other options can be saved while it's down.
                if (url, password) != (options.get(CONF_WATCHDOG_URL), options.get(CONF_WATCHDOG_PASSWORD)):
                    errors.update(await self._check_watchdog(url, password))
            else:
                user_input.pop(CONF_WATCHDOG_URL, None)
                user_input.pop(CONF_WATCHDOG_PASSWORD, None)
            if not errors:
                return self.async_create_entry(data=user_input)
        known: list[SelectOptionDict] = []
        if self.config_entry.state is ConfigEntryState.LOADED:  # otherwise there's no app list to offer
            coordinator = self.config_entry.runtime_data.tv
            known = [SelectOptionDict(value=a.package, label=a.name) for a in coordinator.amazon_apps]
            known += [
                SelectOptionDict(value=a["id"], label=a["name"]) for a in coordinator.extra_watchdog_apps()
            ]
        known_packages = {o["value"] for o in known}
        known += [  # hidden apps the list no longer has stay selectable
            SelectOptionDict(value=p, label=p)
            for p in options.get(CONF_HIDDEN_APPS, [])
            if p not in known_packages
        ]
        # No defaults: a field cleared in the form is left out of the input, and so cleared here.
        schema = vol.Schema(
            {
                vol.Optional(CONF_HIDDEN_APPS): SelectSelector(
                    SelectSelectorConfig(options=known, multiple=True)
                ),
                vol.Optional(CONF_EXTRA_APPS): TextSelector(TextSelectorConfig(multiline=True)),
                vol.Optional(CONF_WATCHDOG_URL): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
                vol.Optional(CONF_WATCHDOG_PASSWORD): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        suggested = {k: v for k, v in (user_input or options).items() if k != CONF_WATCHDOG_PASSWORD}
        schema = self.add_suggested_values_to_schema(schema, suggested)
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def _check_watchdog(self, url: str, password: str) -> dict[str, str]:
        """Asks the watchdog for this TV's settings; returns field errors."""
        device = WATCHDOG_DEVICE.format(host=self.config_entry.data[CONF_HOST])
        client = WatchdogClient(async_get_clientsession(self.hass), url, password, device)
        try:
            await client.settings(choices=False)
        except WatchdogInvalidAuth:
            return {CONF_WATCHDOG_PASSWORD: "watchdog_invalid_auth"}
        except WatchdogUnknownDevice:
            return {CONF_WATCHDOG_URL: "watchdog_unknown_device"}
        except WatchdogCannotConnect:
            return {CONF_WATCHDOG_URL: "watchdog_cannot_connect"}
        except WatchdogError:
            LOGGER.exception("The watchdog at %s refused the settings request", url)
            return {"base": "unknown"}
        return {}
