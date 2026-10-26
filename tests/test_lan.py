"""Tests for the MAC address and Wake-on-LAN."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, call, patch

from homeassistant.const import CONF_HOST, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.firetv_local.api import CannotConnect
from custom_components.firetv_local.const import DOMAIN, SCAN_INTERVAL
from custom_components.firetv_local.lan import _send, async_get_mac, magic_packet

from .conftest import HOST, MAC

MP = "media_player.living_room"


@pytest.fixture
def mac_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, title="Living Room", data={CONF_HOST: HOST, CONF_TOKEN: "token"}, unique_id=MAC
    )


@pytest.fixture
def send() -> AsyncMock:
    with patch("custom_components.firetv_local.coordinator.async_send_magic_packet") as send:
        yield send


async def set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_arp_cache(hass: HomeAssistant, arp_cache: Path) -> None:
    with arp_cache.open("a") as f:
        f.write("192.168.1.7      0x1         0x0         00:00:00:00:00:00     *        eth0\n")
        f.write(f"{HOST}     0x1         0x2         {MAC.upper()}     *        eth0\n")
    assert await async_get_mac(hass, HOST) == MAC
    assert await async_get_mac(hass, "192.168.1.7") is None  # asked, no answer
    assert await async_get_mac(hass, "192.168.1.8") is None


def test_magic_packet() -> None:
    packet = magic_packet(MAC)
    assert packet[:6] == b"\xff" * 6
    assert packet[6:] == bytes([0x02, 0x00, 0x00, 0x12, 0x34, 0x56]) * 16
    with patch("custom_components.firetv_local.lan.socket.socket") as sock:
        _send(MAC, HOST)
    sent = sock.return_value.__enter__.return_value.sendto
    assert sent.call_args_list == [call(packet, ("255.255.255.255", 9)), call(packet, (HOST, 9))]


async def test_setup_reads_the_mac_address(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    config_entry: MockConfigEntry,
    arp_cache: Path,
    device_registry: dr.DeviceRegistry,
) -> None:
    with arp_cache.open("a") as f:
        f.write(f"{HOST}     0x1         0x2         {MAC}     *        eth0\n")
    await set_up(hass, config_entry)
    assert config_entry.unique_id == MAC
    [device] = dr.async_entries_for_config_entry(device_registry, config_entry.entry_id)
    assert device.connections == {(dr.CONNECTION_NETWORK_MAC, MAC)}


async def test_wakes_from_deep_sleep(
    hass: HomeAssistant, mock_client: AsyncMock, mac_entry: MockConfigEntry, send: AsyncMock
) -> None:
    mock_client.is_awake.return_value = False  # off the network
    await set_up(hass, mac_entry)
    mock_client.is_awake.side_effect = [False, True]
    with patch("custom_components.firetv_local.coordinator.asyncio.sleep") as sleep:
        await hass.services.async_call("media_player", "turn_on", {"entity_id": MP}, blocking=True)
    send.assert_awaited_once_with(hass, MAC, HOST)
    sleep.assert_awaited_once_with(1)
    mock_client.wake.assert_awaited_once()
    assert hass.states.get(MP).state == "on"  # right away, not at the next poll


async def test_a_poll_during_the_wake_does_not_turn_it_off(
    hass: HomeAssistant, mock_client: AsyncMock, mac_entry: MockConfigEntry, send: AsyncMock, freezer
) -> None:
    mock_client.is_awake.return_value = False
    await set_up(hass, mac_entry)
    gate = asyncio.Event()
    send.side_effect = lambda *args: gate.wait()
    task = hass.async_create_task(
        hass.services.async_call("media_player", "turn_on", {"entity_id": MP}, blocking=True)
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert hass.states.get(MP).state == "on"
    freezer.tick(SCAN_INTERVAL)  # the scheduled poll runs while the packet is on its way
    async_fire_time_changed(hass)
    for _ in range(20):
        await asyncio.sleep(0)
    mock_client.is_awake.return_value = True
    gate.set()
    await task
    await hass.async_block_till_done()
    mock_client.wake.assert_awaited_once()
    assert hass.states.get(MP).state == "on"


async def test_a_failed_wake_keeps_the_state(
    hass: HomeAssistant, mock_client: AsyncMock, mac_entry: MockConfigEntry, send: AsyncMock
) -> None:
    mock_client.is_awake.return_value = False
    await set_up(hass, mac_entry)
    mock_client.is_awake.return_value = True  # it answers the packet, but its remote API won't start
    mock_client.wake.side_effect = CannotConnect("no route")
    with pytest.raises(HomeAssistantError, match="no route"):
        await hass.services.async_call("media_player", "turn_on", {"entity_id": MP}, blocking=True)
    assert hass.states.get(MP).state == "off"


async def test_buttons_wake_from_deep_sleep(
    hass: HomeAssistant, mock_client: AsyncMock, mac_entry: MockConfigEntry, send: AsyncMock
) -> None:
    """As the TV's own remote does: a button pressed while it's off the network turns it on first."""
    mock_client.is_awake.return_value = False
    await set_up(hass, mac_entry)
    mock_client.is_awake.return_value = True
    await hass.services.async_call(
        "remote", "send_command", {"entity_id": "remote.living_room", "command": "home"}, blocking=True
    )
    send.assert_awaited_once_with(hass, MAC, HOST)
    mock_client.wake.assert_awaited_once()
    mock_client.press.assert_awaited_once_with("home")
    assert hass.states.get(MP).state == "on"


async def test_wakes_when_it_just_went_to_sleep(
    hass: HomeAssistant, mock_client: AsyncMock, mac_entry: MockConfigEntry, send: AsyncMock
) -> None:
    await set_up(hass, mac_entry)  # was on the network at the last poll
    mock_client.wake.side_effect = [CannotConnect("no route"), None]
    await hass.services.async_call("media_player", "turn_on", {"entity_id": MP}, blocking=True)
    send.assert_awaited_once()
    assert mock_client.wake.await_count == 2


async def test_no_wake_on_lan_without_the_mac_address(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry, send: AsyncMock
) -> None:
    mock_client.is_awake.return_value = False
    await set_up(hass, config_entry)
    mock_client.wake.side_effect = CannotConnect("no route")
    with pytest.raises(HomeAssistantError, match="no route"):
        await hass.services.async_call("media_player", "turn_on", {"entity_id": MP}, blocking=True)
    send.assert_not_awaited()
