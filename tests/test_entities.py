"""Tests for the media player and remote entities."""

from unittest.mock import AsyncMock, call, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.media_player import DOMAIN as MP_DOMAIN, MediaPlayerEntityFeature
from homeassistant.components.remote import DOMAIN as REMOTE_DOMAIN
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.typing import WebSocketGenerator

from custom_components.firetv_local.api import CannotConnect, FireTVError, InvalidAuth
from custom_components.firetv_local.const import DOMAIN, SCAN_INTERVAL

MP = "media_player.living_room"
REMOTE = "remote.living_room"


async def set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
async def setup(hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry) -> AsyncMock:
    await set_up(hass, config_entry)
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
        await set_up(hass, config_entry)
    assert hass.states.get(MP).attributes["source_list"] == ["Disney+", "Jellyfin"]


async def test_device_info(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    mock_client.apps.side_effect = CannotConnect("the remote API isn't running")
    await set_up(hass, config_entry)
    [device] = dr.async_entries_for_config_entry(device_registry, config_entry.entry_id)
    assert (device.manufacturer, device.model, device.sw_version) == ("Amazon", "Fire TV", None)
    mock_client.status.assert_not_awaited()  # read along with the app list

    mock_client.apps.side_effect = None
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    mock_client.status.assert_awaited_once_with(wake=False)
    mock_client.capabilities.assert_awaited_once_with(wake=False)
    assert device_registry.async_get(device.id).sw_version == "Fire OS 6.7.1.1 (NS6711/5865)"


@pytest.mark.parametrize(
    ("capabilities", "volume"),
    [
        ({"isVolumeControlsSupported": False}, False),
        ({"isVolumeControlsSupported": True}, True),
        ({}, True),
        (FireTVError("404: Not Found"), True),
    ],
)
async def test_volume_support(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    capabilities: dict | Exception,
    volume: bool,
) -> None:
    if isinstance(capabilities, Exception):
        mock_client.capabilities.side_effect = capabilities
    else:
        mock_client.capabilities.return_value = capabilities
    await set_up(hass, config_entry)
    features = hass.states.get(MP).attributes["supported_features"]
    assert bool(features & MediaPlayerEntityFeature.VOLUME_STEP) is volume
    assert bool(features & MediaPlayerEntityFeature.VOLUME_MUTE) is volume
    assert features & MediaPlayerEntityFeature.SELECT_SOURCE
    [device] = dr.async_entries_for_config_entry(device_registry, config_entry.entry_id)
    assert device.sw_version == "Fire OS 6.7.1.1 (NS6711/5865)"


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


async def test_mute(hass: HomeAssistant, setup: AsyncMock) -> None:
    for muted in (True, True):  # a toggle: the TV can't say whether it's muted
        await hass.services.async_call(
            MP_DOMAIN, "volume_mute", {"entity_id": MP, "is_volume_muted": muted}, blocking=True
        )
    assert setup.press.await_args_list == [call("mute"), call("mute")]
    assert "is_volume_muted" not in hass.states.get(MP).attributes


async def test_play_media_opens_apps(hass: HomeAssistant, setup: AsyncMock) -> None:
    for media_id, package in (("Jellyfin", "org.jellyfin.androidtv"), ("com.example.app", "com.example.app")):
        await hass.services.async_call(
            MP_DOMAIN,
            "play_media",
            {"entity_id": MP, "media_content_type": "app", "media_content_id": media_id},
            blocking=True,
        )
        setup.launch.assert_awaited_with(package)
    with pytest.raises(ServiceValidationError, match="not url"):
        await hass.services.async_call(
            MP_DOMAIN,
            "play_media",
            {"entity_id": MP, "media_content_type": "url", "media_content_id": "https://example.com/a.mp4"},
            blocking=True,
        )


async def test_browse_apps(hass: HomeAssistant, setup: AsyncMock, hass_ws_client: WebSocketGenerator) -> None:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "media_player/browse_media", "entity_id": MP})
    msg = await client.receive_json()
    assert msg["success"]
    apps = msg["result"]
    assert (apps["title"], apps["media_content_type"], apps["can_expand"]) == ("Apps", "apps", True)
    assert [(a["title"], a["media_content_id"], a["thumbnail"], a["can_play"]) for a in apps["children"]] == [
        ("Disney+", "com.disney.disneyplus", "https://example.com/disney.png", True),
        ("Jellyfin", "org.jellyfin.androidtv", None, True),
    ]

    await client.send_json_auto_id(
        {
            "type": "media_player/browse_media",
            "entity_id": MP,
            "media_content_type": "apps",
            "media_content_id": "nope",
        }
    )
    assert not (await client.receive_json())["success"]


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
    setup.wake.reset_mock()
    with pytest.raises(ServiceValidationError):  # an unknown activity fails before the TV is woken
        await hass.services.async_call(
            REMOTE_DOMAIN, "turn_on", {"entity_id": REMOTE, "activity": "Nope"}, blocking=True
        )
    setup.wake.assert_not_awaited()


async def test_hold_secs(hass: HomeAssistant, setup: AsyncMock) -> None:
    await hass.services.async_call(
        REMOTE_DOMAIN,
        "send_command",
        {"entity_id": REMOTE, "command": ["down", "home"], "hold_secs": 1.5, "delay_secs": 0},
        blocking=True,
    )
    # The client holds the keys that can be held, and presses the others.
    assert setup.press.await_args_list == [call("down", 1.5), call("home", 1.5)]


async def send(hass: HomeAssistant, command: str | list[str]) -> None:
    await hass.services.async_call(
        REMOTE_DOMAIN,
        "send_command",
        {"entity_id": REMOTE, "command": command, "delay_secs": 0},
        blocking=True,
    )


async def test_androidtv_commands(hass: HomeAssistant, setup: AsyncMock) -> None:
    # universal-remote-card's Fire TV layout sends androidtv's key names.
    await send(hass, ["UP", "DOWN", "LEFT", "RIGHT", "CENTER", "BACK", "HOME", "MENU"])
    await send(hass, ["VOLUME_UP", "VOLUME_DOWN", "MUTE", "PLAY_PAUSE", "PAUSE", "REWIND", "FAST_FORWARD"])
    assert setup.press.await_args_list == [
        call(c)
        for c in ("up", "down", "left", "right", "select", "back", "home", "menu")
        + ("volume_up", "volume_down", "mute", "play_pause", "pause", "rewind", "fast_forward")
    ]

    await send(hass, "POWER")  # follows the assumed state
    setup.press.assert_awaited_with("sleep")
    assert hass.states.get(REMOTE).state == STATE_OFF
    await send(hass, "POWER")
    setup.wake.assert_awaited_once()
    assert hass.states.get(REMOTE).state == STATE_ON
    await send(hass, "SLEEP")
    assert hass.states.get(REMOTE).state == STATE_OFF
    await send(hass, "WAKEUP")
    assert hass.states.get(REMOTE).state == STATE_ON

    setup.press.reset_mock()
    with pytest.raises(ServiceValidationError, match="SETTINGS"):  # nothing it can't already do
        await send(hass, ["UP", "SETTINGS"])
    setup.press.assert_not_awaited()


async def test_androidtv_keyboard(hass: HomeAssistant, setup: AsyncMock) -> None:
    # What universal-remote-card's keyboard sends: text adds to the text box, 67 deletes, 66 is Enter.
    setup.keyboard.return_value = {"state": "text", "text": "the be"}
    await send(hass, 'input text "ar"')
    setup.set_text.assert_awaited_with("the bear")
    await send(hass, 'input text "say \\"hi\\" 👋"')  # Firemote escapes quotes
    setup.set_text.assert_awaited_with('the besay "hi" 👋')
    await send(hass, "input keyevent 67")
    setup.set_text.assert_awaited_with("the b")
    setup.keyboard.return_value = {"state": "visible", "text": None}
    await send(hass, "input text x")
    setup.set_text.assert_awaited_with("x")

    await send(hass, "input keyevent 66")  # the keyboard's Next/Go key
    setup.press.assert_awaited_with("play_pause")
    setup.keyboard.return_value = {"state": "hidden"}
    await send(hass, "ENTER")  # no text box: OK
    setup.press.assert_awaited_with("select")
    for command in ('input text "x"', "input keyevent 67"):
        with pytest.raises(ServiceValidationError):
            await send(hass, command)
    with pytest.raises(ServiceValidationError):  # global search needs ADB
        await send(hass, 'am start -a "android.search.action.GLOBAL_SEARCH" --es query "x"')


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


async def test_text_box(hass: HomeAssistant, setup: AsyncMock) -> None:
    text = "text.living_room_text_box"
    assert hass.states.get(text).state == "unknown"
    await hass.services.async_call(
        "text", "set_value", {"entity_id": text, "value": "the bear"}, blocking=True
    )
    setup.set_text.assert_awaited_once_with("the bear")
    assert hass.states.get(text).state == "the bear"

    setup.keyboard.return_value = {"state": "hidden"}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("text", "set_value", {"entity_id": text, "value": "x"}, blocking=True)


async def test_actions_are_registered_without_a_tv(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    assert hass.services.has_service(DOMAIN, "send_text")
    assert hass.services.has_service(DOMAIN, "set_sleep_timer")
    assert hass.services.has_service(DOMAIN, "clear_sleep_timer")


async def test_unload(hass: HomeAssistant, setup: AsyncMock, config_entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(MP).state == "unavailable"
