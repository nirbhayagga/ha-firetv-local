"""The Fire TV's MAC address, and waking it with a Wake-on-LAN packet from deep sleep, when it's off
the network and its DIAL service doesn't answer."""

from __future__ import annotations

import contextlib
import ipaddress
import socket

from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import format_mac

ARP_CACHE = "/proc/net/arp"
ATF_COM = 0x2  # the ARP entry is complete
WOL_PORT = 9


def _mac_from_arp(host: str) -> str | None:
    try:
        with open(ARP_CACHE, encoding="ascii") as f:
            rows = [line.split() for line in f.readlines()[1:]]
    except OSError:  # not Linux
        return None
    for row in rows:  # IP address, HW type, flags, HW address, mask, device
        if len(row) >= 4 and row[0] == host and int(row[2], 16) & ATF_COM:
            return format_mac(row[3])
    return None


def _resolve(host: str) -> str:
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return socket.gethostbyname(host)


async def async_resolve(hass: HomeAssistant, host: str) -> str:
    """host's IP address: itself if it is one, else what its name resolves to (OSError if it doesn't).
    The address is what's kept: the ARP cache, Wake-on-LAN and the watchdog's device names need it."""
    return await hass.async_add_executor_job(_resolve, host)


async def async_get_mac(hass: HomeAssistant, host: str) -> str | None:
    """The MAC address of host (an IP address) from the ARP cache, which has it once host was reached.
    None when Home Assistant isn't on the TV's network, e.g. in Docker without host networking."""
    return await hass.async_add_executor_job(_mac_from_arp, host)


def magic_packet(mac: str) -> bytes:
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16


def _send(mac: str, host: str) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        # Broadcast, and to the TV's address in case the network drops broadcasts
        for address in ("255.255.255.255", host):
            with contextlib.suppress(OSError):  # if neither arrives, the wake times out
                sock.sendto(magic_packet(mac), (address, WOL_PORT))


async def async_send_magic_packet(hass: HomeAssistant, mac: str, host: str) -> None:
    await hass.async_add_executor_job(_send, mac, host)
