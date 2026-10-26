"""Config flow for Fire TV Local: pair with the PIN the TV shows."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_TOKEN
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
)
import voluptuous as vol

from .api import CannotConnect, FireTVClient, FireTVError, InvalidAuth, InvalidPin, PinScreenDisabled
from .const import CONF_EXTRA_APPS, CONF_HIDDEN_APPS, CONF_PIN, DEFAULT_NAME, DOMAIN, LOGGER, PAIRING_NAME
from .coordinator import FireTVConfigEntry, parse_extra_apps

PIN_SCHEMA = vol.Schema({vol.Required(CONF_PIN): str})


class FireTVConfigFlow(ConfigFlow, domain=DOMAIN):
    """Asks for the address, shows a PIN on the TV, and pairs with it."""

    VERSION = 1

    def __init__(self) -> None:
        self._host = ""
        self._name = DEFAULT_NAME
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

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            self._async_abort_entries_match({CONF_HOST: host})
            self._name = user_input.get(CONF_NAME) or DEFAULT_NAME
            if (error := await self._show_pin(host)) is None:
                return await self.async_step_pin()
            errors["base"] = error
        schema = vol.Schema(
            {vol.Required(CONF_HOST): str, vol.Optional(CONF_NAME, default=DEFAULT_NAME): str}
        )
        return self.async_show_form(
            step_id="user", data_schema=self.add_suggested_values_to_schema(schema, user_input), errors=errors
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
                    title=self._name, data={CONF_HOST: self._host, CONF_TOKEN: token}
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
            client = FireTVClient(async_get_clientsession(self.hass), host, entry.data[CONF_TOKEN])
            try:
                await client.status()
            except InvalidAuth:
                errors["base"] = "not_paired"
            except CannotConnect:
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
    """Hides apps Amazon's list gets wrong and adds sideloaded ones."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                parse_extra_apps(user_input.get(CONF_EXTRA_APPS, ""))
            except ValueError:
                errors[CONF_EXTRA_APPS] = "invalid_extra_apps"
            else:
                return self.async_create_entry(data=user_input)
        coordinator = self.config_entry.runtime_data
        options = self.config_entry.options
        known = [SelectOptionDict(value=a.package, label=a.name) for a in coordinator.amazon_apps]
        known_packages = {a.package for a in coordinator.amazon_apps}
        known += [  # hidden apps the list no longer has stay selectable
            SelectOptionDict(value=p, label=p)
            for p in options.get(CONF_HIDDEN_APPS, [])
            if p not in known_packages
        ]
        schema = vol.Schema(
            {
                vol.Optional(CONF_HIDDEN_APPS, default=options.get(CONF_HIDDEN_APPS, [])): SelectSelector(
                    SelectSelectorConfig(options=known, multiple=True)
                ),
                vol.Optional(CONF_EXTRA_APPS, default=options.get(CONF_EXTRA_APPS, "")): TextSelector(
                    TextSelectorConfig(multiline=True)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
