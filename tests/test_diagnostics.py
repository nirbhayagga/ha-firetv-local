"""Tests for the diagnostics download."""

from unittest.mock import AsyncMock

from homeassistant.const import CONF_HOST, CONF_TOKEN
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.firetv_local.const import CONF_WATCHDOG_PASSWORD, CONF_WATCHDOG_URL, DOMAIN

from .conftest import HOST, MAC

REDACTED = "**REDACTED**"


async def test_diagnostics(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, mock_client: AsyncMock
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Living Room",
        data={CONF_HOST: HOST, CONF_TOKEN: "secret-token"},
        options={CONF_WATCHDOG_URL: "http://homelab:8080", CONF_WATCHDOG_PASSWORD: "pw"},
        unique_id=MAC,
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diagnostics["entry"]["data"] == {CONF_HOST: REDACTED, CONF_TOKEN: REDACTED}
    assert diagnostics["entry"]["options"] == {CONF_WATCHDOG_URL: REDACTED, CONF_WATCHDOG_PASSWORD: REDACTED}
    assert diagnostics["entry"]["unique_id"] == REDACTED
    assert diagnostics["tv"]["state"]["apps"] == {
        "Disney+": "com.disney.disneyplus",
        "Jellyfin": "org.jellyfin.androidtv",
    }
    assert diagnostics["tv"]["capabilities"] == {"isVolumeControlsSupported": True}
    text = str(diagnostics)
    for secret in ("secret-token", HOST, MAC, "homelab", "'pw'"):
        assert secret not in text
