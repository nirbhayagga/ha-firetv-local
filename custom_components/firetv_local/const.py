"""Constants for Fire TV Local."""

from datetime import timedelta
import logging

DOMAIN = "firetv_local"
LOGGER = logging.getLogger(__package__)

CONF_EXTRA_APPS = "extra_apps"
CONF_HIDDEN_APPS = "hidden_apps"
CONF_PIN = "pin"
CONF_WATCHDOG_URL = "watchdog_url"
CONF_WATCHDOG_PASSWORD = "watchdog_password"

# The name the Fire TV lists the pairing under.
PAIRING_NAME = "Home Assistant"
DEFAULT_NAME = "Fire TV"

SCAN_INTERVAL = timedelta(seconds=30)
APPS_REFRESH = timedelta(minutes=15)
WATCHDOG_INTERVAL = timedelta(seconds=30)
# The watchdog reads the choices (the TV's apps, its HDMI inputs) over ADB, so they're asked for rarely,
# and again sooner when the TV couldn't be read.
CHOICES_REFRESH = timedelta(minutes=15)
CHOICES_RETRY = timedelta(minutes=5)
WATCHDOG_DEVICE = "{host}:5555"  # how the watchdog names a TV

SERVICE_SEND_TEXT = "send_text"
ATTR_TEXT = "text"
ATTR_ENTER = "enter"
