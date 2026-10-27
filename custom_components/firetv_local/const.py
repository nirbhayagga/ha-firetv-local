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
# The watchdog checks the TV every 10 seconds, and reads its screen, app and playback while asked.
WATCHDOG_INTERVAL = timedelta(seconds=10)
# What the watchdog saw is used for the TV's state while it's this recent.
LIVE_STATE_MAX_AGE = timedelta(seconds=60)
# and when it's from at least this long after Home Assistant turned the TV on or off, as the screen
# takes a moment to change.
LIVE_STATE_SETTLE = timedelta(seconds=5)
# How long a Fire TV takes to answer on the network after a Wake-on-LAN packet (about 5 seconds).
WAKE_ON_LAN_TIMEOUT = timedelta(seconds=30)
# The watchdog reads the choices and the app list (the TV's apps, its HDMI inputs) over ADB, so they're
# asked for rarely, and again sooner when the TV couldn't be read.
CHOICES_REFRESH = timedelta(minutes=15)
CHOICES_RETRY = timedelta(minutes=5)
WATCHDOG_DEVICE = "{host}:5555"  # how the watchdog names a TV

SERVICE_SEND_TEXT = "send_text"
ATTR_TEXT = "text"
ATTR_ENTER = "enter"

SERVICE_SET_SLEEP_TIMER = "set_sleep_timer"
SERVICE_CLEAR_SLEEP_TIMER = "clear_sleep_timer"
ATTR_NATIVE = "native"
# The lengths the TV's own sleep timer (in its quick menu) offers, on a Fire OS 6 TV.
NATIVE_SLEEP_TIMER_MINUTES = (5, 10, 15, 30, 60, 90, 120, 150, 180)
ATTR_DURATION = "duration"
# The sleep timer select's lengths, in minutes; the action takes any length from MIN to MAX.
SLEEP_TIMER_PRESETS = (15, 30, 45, 60, 90, 120)
SLEEP_TIMER_MIN = timedelta(minutes=1)
SLEEP_TIMER_MAX = timedelta(hours=24)
# A timer that ended while Home Assistant was restarting still puts the TV to sleep if it ended this
# recently; one that ended longer ago is dropped.
SLEEP_TIMER_GRACE = timedelta(minutes=5)
