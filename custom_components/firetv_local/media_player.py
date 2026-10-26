"""Media player entity: power, volume, play/pause, and apps as sources and in the media browser."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.media_player import (
    BrowseError,
    BrowseMedia,
    MediaClass,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform
import voluptuous as vol

from .const import (
    ATTR_DURATION,
    DOMAIN,
    SERVICE_CLEAR_SLEEP_TIMER,
    SERVICE_SET_SLEEP_TIMER,
    SLEEP_TIMER_MAX,
    SLEEP_TIMER_MIN,
)
from .coordinator import FireTVConfigEntry, FireTVCoordinator
from .entity import FireTVEntity

PARALLEL_UPDATES = 1

# Dropped when the device says it can't change the volume, e.g. a stick plugged into a monitor.
VOLUME_FEATURES = MediaPlayerEntityFeature.VOLUME_STEP | MediaPlayerEntityFeature.VOLUME_MUTE
APPS = "apps"  # the media browser's only folder


async def async_setup_entry(
    hass: HomeAssistant, entry: FireTVConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([FireTVMediaPlayer(entry.runtime_data.tv)])
    platform = async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_SET_SLEEP_TIMER,
        {
            vol.Required(ATTR_DURATION): vol.All(
                cv.time_period, vol.Range(min=SLEEP_TIMER_MIN, max=SLEEP_TIMER_MAX)
            )
        },
        "async_set_sleep_timer",
    )
    platform.async_register_entity_service(SERVICE_CLEAR_SLEEP_TIMER, None, "async_clear_sleep_timer")


# The watchdog's playback reading as a state; a screensaver counts as idle, as Roku's integration has it.
PLAYBACK_STATES = {"playing": MediaPlayerState.PLAYING, "paused": MediaPlayerState.PAUSED}


class FireTVMediaPlayer(FireTVEntity, MediaPlayerEntity):
    """The Fire TV as a media player. Without the watchdog it can't report what's on, only send
    commands; with it, the state, app and playback come from the watchdog's last reading."""

    _attr_name = None
    _attr_device_class = MediaPlayerDeviceClass.TV
    _attr_supported_features = (
        MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.VOLUME_MUTE
        | MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.BROWSE_MEDIA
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
        if not self.coordinator.is_on:
            return MediaPlayerState.OFF
        if (live := self.coordinator.live_state()) is None:
            return MediaPlayerState.ON
        if live["screen"] == "screensaver":
            return MediaPlayerState.IDLE
        return PLAYBACK_STATES.get(live.get("playback"), MediaPlayerState.ON)

    @property
    def app_id(self) -> str | None:
        live = self.coordinator.live_state()
        return live.get("app") if live and self.coordinator.is_on else None

    @property
    def app_name(self) -> str | None:
        return self.coordinator.app_name(self.app_id)

    @property
    def source(self) -> str | None:
        return self.app_name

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

    async def async_mute_volume(self, mute: bool) -> None:
        # The API only has a toggle, and can't say whether it's muted, so is_volume_muted stays None.
        await self._call(self.coordinator.client.press("mute"))

    async def async_media_play_pause(self) -> None:
        await self._call(self.coordinator.client.press("play_pause"))

    async def async_media_play(self) -> None:
        # The API only has a toggle for play.
        await self._call(self.coordinator.client.press("play_pause"))

    async def async_media_pause(self) -> None:
        await self._call(self.coordinator.client.press("pause"))

    async def async_select_source(self, source: str) -> None:
        await self._call(self.coordinator.launch(self._package(source)))

    async def async_play_media(self, media_type: MediaType | str, media_id: str, **kwargs: Any) -> None:
        """Opens an app by name or package; media type app, as the Android TV Remote integration has it."""
        if media_type != MediaType.APP:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unsupported_media_type",
                translation_placeholders={"media_type": str(media_type)},
            )
        await self._call(self.coordinator.launch(self._package(media_id)))

    async def async_browse_media(
        self, media_content_type: MediaType | str | None = None, media_content_id: str | None = None
    ) -> BrowseMedia:
        """The apps, as Roku lists them. The icons are on Amazon's servers, so they're linked directly."""
        if media_content_id not in (None, "", APPS):
            raise BrowseError(f"Media not found: {media_content_type} / {media_content_id}")
        data = self.coordinator.data
        apps = [
            BrowseMedia(
                media_class=MediaClass.APP,
                media_content_id=package,
                media_content_type=MediaType.APP,
                title=name,
                can_play=True,
                can_expand=False,
                thumbnail=data.icons.get(package),
            )
            for name, package in (data.apps.items() if data else ())
        ]
        return BrowseMedia(
            media_class=MediaClass.DIRECTORY,
            media_content_id=APPS,
            media_content_type=MediaType.APPS,
            title="Apps",
            can_play=False,
            can_expand=True,
            children=apps,
            children_media_class=MediaClass.APP,
        )

    async def async_set_sleep_timer(self, duration: timedelta) -> None:
        """Puts the TV to sleep after duration; replaces a timer that's running."""
        self.coordinator.sleep_timer.start(duration)

    async def async_clear_sleep_timer(self) -> None:
        self.coordinator.sleep_timer.clear()
