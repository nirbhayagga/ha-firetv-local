"""Tests for pairing, discovery, reauth, reconfigure and options."""

from pathlib import Path
import socket
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_DHCP, SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.firetv_local.api import (
    CannotConnect,
    FireTVError,
    InvalidAuth,
    InvalidPin,
    PinScreenDisabled,
)
from custom_components.firetv_local.const import (
    CONF_EXTRA_APPS,
    CONF_HIDDEN_APPS,
    CONF_PIN,
    CONF_WATCHDOG_PASSWORD,
    CONF_WATCHDOG_URL,
    DOMAIN,
)
from custom_components.firetv_local.watchdog import WatchdogError

from .conftest import HOST, MAC

DHCP = DhcpServiceInfo(ip=HOST, hostname="amazon-a1b2c3d4e", macaddress=MAC.replace(":", ""))


async def _start(hass: HomeAssistant, host: str = f" {HOST} ") -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: host})


async def test_pairs_with_the_pin(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    result = await _start(hass)
    assert result["step_id"] == "pin"
    mock_client.wake.assert_awaited_once()
    mock_client.show_pin.assert_awaited_once()

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Fire TV"
    assert result["data"] == {CONF_HOST: HOST, CONF_TOKEN: "new-token"}
    mock_client.verify_pin.assert_awaited_once_with("1234")


def add_to_arp(arp_cache: Path) -> None:
    with arp_cache.open("a") as f:
        f.write(f"{HOST}     0x1         0x2         {MAC.upper()}     *        eth0\n")


async def test_reads_the_mac_address(hass: HomeAssistant, mock_client: AsyncMock, arp_cache: Path) -> None:
    add_to_arp(arp_cache)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "1234"})
    assert result["result"].unique_id == MAC


async def test_same_tv_at_a_new_address(hass: HomeAssistant, mock_client: AsyncMock, arp_cache: Path) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: "192.168.1.9", CONF_TOKEN: "t"}, unique_id=MAC)
    entry.add_to_hass(hass)
    add_to_arp(arp_cache)
    result = await _start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == HOST
    mock_client.show_pin.assert_not_awaited()  # nothing shows on a TV that's already set up


async def test_a_name_is_resolved_to_the_address(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    # The address is what everything else (Wake-on-LAN, DHCP updates, the watchdog) goes by.
    with patch("custom_components.firetv_local.lan.socket.gethostbyname", return_value=HOST) as resolve:
        result = await _start(hass, "firetv.lan")
    resolve.assert_called_once_with("firetv.lan")
    assert result["step_id"] == "pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "1234"})
    assert result["data"][CONF_HOST] == HOST


async def test_unreachable_host(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    with patch("custom_components.firetv_local.lan.socket.gethostbyname", side_effect=socket.gaierror):
        result = await _start(hass, "nope.lan")
    assert result["errors"] == {"base": "cannot_connect"}

    mock_client.is_awake.return_value = False
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["errors"] == {"base": "cannot_connect"}
    mock_client.show_pin.assert_not_awaited()


async def test_dhcp_discovery(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP)
    assert result["step_id"] == "discovery_confirm"
    assert result["description_placeholders"] == {"host": HOST}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Fire TV"
    assert result["result"].unique_id == MAC


async def test_dhcp_pin_error(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP)
    mock_client.show_pin.side_effect = CannotConnect
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "discovery_confirm"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_dhcp_updates_the_address(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: "192.168.1.9", CONF_TOKEN: "t"}, unique_id=MAC)
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP)
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == HOST


async def test_dhcp_skips_other_amazon_devices(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    mock_client.is_awake.return_value = False  # e.g. an Echo
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_firetv"


@pytest.mark.parametrize("with_mac", [True, False])
async def test_adding_a_discovered_tv_by_hand(
    hass: HomeAssistant, mock_client: AsyncMock, arp_cache: Path, with_mac: bool
) -> None:
    """A TV waiting under Discovered, added by hand: one flow, and no PIN before the abort."""
    if with_mac:
        add_to_arp(arp_cache)
    await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP)
    result = await _start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_in_progress"
    mock_client.show_pin.assert_not_awaited()


async def test_wrong_pin_can_be_retried(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    mock_client.verify_pin.side_effect = [InvalidPin, "new-token"]
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "0000"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_pin"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("error", "key"), [(CannotConnect, "cannot_connect"), (FireTVError("500"), "unknown")]
)
async def test_pin_errors(hass: HomeAssistant, mock_client: AsyncMock, error: Exception, key: str) -> None:
    mock_client.verify_pin.side_effect = error
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "1234"})
    assert result["step_id"] == "pin"
    assert result["errors"] == {"base": key}


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (CannotConnect, "cannot_connect"),
        (PinScreenDisabled, "pin_screen_disabled"),
        (FireTVError("500"), "unknown"),
    ],
)
async def test_pin_screen_errors(
    hass: HomeAssistant, mock_client: AsyncMock, error: Exception, key: str
) -> None:
    mock_client.show_pin.side_effect = error
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": key}


async def test_same_host_twice_aborts(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await _start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_pairs_again(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    mock_client.show_pin.side_effect = [CannotConnect, None]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "cannot_connect"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "1234"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_TOKEN] == "new-token"
    await hass.async_block_till_done()  # the entry reloads with the new token


async def test_reconfigure_changes_the_address(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    for error, key in (
        (InvalidAuth, "not_paired"),
        (CannotConnect, "cannot_connect"),
        (FireTVError("500"), "unknown"),
    ):
        mock_client.status.side_effect = error
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: "192.168.1.60"}
        )
        assert result["errors"] == {"base": key}

    mock_client.status.side_effect = None
    with patch("custom_components.firetv_local.lan.socket.gethostbyname", return_value="192.168.1.61"):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "firetv.lan"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data == {CONF_HOST: "192.168.1.61", CONF_TOKEN: "token"}
    await hass.async_block_till_done()  # the entry reloads with the new address


async def test_options_hide_and_add_apps(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HIDDEN_APPS: [], CONF_EXTRA_APPS: "Wholphin com.github.damontecres.wholphin"}
    )
    assert result["errors"] == {CONF_EXTRA_APPS: "invalid_extra_apps"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_HIDDEN_APPS: ["org.jellyfin.androidtv"],
            CONF_EXTRA_APPS: "Wholphin = com.github.damontecres.wholphin\n",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    state = hass.states.get("media_player.living_room")
    assert state.attributes["source_list"] == ["Disney+", "Wholphin"]

    # Cleared fields are left out of what the form sends, and so cleared
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert config_entry.options == {}
    state = hass.states.get("media_player.living_room")
    assert state.attributes["source_list"] == ["Disney+", "Jellyfin"]


async def test_options_without_the_entry_loaded(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """E.g. after a factory reset: the entry failed to load, and Configure still opens."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["data_schema"].schema[CONF_HIDDEN_APPS].config["options"] == []


async def test_options_keep_the_watchdog_password(
    hass: HomeAssistant, mock_client: AsyncMock, watchdog_cls: AsyncMock, mock_watchdog: AsyncMock
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: HOST, CONF_TOKEN: "token"},
        options={CONF_WATCHDOG_URL: "http://homelab:8080", CONF_WATCHDOG_PASSWORD: "pw"},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    clients = watchdog_cls.call_count

    result = await hass.config_entries.options.async_init(entry.entry_id)
    # The password isn't sent back to the browser; an empty field keeps it.
    suggested = {str(k): (k.description or {}).get("suggested_value") for k in result["data_schema"].schema}
    assert suggested[CONF_WATCHDOG_URL] == "http://homelab:8080"
    assert suggested[CONF_WATCHDOG_PASSWORD] is None
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_WATCHDOG_URL: "http://homelab:8080", CONF_HIDDEN_APPS: ["org.jellyfin.androidtv"]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_WATCHDOG_PASSWORD] == "pw"
    await hass.async_block_till_done(wait_background_tasks=True)
    # Unchanged, so it wasn't checked: other options can be saved while the watchdog is down
    assert watchdog_cls.call_count == clients + 1  # the reloaded entry's own client

    # A new password is checked, and kept
    mock_watchdog.settings.side_effect = WatchdogError("boom")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_WATCHDOG_URL: "http://homelab:8080", CONF_WATCHDOG_PASSWORD: "new"}
    )
    assert result["errors"] == {"base": "unknown"}
    mock_watchdog.settings.side_effect = None
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_WATCHDOG_URL: "http://homelab:8080", CONF_WATCHDOG_PASSWORD: "new"}
    )
    assert result["data"][CONF_WATCHDOG_PASSWORD] == "new"
    await hass.async_block_till_done(wait_background_tasks=True)

    # Clearing the address drops the watchdog, password included
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_WATCHDOG_URL: " "})
    assert result["data"] == {}
    await hass.async_block_till_done(wait_background_tasks=True)
