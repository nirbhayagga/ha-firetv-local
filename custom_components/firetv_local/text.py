"""Text entity: the text box open on the Fire TV, for typing into it from a dashboard."""

from __future__ import annotations

from homeassistant.components.text import TextEntity, TextMode
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import FireTVConfigEntry, FireTVCoordinator
from .entity import FireTVEntity
from .remote import text_box_open

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([TextBox(entry.runtime_data.tv)])


class TextBox(FireTVEntity, TextEntity):
    """Setting it replaces the text in the open text box, as send_text does. The TV isn't asked what's
    in the box between changes (that would start its remote API), so it shows what was last typed
    from here, or nothing."""

    _attr_translation_key = "text_box"
    _attr_mode = TextMode.TEXT
    _attr_native_value: str | None = ""  # empty, not "unknown", until something is typed from here

    def __init__(self, coordinator: FireTVCoordinator) -> None:
        super().__init__(coordinator, "text_box")

    async def async_set_value(self, value: str) -> None:
        client = self.coordinator.client
        if not text_box_open(await self._call(client.keyboard())):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_text_box")
        await self._call(client.set_text(value))
        self._attr_native_value = value
        self.async_write_ha_state()
