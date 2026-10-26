"""Tests for the media player and remote entities."""

from unittest.mock import AsyncMock, call, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.media_player import DOMAIN as MP_DOMAIN
from homeassistant.components.remote import DOMAIN as REMOTE_DOMAIN
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.firetv_local.api import CannotConnect, InvalidAuth
from custom_components.firetv_local.const import DOMAIN, SCAN_INTERVAL

MP = "media_player.living_room"
REMOTE = "remote.living_room"


@pytest.fixture
async def setup(hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry) -> AsyncMock:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_client


async def test_states_and_sources(hass: HomeAssistant, setup: AsyncMock) -> None:
    state = hass.states.get(MP)
    assert state.state == STATE_ON
    assert state.attributes["source_list"] == ["Disney+", "Jellyfin"]
    assert state.attributes["assumed_state"] is True
    assert hass.states.get(REMOTE).attributes["activity_list"] == ["Disney+", "Jellyfin"]
    setup.apps.assert_awaited_with(wake=False)  # polling never turns the TV on


async def test_apps_are_read_right_after_boot(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    # time.monotonic() counts from boot, so on a host that just started it's below APPS_REFRESH.
    with patch("custom_components.firetv_local.coordinator.time") as clock:
        clock.monotonic.return_value = 5.0
        config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get(MP).attributes["source_list"] == ["Disney+", "Jellyfin"]


async def test_power_is_assumed(hass: HomeAssistant, setup: AsyncMock) -> None:
    await hass.services.async_call(MP_DOMAIN, "turn_off", {"entity_id": MP}, blocking=True)
    setup.press.assert_awaited_with("sleep")
    assert hass.states.get(MP).state == STATE_OFF
    assert hass.states.get(REMOTE).state == STATE_OFF

    await hass.services.async_call(MP_DOMAIN, "turn_on", {"entity_id": MP}, blocking=True)
    setup.wake.assert_awaited_once()
    assert hass.states.get(MP).state == STATE_ON


async def test_unreachable_is_off(
    hass: HomeAssistant, setup: AsyncMock, freezer: FrozenDateTimeFactory
) -> None:
    setup.is_awake.return_value = False
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(MP).state == STATE_OFF


async def test_media_player_commands(hass: HomeAssistant, setup: AsyncMock) -> None:
    for service in ("volume_up", "volume_down", "media_play_pause", "media_pause"):
        await hass.services.async_call(MP_DOMAIN, service, {"entity_id": MP}, blocking=True)
    assert setup.press.await_args_list == [
        call("volume_up"),
        call("volume_down"),
        call("play_pause"),
        call("pause"),
    ]
    await hass.services.async_call(
        MP_DOMAIN, "select_source", {"entity_id": MP, "source": "Disney+"}, blocking=True
    )
    setup.launch.assert_awaited_with("com.disney.disneyplus")
    await hass.services.async_call(
        MP_DOMAIN, "select_source", {"entity_id": MP, "source": "com.example.app"}, blocking=True
    )
    setup.launch.assert_awaited_with("com.example.app")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            MP_DOMAIN, "select_source", {"entity_id": MP, "source": "Nope"}, blocking=True
        )


async def test_remote_commands(hass: HomeAssistant, setup: AsyncMock) -> None:
    await hass.services.async_call(
        REMOTE_DOMAIN,
        "send_command",
        {"entity_id": REMOTE, "command": ["down", "select"], "num_repeats": 2, "delay_secs": 0},
        blocking=True,
    )
    assert setup.press.await_args_list == [call("down"), call("select")] * 2
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            REMOTE_DOMAIN, "send_command", {"entity_id": REMOTE, "command": "jump"}, blocking=True
        )
    await hass.services.async_call(
        REMOTE_DOMAIN, "turn_on", {"entity_id": REMOTE, "activity": "Jellyfin"}, blocking=True
    )
    setup.launch.assert_awaited_with("org.jellyfin.androidtv")


async def test_send_text(hass: HomeAssistant, setup: AsyncMock) -> None:
    await hass.services.async_call(
        DOMAIN, "send_text", {"entity_id": REMOTE, "text": "héllo 👋", "enter": True}, blocking=True
    )
    setup.set_text.assert_awaited_once_with("héllo 👋")
    setup.press.assert_awaited_once_with("play_pause")

    setup.keyboard.return_value = {"state": "hidden"}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "send_text", {"entity_id": REMOTE, "text": "x"}, blocking=True)


async def test_errors(hass: HomeAssistant, setup: AsyncMock, config_entry: MockConfigEntry) -> None:
    setup.press.side_effect = CannotConnect("timed out")
    with pytest.raises(HomeAssistantError, match="192.168.1.50"):
        await hass.services.async_call(MP_DOMAIN, "volume_up", {"entity_id": MP}, blocking=True)

    setup.press.side_effect = InvalidAuth
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(MP_DOMAIN, "volume_up", {"entity_id": MP}, blocking=True)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_unload(hass: HomeAssistant, setup: AsyncMock, config_entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(MP).state == "unavailable"
