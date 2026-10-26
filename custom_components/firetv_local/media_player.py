"""Media player entity: power, volume, play/pause and apps as sources."""

from __future__ import annotations

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FireTVConfigEntry, FireTVCoordinator
from .entity import FireTVEntity

PARALLEL_UPDATES = 1

# Dropped when the device says it can't change the volume, e.g. a stick plugged into a monitor.
VOLUME_FEATURES = MediaPlayerEntityFeature.VOLUME_STEP


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([FireTVMediaPlayer(entry.runtime_data.tv)])


class FireTVMediaPlayer(FireTVEntity, MediaPlayerEntity):
    """The Fire TV as a media player. It can't report what's playing, only send commands."""

    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.TV
    _attr_supported_features = (
        MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.SELECT_SOURCE
    )

    def __init__(self, coordinator: FireTVCoordinator) -> None:
        super().__init__(coordinator, "media_player")

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        if self.coordinator.volume_supported:
            return self._attr_supported_features
        return self._attr_supported_features & ~VOLUME_FEATURES

    @property
    def state(self) -> MediaPlayerState:
        return MediaPlayerState.ON if self.coordinator.is_on else MediaPlayerState.OFF

    @property
    def source_list(self) -> list[str]:
        return list(self.coordinator.data.apps) if self.coordinator.data else []

    async def async_turn_on(self) -> None:
        await self._wake()

    async def async_turn_off(self) -> None:
        await self._sleep()

    async def async_volume_up(self) -> None:
        await self._call(self.coordinator.client.press("volume_up"))

    async def async_volume_down(self) -> None:
        await self._call(self.coordinator.client.press("volume_down"))

    async def async_media_play_pause(self) -> None:
        await self._call(self.coordinator.client.press("play_pause"))

    async def async_media_play(self) -> None:
        # The API only has a toggle for play.
        await self._call(self.coordinator.client.press("play_pause"))

    async def async_media_pause(self) -> None:
        await self._call(self.coordinator.client.press("pause"))

    async def async_select_source(self, source: str) -> None:
        await self._call(self.coordinator.client.launch(self._package(source)))
