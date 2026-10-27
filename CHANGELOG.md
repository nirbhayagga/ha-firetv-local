# Changelog

## 0.1.0 (unreleased)

First release.

- Pairing with the PIN the TV shows; no Amazon account, cloud or ADB. Fire TVs are found by DHCP discovery, and reauth and reconfigure are supported.
- Media player: power, volume and mute, play/pause, apps as sources, `play_media` and the media browser with app icons.
- Remote: D-pad, media and power buttons (held down with `hold_secs`), rewind and fast-forward, the Android TV integration's command names for universal-remote-card, and typing with `firetv_local.send_text`.
- Sleep timer: a select, a sensor for when it ends, and set and clear actions. It survives restarts.
- Wake-on-LAN from deep sleep, with the MAC address read while pairing.
- With the [firetv-reclaim](https://github.com/nirbhayagga/firetv-reclaim) watchdog:
  - settings for what the Home and remote buttons open, installed and removed apps, and screensaver timing;
  - sensors for the helper and the last boot;
  - the TV's real screen, app and playback state;
  - sideloaded apps and HDMI inputs as sources.
- A text entity for the TV's open text box, and the remote's current activity from the watchdog.
- Repair notices when the watchdog doesn't know the TV or refuses the password, an ADB connection sensor and an Update apps button.
- Diagnostics, with the token and addresses redacted.
- Tested on a Toshiba Fire TV Edition TV (Fire OS 6.7.1.1).

Before the first release, these changed from the pre-release code (not a concern for new installs):

- Select states are keys, not display text: `amazon_home` and `stock` on the Home and button selects, and `off` or a length such as `0:30:00` on the sleep timer. Automations written against `Amazon home`, `Stock`, `Off` or `30 minutes` need updating.
- The config flow has no Name field; the device is called Fire TV until renamed.
- The actions are registered when the integration loads, not per entity platform.
- `set_sleep_timer` with `native: true` sets the Fire TV's own sleep timer too, through the watchdog.

# Changelog
- With the watchdog: what's playing (title, artist, album, position) on the media player, `play_media` with the media type `url`, and a Restart remote API button.

## 0.1.0 (unreleased)

First release.

- Pairing with the PIN the TV shows; no Amazon account, cloud or ADB. Fire TVs are found by DHCP discovery, and reauth and reconfigure are supported.
- Media player: power, volume and mute, play/pause, apps as sources, `play_media` and the media browser with app icons.
- Remote: D-pad, media and power buttons (held down with `hold_secs`), rewind and fast-forward, the Android TV integration's command names for universal-remote-card, and typing with `firetv_local.send_text`.
- Sleep timer: a select, a sensor for when it ends, and set and clear actions. It survives restarts.
- Wake-on-LAN from deep sleep, with the MAC address read while pairing.
- With the [firetv-reclaim](https://github.com/nirbhayagga/firetv-reclaim) watchdog:
  - settings for what the Home and remote buttons open, installed and removed apps, and screensaver timing;
  - sensors for the helper and the last boot;
  - the TV's real screen, app and playback state;
  - sideloaded apps and HDMI inputs as sources.
- A text entity for the TV's open text box, and the remote's current activity from the watchdog.
- Repair notices when the watchdog doesn't know the TV or refuses the password, an ADB connection sensor and an Update apps button.
- Diagnostics, with the token and addresses redacted.
- Tested on a Toshiba Fire TV Edition TV (Fire OS 6.7.1.1).

Before the first release, these changed from the pre-release code (not a concern for new installs):

- Select states are keys, not display text: `amazon_home` and `stock` on the Home and button selects, and `off` or a length such as `0:30:00` on the sleep timer. Automations written against `Amazon home`, `Stock`, `Off` or `30 minutes` need updating.
- The config flow has no Name field; the device is called Fire TV until renamed.
- The actions are registered when the integration loads, not per entity platform.
