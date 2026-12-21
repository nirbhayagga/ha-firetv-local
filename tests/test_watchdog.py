"""Tests for the firetv-reclaim watchdog: its client, settings entities and options."""

import asyncio
import copy
from datetime import UTC, datetime
import re
from unittest.mock import AsyncMock

import aiohttp
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.media_player import ATTR_APP_ID, ATTR_APP_NAME, ATTR_INPUT_SOURCE
from homeassistant.const import ATTR_ASSUMED_STATE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.firetv_local.const import (
    CHOICES_RETRY,
    CONF_EXTRA_APPS,
    CONF_HIDDEN_APPS,
    CONF_WATCHDOG_PASSWORD,
    CONF_WATCHDOG_URL,
    DOMAIN,
    WATCHDOG_INTERVAL,
)
from custom_components.firetv_local.watchdog import (
    WatchdogCannotConnect,
    WatchdogClient,
    WatchdogError,
    WatchdogInvalidAuth,
    WatchdogUnknownDevice,
)

from .conftest import APPS, BOOTED, HDMI, HOST, PROJECTIVY, REPLY, URL

NOW = BOOTED + 3600  # when REPLY's status was read
MEDIA_PLAYER = "media_player.living_room"


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)  # the watchdog's first poll


async def test_settings_entities(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    watchdog_cls: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
) -> None:
    await setup(hass, watchdog_entry)
    assert watchdog_cls.call_args.args[1:] == (URL, "pw", f"{HOST}:5555")

    home = hass.states.get("select.living_room_home_button")
    assert home.state == "Projectivy"
    assert home.attributes["options"] == ["amazon_home", "HDMI 1", "Disney+", "Projectivy", "Wholphin"]
    assert hass.states.get("select.living_room_app_button_1").state == "Disney+"
    assert hass.states.get("select.living_room_alexa_button").state == "HDMI 1"
    assert hass.states.get("switch.living_room_install_projectivy").state == "on"
    assert hass.states.get("switch.living_room_install_kodi") is None  # not on the TV: disabled by default
    assert hass.states.get("switch.living_room_remove_netflix").state == "on"
    assert hass.states.get("switch.living_room_remove_youtube").state == "off"
    assert hass.states.get("binary_sensor.living_room_home_and_buttons").state == "on"
    booted = datetime.fromtimestamp(BOOTED, UTC).isoformat()
    assert hass.states.get("sensor.living_room_last_boot").state == booted
    assert hass.states.get("sensor.living_room_adb_connection").state == "ok"


async def test_changing_settings(
    hass: HomeAssistant, mock_client: AsyncMock, mock_watchdog: AsyncMock, watchdog_entry: MockConfigEntry
) -> None:
    await setup(hass, watchdog_entry)

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.living_room_alexa_button", "option": "stock"},
        blocking=True,
    )
    mock_watchdog.save.assert_awaited_with(buttons={"APP_1": "disneyplus", "SEARCH": ""})
    assert hass.states.get("select.living_room_alexa_button").state == "stock"

    # Built on the change before it, without waiting for the next poll
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.living_room_app_button_1", "option": "Wholphin"},
        blocking=True,
    )
    mock_watchdog.save.assert_awaited_with(buttons={"APP_1": "wholphin"})

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.living_room_install_wholphin"}, blocking=True
    )
    mock_watchdog.save.assert_awaited_with(apps=["projectivy"])
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.living_room_remove_youtube"}, blocking=True
    )
    mock_watchdog.save.assert_awaited_with(remove=["netflix", "youtube"])
    assert hass.states.get("switch.living_room_remove_youtube").state == "on"

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.living_room_apply_settings_again"}, blocking=True
    )
    mock_watchdog.apply.assert_awaited_once()
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.living_room_update_apps"}, blocking=True
    )
    mock_watchdog.update.assert_awaited_once()

    mock_watchdog.save.side_effect = WatchdogError("Projectivy opens on Home; choose another Home app first")
    with pytest.raises(HomeAssistantError, match="choose another Home app"):
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": "switch.living_room_install_projectivy"}, blocking=True
        )


async def test_watchdog_apps(
    hass: HomeAssistant, mock_client: AsyncMock, mock_watchdog: AsyncMock, watchdog_entry: MockConfigEntry
) -> None:
    await setup(hass, watchdog_entry)
    sources = hass.states.get(MEDIA_PLAYER).attributes["source_list"]
    assert sources == ["Disney+", "HDMI 1", "Jellyfin", "Projectivy"]

    # Its apps open through the watchdog, Amazon's through the TV's API
    for source in ("HDMI 1", "Disney+"):
        await hass.services.async_call(
            "media_player", "select_source", {"entity_id": MEDIA_PLAYER, "source": source}, blocking=True
        )
    mock_watchdog.launch.assert_awaited_once_with(HDMI)
    mock_client.launch.assert_awaited_once_with("com.disney.disneyplus")
    await hass.services.async_call(
        "remote", "turn_on", {"entity_id": "remote.living_room", "activity": "Projectivy"}, blocking=True
    )
    mock_watchdog.launch.assert_awaited_with(PROJECTIVY)


@pytest.mark.parametrize(
    ("hidden", "sources"),
    [
        # A launcher's HDMI shortcuts stay when the launcher is hidden
        ([PROJECTIVY], ["Disney+", "HDMI 1", "Jellyfin"]),
        ([HDMI], ["Disney+", "Jellyfin", "Projectivy"]),
    ],
)
async def test_hiding_watchdog_apps(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    hidden: list[str],
    sources: list[str],
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Living Room",
        data=watchdog_entry.data,
        options={**watchdog_entry.options, CONF_HIDDEN_APPS: hidden},
    )
    await setup(hass, entry)
    assert hass.states.get(MEDIA_PLAYER).attributes["source_list"] == sources

    result = await hass.config_entries.options.async_init(entry.entry_id)
    options = result["data_schema"].schema[CONF_HIDDEN_APPS].config["options"]
    assert [o["label"] for o in options] == ["Disney+", "Jellyfin", "HDMI 1", "Projectivy"]


async def test_live_state(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(datetime.fromtimestamp(NOW + 5, UTC))
    reply = mock_watchdog.settings.return_value
    reply["status"] |= {"screen": "on", "app": "com.disney.disneyplus", "playback": "playing"}
    await setup(hass, watchdog_entry)
    player = hass.states.get(MEDIA_PLAYER)
    assert player.state == "playing"
    assert player.attributes[ATTR_APP_ID] == "com.disney.disneyplus"
    assert player.attributes[ATTR_APP_NAME] == player.attributes[ATTR_INPUT_SOURCE] == "Disney+"
    assert ATTR_ASSUMED_STATE not in player.attributes

    async def reading(**status: object) -> None:
        freezer.tick(WATCHDOG_INTERVAL)
        reply["status"] |= {"checked": dt_util.utcnow().timestamp(), **status}
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    await reading(playback="paused")
    assert hass.states.get(MEDIA_PLAYER).state == "paused"
    await reading(screen="screensaver", playback="idle")
    assert hass.states.get(MEDIA_PLAYER).state == "idle"
    await reading(screen="off", app=None)
    assert hass.states.get(MEDIA_PLAYER).state == "off"
    assert hass.states.get("remote.living_room").state == "off"

    # Turned on from Home Assistant: assumed on until the watchdog has looked again
    await hass.services.async_call("media_player", "turn_on", {"entity_id": MEDIA_PLAYER}, blocking=True)
    assert hass.states.get(MEDIA_PLAYER).state == "on"
    assert hass.states.get(MEDIA_PLAYER).attributes[ATTR_ASSUMED_STATE] is True

    # A reading that's too old isn't used
    reply["status"] |= {"screen": "off"}
    freezer.tick(120)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(MEDIA_PLAYER).state == "on"


async def test_screensaver_timing(
    hass: HomeAssistant, mock_client: AsyncMock, mock_watchdog: AsyncMock, watchdog_entry: MockConfigEntry
) -> None:
    settings = mock_watchdog.settings.return_value["settings"]
    settings |= {"apps": ["aerialviews"], "screensaver_start_min": 5, "screensaver_run_sec": 60}
    await setup(hass, watchdog_entry)
    assert hass.states.get("number.living_room_screensaver_delay").state == "5"
    run = hass.states.get("number.living_room_screensaver_run_time")
    assert run.state == "60"
    assert run.attributes["unit_of_measurement"] == "s"

    await hass.services.async_call(
        "number", "set_value", {"entity_id": run.entity_id, "value": 120}, blocking=True
    )
    mock_watchdog.save.assert_awaited_once_with(screensaver_run_sec=120)
    assert hass.states.get(run.entity_id).state == "120"


async def test_screensaver_timing_needs_aerial_views(
    hass: HomeAssistant, mock_client: AsyncMock, mock_watchdog: AsyncMock, watchdog_entry: MockConfigEntry
) -> None:
    settings = mock_watchdog.settings.return_value["settings"]
    settings |= {"screensaver_start_min": 5, "screensaver_run_sec": 60}
    await setup(hass, watchdog_entry)
    assert hass.states.get("number.living_room_screensaver_delay").state == "unavailable"


async def test_without_a_watchdog(
    hass: HomeAssistant, mock_client: AsyncMock, mock_watchdog: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    assert hass.states.get("media_player.living_room") is not None
    assert hass.states.async_entity_ids("select") == ["select.living_room_sleep_timer"]  # not the watchdog's
    mock_watchdog.settings.assert_not_awaited()


async def test_watchdog_down_at_setup(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    mock_watchdog.settings.side_effect = WatchdogCannotConnect("refused")
    await setup(hass, watchdog_entry)
    assert hass.states.get("media_player.living_room") is not None  # the TV doesn't wait for it
    assert hass.states.get("select.living_room_home_button") is None

    mock_watchdog.settings.side_effect = None
    freezer.tick(WATCHDOG_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("select.living_room_home_button").state == "Projectivy"


async def test_adb_and_helper_status(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    helper = "binary_sensor.living_room_home_and_buttons"
    adb = "sensor.living_room_adb_connection"
    reply = mock_watchdog.settings.return_value
    await setup(hass, watchdog_entry)
    for status, states in (
        ({"adb": "unauthorized", "helper": None}, ("unknown", "unauthorized")),
        ({"adb": "busy", "helper": None}, ("unknown", "busy")),
        (
            {"adb": "ok", "helper": False, "helper_wanted": False},
            ("unknown", "ok"),
        ),  # e.g. the minimal preset
        ({"adb": "ok", "helper": False, "helper_wanted": True}, ("off", "ok")),
        ({"reachable": False, "adb": None}, ("unknown", "unknown")),
    ):
        reply["status"] |= status
        freezer.tick(WATCHDOG_INTERVAL)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert (hass.states.get(helper).state, hass.states.get(adb).state) == states


async def test_watchdog_slow_at_setup(
    hass: HomeAssistant, mock_client: AsyncMock, mock_watchdog: AsyncMock, watchdog_entry: MockConfigEntry
) -> None:
    """The TV's entities don't wait for the watchdog's first answer."""
    answer = asyncio.Event()

    async def settings(choices: bool) -> dict:
        await answer.wait()
        return REPLY

    mock_watchdog.settings.side_effect = settings
    watchdog_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(watchdog_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(MEDIA_PLAYER).state == "on"
    assert hass.states.get("select.living_room_home_button") is None
    answer.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("select.living_room_home_button").state == "Projectivy"


async def test_choices_are_read_rarely(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, watchdog_entry)
    freezer.tick(WATCHDOG_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [c.kwargs["choices"] for c in mock_watchdog.settings.await_args_list] == [True, False]


@pytest.mark.parametrize(
    ("error", "field", "key"),
    [
        (WatchdogCannotConnect("refused"), CONF_WATCHDOG_URL, "watchdog_cannot_connect"),
        (WatchdogUnknownDevice(f"{HOST}:5555"), CONF_WATCHDOG_URL, "watchdog_unknown_device"),
        (WatchdogInvalidAuth("wrong password"), CONF_WATCHDOG_PASSWORD, "watchdog_invalid_auth"),
    ],
)
async def test_options_check_the_watchdog(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    config_entry: MockConfigEntry,
    error: Exception,
    field: str,
    key: str,
) -> None:
    await setup(hass, config_entry)
    options = {
        CONF_HIDDEN_APPS: [],
        CONF_EXTRA_APPS: "",
        CONF_WATCHDOG_URL: URL,
        CONF_WATCHDOG_PASSWORD: "pw",
    }

    mock_watchdog.settings.side_effect = error
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], options)
    assert result["errors"] == {field: key}

    mock_watchdog.settings.side_effect = None
    result = await hass.config_entries.options.async_configure(result["flow_id"], options)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert config_entry.options[CONF_WATCHDOG_URL] == URL
    assert hass.states.get("select.living_room_home_button").state == "Projectivy"


async def test_client(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    client = WatchdogClient(async_get_clientsession(hass), URL + "/", "pw", "1.2.3.4:5555")

    aioclient_mock.post(f"{URL}/settings", json=REPLY)
    assert (await client.settings(choices=False))["settings"]["home_app"] == "projectivy"
    assert aioclient_mock.mock_calls[-1][2] == {"device": "1.2.3.4:5555", "choices": False}
    assert aioclient_mock.mock_calls[-1][3] == {"Authorization": "Basic aG9tZWFzc2lzdGFudDpwdw=="}

    for status, body, error in (
        (401, None, WatchdogInvalidAuth),
        (400, {"error": "unknown device"}, WatchdogUnknownDevice),
        (502, {"error": "can't reach 1.2.3.4:5555 over ADB"}, WatchdogError),
        (200, None, WatchdogError),
    ):
        aioclient_mock.clear_requests()
        aioclient_mock.post(f"{URL}/settings/save", status=status, json=body)
        with pytest.raises(error):
            await client.save(home_app="projectivy")

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{URL}/settings/apply", exc=aiohttp.ClientConnectionError())
    with pytest.raises(WatchdogCannotConnect):
        await client.apply()

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{URL}/apps", json={"apps": [APPS[1], {"id": 5}, "x"]})
    assert await client.apps() == [APPS[1]]
    aioclient_mock.post(f"{URL}/launch", json={"note": None})
    await client.launch(HDMI)
    assert aioclient_mock.mock_calls[-1][2] == {"device": "1.2.3.4:5555", "id": HDMI}


async def test_a_save_during_a_poll_is_kept(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A poll that began before a save answers with the old values; they don't undo the save."""
    await setup(hass, watchdog_entry)
    answer = asyncio.Event()
    old = copy.deepcopy(REPLY)

    async def slow_settings(choices: bool) -> dict:
        await answer.wait()
        return old

    mock_watchdog.settings.side_effect = slow_settings
    freezer.tick(WATCHDOG_INTERVAL)
    async_fire_time_changed(hass)
    await asyncio.sleep(0)  # the poll is now waiting on the watchdog
    freezer.tick(1)
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.living_room_home_button", "option": "Wholphin"},
        blocking=True,
    )
    answer.set()
    await hass.async_block_till_done()
    assert hass.states.get("select.living_room_home_button").state == "Wholphin"

    # The next poll, begun after the save, is believed
    mock_watchdog.settings.side_effect = None
    freezer.tick(WATCHDOG_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("select.living_room_home_button").state == "Projectivy"


async def test_the_last_reading_stays_when_they_stop(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(datetime.fromtimestamp(NOW + 5, UTC))
    reply = mock_watchdog.settings.return_value
    reply["status"] |= {"screen": "off", "app": None, "playback": "idle"}
    await setup(hass, watchdog_entry)
    assert hass.states.get(MEDIA_PLAYER).state == "off"

    # The watchdog stops reading the screen (another computer took the TV's ADB connection)
    for key in ("screen", "app", "playback"):
        del reply["status"][key]
    freezer.tick(WATCHDOG_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    player = hass.states.get(MEDIA_PLAYER)
    assert player.state == "off"  # not the guess from before the readings
    assert player.attributes[ATTR_ASSUMED_STATE] is True


async def test_source_names_the_launcher_not_its_hdmi_shortcut(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(datetime.fromtimestamp(NOW + 5, UTC))
    reply = mock_watchdog.settings.return_value
    reply["status"] |= {"screen": "on", "app": PROJECTIVY.split("/")[0], "playback": "idle"}
    await setup(hass, watchdog_entry)
    assert hass.states.get(MEDIA_PLAYER).attributes[ATTR_INPUT_SOURCE] == "Projectivy"
    assert hass.states.get("remote.living_room").attributes["current_activity"] == "Projectivy"


async def test_nothing_is_sent_for_what_the_tv_already_does(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(datetime.fromtimestamp(NOW + 5, UTC))
    reply = mock_watchdog.settings.return_value
    reply["status"] |= {"screen": "on", "app": "com.disney.disneyplus", "playback": "playing"}
    await setup(hass, watchdog_entry)
    # play is a toggle on the TV, so while it's playing it would pause
    await hass.services.async_call("media_player", "media_play", {"entity_id": MEDIA_PLAYER}, blocking=True)
    mock_client.press.assert_not_awaited()
    await hass.services.async_call("media_player", "media_pause", {"entity_id": MEDIA_PLAYER}, blocking=True)
    mock_client.press.assert_awaited_once_with("pause")

    reply["status"] |= {"screen": "off", "checked": NOW + 15}
    freezer.tick(WATCHDOG_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(MEDIA_PLAYER).state == "off"
    mock_client.press.reset_mock()
    await hass.services.async_call("media_player", "turn_off", {"entity_id": MEDIA_PLAYER}, blocking=True)
    mock_client.press.assert_not_awaited()


async def test_a_timer_that_ended_during_a_restart_asks_the_watchdog(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict,
) -> None:
    """The TV was off already, as the watchdog sees once it answers, so the timer doesn't press sleep."""
    freezer.move_to(datetime.fromtimestamp(NOW + 5, UTC))
    reply = mock_watchdog.settings.return_value
    reply["status"] |= {"screen": "off", "app": None, "playback": "idle"}
    key = f"{DOMAIN}.sleep_timer.{watchdog_entry.entry_id}"
    ends = datetime.fromtimestamp(NOW - 60, UTC)
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"ends": ends.isoformat(), "duration": 1800.0},
    }
    answer = asyncio.Event()

    async def slow_settings(choices: bool) -> dict:
        await answer.wait()
        return reply

    mock_watchdog.settings.side_effect = slow_settings
    watchdog_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(watchdog_entry.entry_id)
    mock_client.press.assert_not_awaited()  # still waiting for the watchdog
    answer.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    mock_client.press.assert_not_awaited()
    assert hass.states.get("select.living_room_sleep_timer").state == "off"


async def test_install_switches_wait_for_the_tv_to_be_read(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    entity_registry: er.EntityRegistry,
) -> None:
    """Whether an app's switch starts out enabled depends on its being on the TV, so while the TV
    can't be read (asleep), only the apps the watchdog installs get switches."""
    reply = mock_watchdog.settings.return_value
    reply["choices"]["device"] = False
    for field in ("apps", "remove"):
        for app in reply["choices"][field]:
            app["installed"] = None
    await setup(hass, watchdog_entry)
    assert hass.states.get("switch.living_room_install_projectivy").state == "on"
    assert entity_registry.async_get("switch.living_room_install_kodi") is None
    assert hass.states.get("switch.living_room_remove_youtube").state == "off"

    reply["choices"] = copy.deepcopy(REPLY["choices"])  # the TV woke up: Kodi isn't on it
    freezer.tick(CHOICES_RETRY)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    kodi = entity_registry.async_get("switch.living_room_install_kodi")
    assert kodi.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_errors_name_their_cause(
    hass: HomeAssistant, mock_client: AsyncMock, mock_watchdog: AsyncMock, watchdog_entry: MockConfigEntry
) -> None:
    await setup(hass, watchdog_entry)
    for error, text in (
        (WatchdogCannotConnect("Connection refused"), "Can't reach the watchdog: Connection refused"),
        (WatchdogInvalidAuth("wrong password"), "Wrong watchdog password"),
        (WatchdogUnknownDevice(f"{HOST}:5555"), f"doesn't look after this TV ({HOST}:5555)"),
        (WatchdogError("no such app"), "refused the change: no such app"),
    ):
        mock_watchdog.save.side_effect = error
        with pytest.raises(HomeAssistantError, match=re.escape(text)):
            await hass.services.async_call(
                "switch", "turn_on", {"entity_id": "switch.living_room_remove_youtube"}, blocking=True
            )


async def test_repair_notices(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
) -> None:
    await setup(hass, watchdog_entry)
    entry_id = watchdog_entry.entry_id
    for error, key in (
        (WatchdogUnknownDevice(f"{HOST}:5555"), "watchdog_unknown_device"),
        (WatchdogInvalidAuth("wrong password"), "watchdog_invalid_auth"),
        (None, None),
    ):
        mock_watchdog.settings.side_effect = error
        freezer.tick(WATCHDOG_INTERVAL)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        issues = {issue.issue_id for issue in issue_registry.issues.values()}
        assert issues == ({f"{key}_{entry_id}"} if key else set())
    assert hass.states.get("select.living_room_home_button").state == "Projectivy"


async def test_repair_notices_go_with_the_watchdog(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
) -> None:
    mock_watchdog.settings.side_effect = WatchdogInvalidAuth("wrong password")
    watchdog_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(watchdog_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    issue_id = f"watchdog_invalid_auth_{watchdog_entry.entry_id}"
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    result = await hass.config_entries.options.async_init(watchdog_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})  # watchdog taken out
    await hass.async_block_till_done(wait_background_tasks=True)
    assert watchdog_entry.options == {}
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    mock_watchdog.settings.side_effect = WatchdogUnknownDevice(HOST)
    hass.config_entries.async_update_entry(watchdog_entry, options={CONF_WATCHDOG_URL: URL})
    await hass.config_entries.async_reload(watchdog_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert issue_registry.async_get_issue(DOMAIN, f"watchdog_unknown_device_{watchdog_entry.entry_id}")
    assert await hass.config_entries.async_remove(watchdog_entry.entry_id)
    await hass.async_block_till_done()
    assert (
        issue_registry.async_get_issue(DOMAIN, f"watchdog_unknown_device_{watchdog_entry.entry_id}") is None
    )


async def test_now_playing_and_links(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_watchdog: AsyncMock,
    watchdog_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(datetime.fromtimestamp(NOW + 5, UTC))
    reply = mock_watchdog.settings.return_value
    reply["status"] |= {
        "screen": "on",
        "app": "org.jellyfin.androidtv",
        "playback": "playing",
        "title": "Big Buck Bunny",
        "artist": "Blender Foundation",
        "album": None,
        "position": 754,
    }
    await setup(hass, watchdog_entry)
    player = hass.states.get(MEDIA_PLAYER)
    assert player.state == "playing"
    assert player.attributes["media_title"] == "Big Buck Bunny"
    assert player.attributes["media_artist"] == "Blender Foundation"
    assert "media_album_name" not in player.attributes
    assert player.attributes["media_position"] == 754
    assert player.attributes["media_position_updated_at"] == datetime.fromtimestamp(NOW, UTC)

    await hass.services.async_call(
        "media_player",
        "play_media",
        {"entity_id": MEDIA_PLAYER, "media_content_type": "url", "media_content_id": "https://youtu.be/x"},
        blocking=True,
    )
    mock_watchdog.launch_url.assert_awaited_once_with("https://youtu.be/x")

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.living_room_restart_remote_api"}, blocking=True
    )
    mock_watchdog.restart_remote.assert_awaited_once()

    mock_watchdog.launch_url.side_effect = WatchdogError("bad url")
    with pytest.raises(HomeAssistantError, match="bad url"):
        await hass.services.async_call(
            "media_player",
            "play_media",
            {"entity_id": MEDIA_PLAYER, "media_content_type": "url", "media_content_id": "nope"},
            blocking=True,
        )


async def test_links_need_the_watchdog(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError, match="needs the firetv-reclaim watchdog"):
        await hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": MEDIA_PLAYER,
                "media_content_type": "url",
                "media_content_id": "https://youtu.be/x",
            },
            blocking=True,
        )


async def test_slow_requests_get_time() -> None:
    """Walking the quick menu and ADB right after a wake take longer than reading a file: found on
    the TV, where the sleep timer was set but Home Assistant had given up after ten seconds."""
    client = WatchdogClient(AsyncMock(), "http://watchdog:8080", "", "10.0.0.5:5555")
    client._post = AsyncMock(return_value={})
    await client.sleep_timer(30)
    assert client._post.await_args.args[2] >= 30
    for call in (
        client.launch("org.example"),
        client.launch_url("https://youtu.be/x"),
        client.restart_remote(),
    ):
        client._post.reset_mock()
        await call
        waited = client._post.await_args.kwargs.get("wait") or client._post.await_args.args[2]
        assert waited >= 60
