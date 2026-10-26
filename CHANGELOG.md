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
- Diagnostics, with the token and addresses redacted.
- Tested on a Toshiba Fire TV Edition TV (Fire OS 6.7.1.1).
