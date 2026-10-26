"""Tests for pairing, reauth, reconfigure and options."""

from unittest.mock import AsyncMock

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.firetv_local.api import CannotConnect, InvalidAuth, InvalidPin, PinScreenDisabled
from custom_components.firetv_local.const import CONF_EXTRA_APPS, CONF_HIDDEN_APPS, CONF_PIN, DOMAIN

from .conftest import HOST


async def _start(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: f" {HOST} ", CONF_NAME: "Living Room"}
    )


async def test_pairs_with_the_pin(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    result = await _start(hass)
    assert result["step_id"] == "pin"
    mock_client.wake.assert_awaited_once()
    mock_client.show_pin.assert_awaited_once()

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Living Room"
    assert result["data"] == {CONF_HOST: HOST, CONF_TOKEN: "new-token"}
    mock_client.verify_pin.assert_awaited_once_with("1234")


async def test_wrong_pin_can_be_retried(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    mock_client.verify_pin.side_effect = [InvalidPin, "new-token"]
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "0000"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_pin"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PIN: "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("error", "key"), [(CannotConnect, "cannot_connect"), (PinScreenDisabled, "pin_screen_disabled")]
)
async def test_pin_screen_errors(hass: HomeAssistant, mock_client: AsyncMock, error: type, key: str) -> None:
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
    mock_client.status.side_effect = InvalidAuth
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "192.168.1.60"})
    assert result["errors"] == {"base": "not_paired"}

    mock_client.status.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "192.168.1.61"})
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
