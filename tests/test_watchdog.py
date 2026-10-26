"""Tests for the firetv-reclaim watchdog: its client, settings entities and options."""

from collections.abc import Generator
import copy
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import aiohttp
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.media_player import ATTR_APP_ID, ATTR_APP_NAME, ATTR_INPUT_SOURCE
from homeassistant.const import ATTR_ASSUMED_STATE, CONF_HOST, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.firetv_local.const import (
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

from .conftest import HOST

URL = "http://homelab:8080"
BOOTED = 1761400000
REPLY = {
    "settings": {
        "home_app": "projectivy",
        "buttons": {"APP_1": "disneyplus", "SEARCH": "key:TV_INPUT_HDMI_1"},
        "apps": ["projectivy", "wholphin"],
        "remove": ["netflix"],
    },
    "status": {"reachable": True, "helper": True, "booted": BOOTED, "checked": BOOTED + 3600},
    "choices": {
        "device": True,
        "targets": [
            {"value": "key:TV_INPUT_HDMI_1", "name": "HDMI 1"},
            {"value": "disneyplus", "name": "Disney+"},
            {"value": "projectivy", "name": "Projectivy"},
            {"value": "wholphin", "name": "Wholphin"},
        ],
        "buttons": [{"key": "APP_1", "name": "App button 1"}, {"key": "SEARCH", "name": "Alexa button"}],
        "apps": [
            {"value": "projectivy", "name": "Projectivy", "installed": True},
            {"value": "wholphin", "name": "Wholphin", "installed": True},
            {"value": "kodi", "name": "Kodi", "installed": False},
        ],
        "remove": [
            {"value": "netflix", "name": "Netflix", "installed": False},
            {"value": "youtube", "name": "YouTube", "installed": True},
        ],
    },
}


HDMI = "com.spocky.projengmenu/com.spocky.projengmenu.ui.HDMI1Activity"
APPS = [
    # Disney+ is in Amazon's list too, which names it
    {
        "id": "com.disney.disneyplus/com.bamtechmedia.dominguez.main.MainActivity",
        "name": "Disney+",
        "icon": "",
    },
    {"id": HDMI, "name": "HDMI 1", "icon": ""},
    {
        "id": "com.spocky.projengmenu/com.spocky.projengmenu.ui.home.MainActivity",
        "name": "Projectivy",
        "icon": "",
    },
]
NOW = BOOTED + 3600  # when REPLY's status was read
MEDIA_PLAYER = "media_player.living_room"


@pytest.fixture
def watchdog_cls() -> Generator[AsyncMock]:
    with (
        patch("custom_components.firetv_local.WatchdogClient", autospec=True) as cls,
        patch("custom_components.firetv_local.config_flow.WatchdogClient", new=cls),
    ):
        yield cls


@pytest.fixture
def mock_watchdog(watchdog_cls: AsyncMock) -> AsyncMock:
    client = watchdog_cls.return_value
    client.settings.return_value = copy.deepcopy(REPLY)
    client.save.return_value = {"note": "Saved"}
    client.apps.return_value = copy.deepcopy(APPS)
    return client


@pytest.fixture
def watchdog_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Living Room",
        data={CONF_HOST: HOST, CONF_TOKEN: "token"},
        options={CONF_WATCHDOG_URL: URL, CONF_WATCHDOG_PASSWORD: "pw"},
    )


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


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
    assert home.attributes["options"] == ["Amazon home", "HDMI 1", "Disney+", "Projectivy", "Wholphin"]
    assert hass.states.get("select.living_room_app_button_1").state == "Disney+"
    assert hass.states.get("select.living_room_alexa_button").state == "HDMI 1"
    assert hass.states.get("switch.living_room_install_projectivy").state == "on"
    assert hass.states.get("switch.living_room_install_kodi") is None  # not on the TV: disabled by default
    assert hass.states.get("switch.living_room_remove_netflix").state == "on"
    assert hass.states.get("switch.living_room_remove_youtube").state == "off"
    assert hass.states.get("binary_sensor.living_room_home_and_buttons").state == "on"
    booted = datetime.fromtimestamp(BOOTED, UTC).isoformat()
    assert hass.states.get("sensor.living_room_last_boot").state == booted


async def test_changing_settings(
    hass: HomeAssistant, mock_client: AsyncMock, mock_watchdog: AsyncMock, watchdog_entry: MockConfigEntry
) -> None:
    await setup(hass, watchdog_entry)

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.living_room_alexa_button", "option": "Stock"},
        blocking=True,
    )
    mock_watchdog.save.assert_awaited_with(buttons={"APP_1": "disneyplus", "SEARCH": ""})
    assert hass.states.get("select.living_room_alexa_button").state == "Stock"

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
    mock_watchdog.launch.assert_awaited_with(APPS[2]["id"])


@pytest.mark.parametrize(
    ("hidden", "sources"),
    [
        # A launcher's HDMI shortcuts stay when the launcher is hidden
        ([APPS[2]["id"]], ["Disney+", "HDMI 1", "Jellyfin"]),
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
