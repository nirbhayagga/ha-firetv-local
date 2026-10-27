"""Tests for the Fire TV API client, against mocked HTTP."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.firetv_local.api import (
    API_KEY,
    CannotConnect,
    FireTVClient,
    FireTVError,
    InvalidAuth,
    InvalidPin,
    PinScreenDisabled,
)

API = "https://1.2.3.4:8080"


@pytest.fixture
async def client(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> FireTVClient:
    return FireTVClient(async_get_clientsession(hass), "1.2.3.4", "token")


async def test_buttons(client: FireTVClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{API}/v1/FireTV?action=dpad_up", json={"description": "OK"})
    aioclient_mock.post(f"{API}/v1/FireTV?action=home", json={"description": "OK"})
    aioclient_mock.post(f"{API}/v1/media?action=play", json={"description": "OK"})
    await client.press("up")
    await client.press("home")
    await client.press("play_pause")
    bodies = [(str(url), data) for _, url, data, _ in aioclient_mock.mock_calls]
    assert bodies == [
        (f"{API}/v1/FireTV?action=dpad_up", b'{"keyActionType": "keyDown"}'),
        (f"{API}/v1/FireTV?action=dpad_up", b'{"keyActionType": "keyUp"}'),
        (f"{API}/v1/FireTV?action=home", None),  # the mock records an empty body as None
        (f"{API}/v1/media?action=play", None),
    ]
    headers = aioclient_mock.mock_calls[0][3]
    assert headers["X-Api-Key"] == API_KEY
    assert headers["X-Client-Token"] == "token"
    with pytest.raises(ValueError):
        await client.press("jump")


async def test_holding_a_button(client: FireTVClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{API}/v1/FireTV?action=dpad_down", json={"description": "OK"})
    aioclient_mock.post(f"{API}/v1/FireTV?action=home", json={"description": "OK"})
    with patch("custom_components.firetv_local.api.asyncio.sleep") as sleep:
        await client.press("down", 1.5)
        sleep.assert_awaited_once_with(1.5)
        await client.press("home", 1.5)  # one request, so it can't be held
        sleep.assert_awaited_once()

        sleep.side_effect = asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            await client.press("down", 1.5)
    bodies = [(str(url), data) for _, url, data, _ in aioclient_mock.mock_calls]
    down = f"{API}/v1/FireTV?action=dpad_down"
    assert bodies == [
        (down, b'{"keyActionType": "keyDown"}'),
        (down, b'{"keyActionType": "keyUp"}'),
        (f"{API}/v1/FireTV?action=home", None),
        (down, b'{"keyActionType": "keyDown"}'),
        (down, b'{"keyActionType": "keyUp"}'),  # released when the wait is cancelled
    ]


async def test_scan(client: FireTVClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{API}/v1/media?action=scan", json={"description": "OK"})
    await client.press("rewind")
    await client.press("fast_forward")
    with patch("custom_components.firetv_local.api.asyncio.sleep") as sleep:
        await client.press("fast_forward", 2)
    sleep.assert_awaited_once_with(2)
    assert [json.loads(data) for _, _, data, _ in aioclient_mock.mock_calls] == [
        {"direction": "back", "keyAction": {"keyActionType": "keyDown"}},
        {"direction": "back", "keyAction": {"keyActionType": "keyUp"}},
        {"direction": "forward", "keyAction": {"keyActionType": "keyDown"}},
        {"direction": "forward", "keyAction": {"keyActionType": "keyUp"}},
        {"direction": "forward", "keyAction": {"keyActionType": "keyDown"}},
        {"direction": "forward", "keyAction": {"keyActionType": "keyUp"}},
    ]


async def test_errors(client: FireTVClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{API}/v1/FireTV/status", status=403, json={"description": "unauthorized"})
    with pytest.raises(InvalidAuth):
        await client.status()
    aioclient_mock.clear_requests()
    aioclient_mock.post(
        f"{API}/v1/FireTV/pin/display",
        status=500,
        text="Error: android.content.ActivityNotFoundException: Unable to find explicit activity class",
    )
    with pytest.raises(PinScreenDisabled):
        await client.show_pin("Home Assistant")
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/v1/FireTV/keyboard", exc=TimeoutError)
    with pytest.raises(CannotConnect):
        await client.keyboard()
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{API}/v1/FireTV/app/x", status=400, json={"description": "Bad arguments"})
    with pytest.raises(FireTVError, match="Bad arguments"):
        await client.launch("x")


async def test_pin(client: FireTVClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(f"{API}/v1/FireTV/pin/verify", json={"description": "abc123"})
    assert await client.verify_pin("1234") == "abc123"
    assert client.token == "abc123"
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{API}/v1/FireTV/pin/verify", json={"description": ""})
    with pytest.raises(InvalidPin):
        await client.verify_pin("0000")


async def test_apps(client: FireTVClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(
        f"{API}/v1/FireTV/appsV2",
        json=[
            {"appId": "com.b", "name": "beta", "isInstalled": True},
            {"appId": "com.a", "name": "Alpha", "isInstalled": True, "tvIconArt": "https://x/a.png"},
            {"appId": "com.gone", "name": "Gone", "isInstalled": False},
            {"appId": "hdmi1", "name": "HDMI 1", "isInstalled": True, "isShortcutApp": True},
        ],
    )
    apps = await client.apps()
    assert [(a.package, a.name, a.icon) for a in apps] == [
        ("com.a", "Alpha", "https://x/a.png"),
        ("com.b", "beta", None),
    ]


async def test_status_and_capabilities(client: FireTVClient, aioclient_mock: AiohttpClientMocker) -> None:
    # As a Toshiba Fire TV Edition (Fire OS 6.7) answers
    status = {"osVersion": "Fire OS 6.7.1.1 (NS6711/5865)", "turnstileVersion": "125037410"}
    aioclient_mock.get(f"{API}/v1/FireTV/status", json=status)
    aioclient_mock.get(f"{API}/v1/FireTV", json={"isVolumeControlsSupported": True})
    assert await client.status() == status
    assert await client.capabilities() == {"isVolumeControlsSupported": True}
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/v1/FireTV", text="OK")
    assert await client.capabilities() == {}  # anything but an object is ignored


async def test_starts_the_api_only_when_asked(
    client: FireTVClient, aioclient_mock: AiohttpClientMocker
) -> None:
    refused = aiohttp.ClientConnectorError(MagicMock(), OSError(111, "Connection refused"))
    aioclient_mock.get(f"{API}/v1/FireTV/appsV2", exc=refused)
    with patch.object(client, "wake", AsyncMock()) as wake, pytest.raises(CannotConnect):
        await client.apps(wake=False)
    wake.assert_not_awaited()
    with patch.object(client, "wake", AsyncMock()) as wake, pytest.raises(CannotConnect):
        await client.apps()
    wake.assert_awaited_once()


async def test_is_awake(client: FireTVClient, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get("http://1.2.3.4:8009/apps/FireTVRemote", text="<service/>")
    assert await client.is_awake()
    aioclient_mock.clear_requests()
    aioclient_mock.get("http://1.2.3.4:8009/apps/FireTVRemote", exc=aiohttp.ClientError)
    assert not await client.is_awake()
