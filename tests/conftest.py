"""Fixtures for Fire TV Local tests."""

from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, patch

from homeassistant.const import CONF_HOST, CONF_TOKEN
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.firetv_local.api import App
from custom_components.firetv_local.const import DOMAIN

HOST = "192.168.1.50"
MAC = "02:00:00:12:34:56"
ARP_HEADER = "IP address       HW type     Flags       HW address            Mask     Device\n"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Lets Home Assistant load the integration from custom_components."""


@pytest.fixture(autouse=True)
def arp_cache(tmp_path: Path) -> Generator[Path]:
    """The host's ARP cache, empty unless a test adds the TV."""
    path = tmp_path / "arp"
    path.write_text(ARP_HEADER)
    with patch("custom_components.firetv_local.lan.ARP_CACHE", str(path)):
        yield path


@pytest.fixture
def mock_client() -> Generator[AsyncMock]:
    """A FireTVClient whose device is on, with two apps."""
    with (
        patch("custom_components.firetv_local.FireTVClient", autospec=True) as cls,
        patch("custom_components.firetv_local.config_flow.FireTVClient", new=cls),
    ):
        client = cls.return_value
        client.host = HOST
        client.is_awake.return_value = True
        client.apps.return_value = [
            App("com.disney.disneyplus", "Disney+", "https://example.com/disney.png"),
            App("org.jellyfin.androidtv", "Jellyfin", None),
        ]
        client.verify_pin.return_value = "new-token"
        client.status.return_value = {
            "osVersion": "Fire OS 6.7.1.1 (NS6711/5865)",
            "turnstileVersion": "125037410",
        }
        client.capabilities.return_value = {"isVolumeControlsSupported": True}
        client.keyboard.return_value = {"state": "text", "text": ""}
        yield client


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, title="Living Room", data={CONF_HOST: HOST, CONF_TOKEN: "token"})
