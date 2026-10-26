"""Remote entity: buttons, apps as activities, and typing into the open text box."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
import re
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

from .api import COMMANDS as BUTTONS
from .const import ATTR_ENTER, ATTR_TEXT, DOMAIN, SERVICE_SEND_TEXT
from .coordinator import FireTVConfigEntry, FireTVCoordinator
from .entity import FireTVEntity

PARALLEL_UPDATES = 1

# The remote's buttons, and commands it carries out itself: wake, power (sleep or wake, by the assumed
# state), enter (the text box's Next/Go key, or select without one) and backspace (in the text box).
COMMANDS = (*BUTTONS, "wake", "power", "enter", "backspace")
# androidtv's names, which universal-remote-card's Fire TV layout and ADB keyboard send.
ANDROIDTV_COMMANDS = {
    "UP": "up",
    "DOWN": "down",
    "LEFT": "left",
    "RIGHT": "right",
    "CENTER": "select",
    "BACK": "back",
    "HOME": "home",
    "MENU": "menu",
    "VOLUME_UP": "volume_up",
    "VOLUME_DOWN": "volume_down",
    "MUTE": "mute",
    "PLAY_PAUSE": "play_pause",
    "PAUSE": "pause",
    "REWIND": "rewind",
    "FAST_FORWARD": "fast_forward",
    "SLEEP": "sleep",
    "SUSPEND": "sleep",
    "WAKEUP": "wake",
    "RESUME": "wake",
    "POWER": "power",
    "ENTER": "enter",
    "input keyevent 66": "enter",
    "input keyevent 67": "backspace",
}
# ADB's text input, which adds to the text box; Firemote escapes quotes in it as \".
INPUT_TEXT = re.compile(r'input text (?:"(?P<quoted>.*)"|(?P<plain>.*))', re.DOTALL)


def parse_command(command: str) -> tuple[str, str] | None:
    """(one of COMMANDS, or "type"; the text to type), or None for an unknown command."""
    if match := INPUT_TEXT.fullmatch(command):
        quoted = match["quoted"]
        return "type", quoted.replace('\\"', '"') if quoted is not None else match["plain"]
    command = ANDROIDTV_COMMANDS.get(command, command)
    return (command, "") if command in COMMANDS else None


def text_box_open(keyboard: dict[str, Any]) -> bool:
    return keyboard.get("state") not in (None, "hidden")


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
        parsed = [(c, parse_command(c)) for c in command]
        if unknown := [c for c, p in parsed if p is None]:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_command",
                translation_placeholders={"command": ", ".join(unknown), "commands": ", ".join(COMMANDS)},
            )
        commands = [p for _, p in parsed if p is not None]
        delay = kwargs.get(ATTR_DELAY_SECS, DEFAULT_DELAY_SECS)
        hold = kwargs.get(ATTR_HOLD_SECS, DEFAULT_HOLD_SECS)
        for _ in range(kwargs.get(ATTR_NUM_REPEATS, DEFAULT_NUM_REPEATS)):
            for cmd, text in commands:
                await self._send(cmd, text, hold)
                await asyncio.sleep(delay)

    async def _send(self, command: str, text: str, hold: float) -> None:
        client = self.coordinator.client
        if command == "sleep":
            await self._sleep()
        elif command == "wake":
            await self._wake()
        elif command == "power":
            await (self._sleep() if self.coordinator.is_on else self._wake())
        elif command == "type":
            await self._call(client.set_text(await self._text_box() + text))
        elif command == "backspace":
            await self._call(client.set_text((await self._text_box())[:-1]))
        elif command == "enter":
            keyboard = await self._call(client.keyboard())
            await self._call(client.press("play_pause" if text_box_open(keyboard) else "select"))
        elif hold:
            await self._call(client.press(command, hold))
        else:
            await self._call(client.press(command))

    async def _text_box(self) -> str:
        """The text in the text box open on the TV."""
        keyboard = await self._call(self.coordinator.client.keyboard())
        if not text_box_open(keyboard):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_text_box")
        text = keyboard.get("text")
        return text if isinstance(text, str) else ""

    async def async_send_text(self, text: str, enter: bool = False) -> None:
        """Replaces the text in the text box open on the TV; enter presses its Next/Go key."""
        client = self.coordinator.client
        await self._text_box()
        await self._call(client.set_text(text))
        if enter:
            await self._call(client.press("play_pause"))
