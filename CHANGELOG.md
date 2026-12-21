# Changelog

## 0.1.0 (2026-12-21)

First release.

- Pairing with the PIN the TV shows; no Amazon account, cloud or ADB. Fire TVs are found by DHCP discovery, and reauth and reconfigure are supported.
- Media player: power, volume and mute, play/pause, apps as sources, `play_media` and the media browser with app icons.
- Remote: D-pad, media and power buttons (held down with `hold_secs`), rewind and fast-forward, the Android TV integration's command names for universal-remote-card and Firemote, and typing with `firetv_local.send_text`.
- A text entity for the TV's open text box.
- Sleep timer: a select, a sensor for when it ends, and set and clear actions. It survives restarts.
- Wake-on-LAN from deep sleep, with the MAC address read while pairing.
- With the [firetv-reclaim](https://github.com/nirbhayagga/firetv-reclaim) watchdog:
  - settings for what the Home and remote buttons open, installed and removed apps, and screensaver timing;
  - the TV's real screen, app and playback state, and what's playing (title, artist, album, position);
  - sideloaded apps and HDMI inputs as sources, and `play_media` with the media type `url` for links and deep links;
  - the Fire TV's own sleep timer with `set_sleep_timer`'s `native: true`;
  - sensors for the helper, the ADB connection and the last boot, and Update apps and Restart remote API buttons;
  - repair notices when the watchdog doesn't know the TV or refuses the password.
- The integration's icon and logo, shown by Home Assistant 2026.3 and later from its own `brand` folder.
- Diagnostics, with the token and addresses redacted.
- Tested on a Toshiba Fire TV Edition TV (Fire OS 6.7.1.1).
