"""Tests for the sleep timer: its select, sensor and actions, and how it survives a restart."""

from datetime import UTC, datetime, timedelta
import logging
from typing import Any
from unittest.mock import AsyncMock

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.media_player import DOMAIN as MP_DOMAIN
from homeassistant.components.remote import DOMAIN as REMOTE_DOMAIN
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
import voluptuous as vol

from custom_components.firetv_local.api import CannotConnect, InvalidAuth
from custom_components.firetv_local.const import DOMAIN, SCAN_INTERVAL

NOW = datetime(2026, 10, 26, 21, 0, tzinfo=UTC)
MP = "media_player.living_room"
REMOTE = "remote.living_room"
SELECT = "select.living_room_sleep_timer"
SENSOR = "sensor.living_room_sleep_timer_ends"
OPTIONS = ["Off", "15 minutes", "30 minutes", "45 minutes", "60 minutes", "90 minutes", "120 minutes"]


async def set_up(hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
async def setup(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> AsyncMock:
    await set_up(hass, config_entry, freezer)
    return mock_client


async def select(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        SELECT_DOMAIN, "select_option", {"entity_id": SELECT, "option": option}, blocking=True
    )


async def set_timer(hass: HomeAssistant, duration: Any) -> None:
    await hass.services.async_call(
        DOMAIN, "set_sleep_timer", {"entity_id": MP, "duration": duration}, blocking=True
    )


def timer(hass: HomeAssistant) -> tuple[str, str]:
    """The select's option and the sensor's state, which always agree."""
    return hass.states.get(SELECT).state, hass.states.get(SENSOR).state


async def wait(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: float) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def saved(hass: HomeAssistant) -> None:
    """Runs the timer's pending save, which waits for the clock to move; the tests freeze it."""
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_select_and_sensor(hass: HomeAssistant, setup: AsyncMock) -> None:
    assert hass.states.get(SELECT).attributes["options"] == OPTIONS
    assert timer(hass) == ("Off", STATE_UNKNOWN)
    await select(hass, "30 minutes")
    assert timer(hass) == ("30 minutes", (NOW + timedelta(minutes=30)).isoformat())
    await select(hass, "Off")
    assert timer(hass) == ("Off", STATE_UNKNOWN)
    setup.press.assert_not_awaited()


async def test_the_timer_puts_the_tv_to_sleep(
    hass: HomeAssistant, setup: AsyncMock, freezer: FrozenDateTimeFactory
) -> None:
    await select(hass, "15 minutes")
    await wait(hass, freezer, 14)
    setup.press.assert_not_awaited()
    await wait(hass, freezer, 1)
    setup.press.assert_awaited_once_with("sleep")  # the same as turning it off
    assert hass.states.get(MP).state == STATE_OFF
    assert timer(hass) == ("Off", STATE_UNKNOWN)


async def test_set_and_clear_actions(hass: HomeAssistant, setup: AsyncMock) -> None:
    await set_timer(hass, {"minutes": 25})
    assert timer(hass) == ("25 minutes", (NOW + timedelta(minutes=25)).isoformat())
    assert hass.states.get(SELECT).attributes["options"] == [*OPTIONS[:2], "25 minutes", *OPTIONS[2:]]

    await set_timer(hass, "01:30:30")  # replaces the running one
    assert timer(hass) == ("1:30:30", (NOW + timedelta(hours=1, minutes=30, seconds=30)).isoformat())
    assert hass.states.get(SELECT).attributes["options"] == [*OPTIONS[:6], "1:30:30", "120 minutes"]

    await set_timer(hass, 3600)
    assert hass.states.get(SELECT).attributes["options"] == OPTIONS
    assert timer(hass)[0] == "60 minutes"

    for duration in ({"hours": 25}, {"seconds": 30}):
        with pytest.raises(vol.Invalid):
            await set_timer(hass, duration)
    assert timer(hass)[0] == "60 minutes"

    await hass.services.async_call(DOMAIN, "clear_sleep_timer", {"entity_id": MP}, blocking=True)
    assert timer(hass) == ("Off", STATE_UNKNOWN)
    setup.press.assert_not_awaited()


@pytest.mark.parametrize(
    ("domain", "service", "data"),
    [
        (MP_DOMAIN, "turn_off", {"entity_id": MP}),
        (REMOTE_DOMAIN, "turn_off", {"entity_id": REMOTE}),
        (REMOTE_DOMAIN, "send_command", {"entity_id": REMOTE, "command": "SLEEP", "delay_secs": 0}),
    ],
)
async def test_turning_the_tv_off_clears_it(
    hass: HomeAssistant, setup: AsyncMock, domain: str, service: str, data: dict[str, Any]
) -> None:
    await select(hass, "30 minutes")
    await hass.services.async_call(domain, service, data, blocking=True)
    assert timer(hass) == ("Off", STATE_UNKNOWN)


async def test_a_failed_turn_off_keeps_it(hass: HomeAssistant, setup: AsyncMock) -> None:
    await select(hass, "30 minutes")
    setup.press.side_effect = CannotConnect("timed out")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(MP_DOMAIN, "turn_off", {"entity_id": MP}, blocking=True)
    assert timer(hass)[0] == "30 minutes"


async def test_skipped_while_the_tv_is_off(
    hass: HomeAssistant, setup: AsyncMock, freezer: FrozenDateTimeFactory
) -> None:
    await select(hass, "15 minutes")
    setup.is_awake.return_value = False
    await wait(hass, freezer, SCAN_INTERVAL.total_seconds() / 60)
    assert hass.states.get(MP).state == STATE_OFF
    await wait(hass, freezer, 15)
    setup.press.assert_not_awaited()
    assert timer(hass) == ("Off", STATE_UNKNOWN)


async def test_errors(
    hass: HomeAssistant, setup: AsyncMock, freezer: FrozenDateTimeFactory, caplog: pytest.LogCaptureFixture
) -> None:
    # No one's waiting on the timer, so errors are logged.
    setup.press.side_effect = CannotConnect("timed out")
    await select(hass, "15 minutes")
    with caplog.at_level(logging.WARNING):
        await wait(hass, freezer, 15)
    assert "The sleep timer couldn't put 192.168.1.50 to sleep: timed out" in caplog.text
    assert timer(hass) == ("Off", STATE_UNKNOWN)
    assert hass.states.get(MP).state == STATE_ON

    setup.press.side_effect = InvalidAuth
    await select(hass, "15 minutes")
    await wait(hass, freezer, 15)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


@pytest.mark.parametrize(
    ("ends", "option", "slept"),
    [
        (NOW + timedelta(minutes=10), "30 minutes", False),  # still running
        (NOW - timedelta(minutes=2), "Off", True),  # ended during the restart
        (NOW - timedelta(minutes=10), "Off", False),  # too long ago
    ],
)
async def test_restored_after_a_restart(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
    ends: datetime,
    option: str,
    slept: bool,
) -> None:
    key = f"{DOMAIN}.sleep_timer.{config_entry.entry_id}"
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"ends": ends.isoformat(), "duration": 1800.0},
    }
    await set_up(hass, config_entry, freezer)
    assert timer(hass)[0] == option
    assert mock_client.press.await_count == slept
    if option != "Off":
        assert timer(hass)[1] == ends.isoformat()
        await wait(hass, freezer, 10)
        mock_client.press.assert_awaited_once_with("sleep")
    else:
        await saved(hass)
        assert hass_storage[key]["data"] == {}


async def test_kept_across_a_reload_and_removed_with_the_entry(
    hass: HomeAssistant,
    setup: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hass_storage: dict[str, Any],
) -> None:
    await select(hass, "30 minutes")
    await saved(hass)
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert timer(hass) == ("30 minutes", (NOW + timedelta(minutes=30)).isoformat())
    await wait(hass, freezer, 30)
    setup.press.assert_awaited_once_with("sleep")  # only by the new timer

    await select(hass, "30 minutes")
    await saved(hass)
    key = f"{DOMAIN}.sleep_timer.{config_entry.entry_id}"
    assert hass_storage[key]["data"] == {
        "ends": (NOW + timedelta(minutes=60)).isoformat(),
        "duration": 1800.0,
    }
    assert await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
