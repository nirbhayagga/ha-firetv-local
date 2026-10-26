"""Fixtures for Fire TV Local tests."""

from collections.abc import Generator
import copy
from pathlib import Path
from unittest.mock import AsyncMock, patch

from homeassistant.const import CONF_HOST, CONF_TOKEN
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.firetv_local.api import App
from custom_components.firetv_local.const import CONF_WATCHDOG_PASSWORD, CONF_WATCHDOG_URL, DOMAIN

HOST = "192.168.1.50"
MAC = "02:00:00:12:34:56"
ARP_HEADER = "IP address       HW type     Flags       HW address            Mask     Device\n"

URL = "http://homelab:8080"
BOOTED = 1761400000
# What the watchdog answers for /settings
REPLY = {
    "settings": {
        "home_app": "projectivy",
        "buttons": {"APP_1": "disneyplus", "SEARCH": "key:TV_INPUT_HDMI_1"},
        "apps": ["projectivy", "wholphin"],
        "remove": ["netflix"],
    },
    "status": {
        "reachable": True,
        "helper": True,
        "helper_wanted": True,
        "adb": "ok",
        "booted": BOOTED,
        "checked": BOOTED + 3600,
    },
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
PROJECTIVY = "com.spocky.projengmenu/com.spocky.projengmenu.ui.home.MainActivity"
# What it answers for /apps
APPS = [
    # Disney+ is in Amazon's list too, which names it
    {
        "id": "com.disney.disneyplus/com.bamtechmedia.dominguez.main.MainActivity",
        "name": "Disney+",
        "icon": "",
    },
    {"id": HDMI, "name": "HDMI 1", "icon": ""},
    {"id": PROJECTIVY, "name": "Projectivy", "icon": ""},
]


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


@pytest.fixture
def watchdog_cls() -> Generator[AsyncMock]:
    with (
        patch("custom_components.firetv_local.WatchdogClient", autospec=True) as cls,
        patch("custom_components.firetv_local.config_flow.WatchdogClient", new=cls),
    ):
        cls.return_value.device = f"{HOST}:5555"
        yield cls


@pytest.fixture
def mock_watchdog(watchdog_cls: AsyncMock) -> AsyncMock:
    """A WatchdogClient that looks after the TV, with REPLY's settings and APPS."""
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
