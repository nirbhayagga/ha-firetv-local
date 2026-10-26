"""Remote entity: buttons, apps as activities, and typing into the open text box."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

from homeassistant.components.remote import (
    ATTR_ACTIVITY,
    ATTR_DELAY_SECS,
    ATTR_HOLD_SECS,
    ATTR_NUM_REPEATS,
    DEFAULT_DELAY_SECS,
    DEFAULT_HOLD_SECS,
    DEFAULT_NUM_REPEATS,
    RemoteEntity,
    RemoteEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform
import voluptuous as vol

from .api import COMMANDS
from .const import ATTR_ENTER, ATTR_TEXT, DOMAIN, SERVICE_SEND_TEXT
from .coordinator import FireTVConfigEntry, FireTVCoordinator
from .entity import FireTVEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([FireTVRemote(entry.runtime_data.tv)])
    async_get_current_platform().async_register_entity_service(
        SERVICE_SEND_TEXT,
        {vol.Required(ATTR_TEXT): cv.string, vol.Optional(ATTR_ENTER, default=False): cv.boolean},
        "async_send_text",
    )


class FireTVRemote(FireTVEntity, RemoteEntity):
    """The Fire TV's remote."""

    _attr_name = None
    _attr_supported_features = RemoteEntityFeature.ACTIVITY

    def __init__(self, coordinator: FireTVCoordinator) -> None:
        super().__init__(coordinator, "remote")

    @property
    def is_on(self) -> bool:
        return self.coordinator.is_on

    @property
    def activity_list(self) -> list[str]:
        return list(self.coordinator.data.apps) if self.coordinator.data else []

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._wake()
        if activity := kwargs.get(ATTR_ACTIVITY):
            await self._call(self.coordinator.client.launch(self._package(activity)))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._sleep()

    async def async_send_command(self, command: Iterable[str], **kwargs: Any) -> None:
        commands = list(command)
        if unknown := [c for c in commands if c not in COMMANDS]:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_command",
                translation_placeholders={"command": ", ".join(unknown), "commands": ", ".join(COMMANDS)},
            )
        delay = kwargs.get(ATTR_DELAY_SECS, DEFAULT_DELAY_SECS)
        hold = kwargs.get(ATTR_HOLD_SECS, DEFAULT_HOLD_SECS)
        client = self.coordinator.client
        for _ in range(kwargs.get(ATTR_NUM_REPEATS, DEFAULT_NUM_REPEATS)):
            for cmd in commands:
                if cmd == "sleep":
                    await self._sleep()
                elif hold:
                    await self._call(client.press(cmd, hold))
                else:
                    await self._call(client.press(cmd))
                await asyncio.sleep(delay)

    async def async_send_text(self, text: str, enter: bool = False) -> None:
        """Replaces the text in the text box open on the TV; enter presses its Next/Go key."""
        client = self.coordinator.client
        keyboard = await self._call(client.keyboard())
        if keyboard.get("state") in (None, "hidden"):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_text_box")
        await self._call(client.set_text(text))
        if enter:
            await self._call(client.press("play_pause"))
