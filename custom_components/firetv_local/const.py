"""Constants for Fire TV Local."""

from datetime import timedelta
import logging

DOMAIN = "firetv_local"
LOGGER = logging.getLogger(__package__)

CONF_EXTRA_APPS = "extra_apps"
CONF_HIDDEN_APPS = "hidden_apps"
CONF_PIN = "pin"

# The name the Fire TV lists the pairing under.
PAIRING_NAME = "Home Assistant"
DEFAULT_NAME = "Fire TV"

SCAN_INTERVAL = timedelta(seconds=30)
APPS_REFRESH = timedelta(minutes=15)

SERVICE_SEND_TEXT = "send_text"
ATTR_TEXT = "text"
ATTR_ENTER = "enter"
