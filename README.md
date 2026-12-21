# Fire TV Local

A Home Assistant integration that controls an Amazon Fire TV (a Fire TV Edition TV or a Fire TV Stick) over your own network, through the remote API the Fire TV's phone app uses.

- No Amazon account, cloud or internet connection: pairing is a PIN on the TV.
- No ADB, so it doesn't take the device's single ADB slot from other tools.
- Power, D-pad and media buttons (held down too), volume and mute, opening and browsing apps, a sleep timer, and typing into the TV's text boxes (any characters, emoji included). Rewind and fast-forward are sent as a key-down and key-up pair, which is what a Fire OS 6 TV accepts.
- Found on the network by itself, and turned on from deep sleep with Wake-on-LAN.
- Works with dashboard remotes: universal-remote-card's Fire TV layout and Firemote.

| The device page, with the watchdog's settings | What's playing |
| --- | --- |
| ![The Fire TV's device page in Home Assistant: media player, remote, sleep timer, text box and the watchdog's button and app settings](docs/device.png) | ![The media player showing Big Buck Bunny playing in YouTube, with play, volume and power controls](docs/media-player.png) |

## Install

1. In HACS, open the menu > Custom repositories, add `https://github.com/nirbhayagga/ha-firetv-local` as an Integration, and download **Fire TV Local**.
2. Restart Home Assistant.
3. A Fire TV that's on shows up under Settings > Devices & services > **Discovered**. Otherwise add it there with Add integration > **Fire TV Local** and its IP address (a name that resolves to it works too; the address is what's kept).
4. The TV shows a 4-digit PIN; enter it.

The device is called Fire TV; rename it on its device page, as with any device.

While pairing, Home Assistant reads the Fire TV's MAC address from its own ARP cache. That needs Home Assistant on the same network as the TV, which Docker's default bridge network isn't (use host networking). With the MAC address:

- a new address from the router is picked up when the Fire TV next asks for one
- turning it on works from [deep sleep](#power-state)

Without it, give the Fire TV a fixed address in your router, or use **Reconfigure** on the integration after it changes; the pairing is kept. Entries added before the MAC address was read get it the next time Home Assistant starts while the TV is on.

## Entities

| Entity | What it does |
|---|---|
| `media_player.<name>` | on/off, volume up/down, mute, play/pause, pause, **source** or `play_media` to open an app, `play_media` with the media type `url` to open a link or deep link (through the watchdog), browsing the apps, and with the watchdog what's playing: title, artist, album and position |
| `remote.<name>` | buttons with `remote.send_command`, apps as **activities**, on/off, and the `firetv_local.send_text` action |
| `text.<name>_text_box` | the text box open on the TV: setting it types there, for dashboards |
| `select.<name>_sleep_timer` | starts the [sleep timer](#sleep-timer), or clears it with Off |
| `sensor.<name>_sleep_timer_ends` | when the sleep timer puts the TV to sleep; unknown while it's off |

The device page shows the Fire OS version. A device that says it has no volume control gets no volume or mute buttons. Mute is a toggle: the Fire TV can't say whether it's muted, so the media player doesn't show it.

`remote.send_command` commands:

- buttons: `up`, `down`, `left`, `right`, `select`, `back`, `home`, `menu`, `play_pause`, `pause`, `rewind`, `fast_forward`, `volume_up`, `volume_down`, `mute`, `guide`
- `sleep` and `wake`, the same as turning the TV off and on; `power` turns it off if it's on and on if it's off, by the [assumed state](#power-state)
- `enter`: the open text box's Next/Go key, or `select` when no text box is open
- `backspace`: deletes the last character in the open text box

It takes `num_repeats`, `delay_secs` and `hold_secs`. `hold_secs` keeps a button down that long, e.g. to scroll a list or keep fast-forwarding; it works for the D-pad, `select`, `menu`, the volume buttons, `rewind` and `fast_forward`, and the others are just pressed.

```yaml
action: remote.send_command
target:
  entity_id: remote.living_room_tv
data:
  command: [down, down, select]
```

```yaml
action: remote.send_command
target:
  entity_id: remote.living_room_tv
data:
  command: fast_forward
  hold_secs: 3
```

It also takes the Android TV integration's command names, which dashboard remotes send:

- `UP`, `DOWN`, `LEFT`, `RIGHT`, `CENTER`, `BACK`, `HOME`, `MENU`, `VOLUME_UP`, `VOLUME_DOWN`, `MUTE`, `PLAY_PAUSE`, `PAUSE`, `REWIND`, `FAST_FORWARD`, `ENTER`
- `SLEEP` or `SUSPEND`, `WAKEUP` or `RESUME`, and `POWER`
- ADB's `input text "..."`, which adds the text to the open text box; `input keyevent 67` (backspace) and `input keyevent 66` (Enter)

Anything else, like `SETTINGS` or other ADB commands, fails with an error that lists the commands.

Open an app by its name in the source list, or by package name:

```yaml
action: media_player.select_source
target:
  entity_id: media_player.living_room_tv
data:
  source: org.jellyfin.androidtv
```

`media_player.play_media` does the same with the media type `app`, and the media browser lists the apps with their icons:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.living_room_tv
data:
  media_content_type: app
  media_content_id: Jellyfin
```

With the [watchdog](#with-the-firetv-reclaim-watchdog), the media type `url` opens a link or a deep link in the app that handles it, e.g. a YouTube video or a Jellyfin item:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.living_room_tv
data:
  media_content_type: url
  media_content_id: "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
```

Type into the text box that's open on the TV (it replaces what's there), and optionally press its Next/Go key:

```yaml
action: firetv_local.send_text
target:
  entity_id: remote.living_room_tv
data:
  text: "the bear"
  enter: true
```

## Sleep timer

Pick a length (`0:15:00` to `2:00:00`) on `select.<name>_sleep_timer`, or set any length from 1 minute to 24 hours with an action (a length that isn't in the list joins it while it runs):

```yaml
action: firetv_local.set_sleep_timer
target:
  entity_id: media_player.living_room_tv
data:
  duration: "01:15:00"
```

With `native: true` and the [watchdog](#with-the-firetv-reclaim-watchdog) set up, the action also sets the Fire TV's own sleep timer (the one in its quick menu, which the watchdog drives through the remote API), with one of the lengths the TV offers: 5, 10, 15, 30, 60, 90, 120, 150 or 180 minutes. Home Assistant's timer then only backs it up: when it ends, it asks the watchdog whether the TV's timer is still running, and presses nothing if the TV has already gone to sleep or the timer was turned off on the TV.

`firetv_local.clear_sleep_timer` cancels it, as does `off` on the select. When the timer ends, the TV goes to sleep the same way as turning it off, unless it's already off. Turning the TV off from Home Assistant in any other way clears the timer.

It survives a Home Assistant restart. A timer that ended while Home Assistant was down puts the TV to sleep when it starts again, if it ended less than 5 minutes before; an older one is dropped.

## Dashboard cards

**[universal-remote-card](https://github.com/Nerwyn/universal-remote-card):** in the card's editor, set the platform to **Fire TV**, the remote to `remote.<name>` and the media player to `media_player.<name>`. Its buttons go through `remote.send_command` with the command names above, long presses with `hold_secs`, and its app shortcuts through `media_player.select_source`. Its keyboard sends ADB text commands, which work through the remote; if you set a separate keyboard entity, use the remote too, because with a media player the card calls `androidtv.adb_command`. Its search needs ADB, so it isn't supported.

**[Firemote](https://github.com/PRProd/HA-Firemote)** expects the Android TV integration, so point its buttons at the remote with `button_overrides`:

```yaml
type: custom:firemote-card
entity: media_player.living_room_tv
device_family: amazon-fire
device_type: fire_tv_4_series  # your model, from the card's editor
button_overrides:
  power-button:
    action: remote.send_command
    target:
      entity_id: remote.living_room_tv
    data:
      command: power
  up-button:
    action: remote.send_command
    target:
      entity_id: remote.living_room_tv
    data:
      command: up
  center-button:
    action: remote.send_command
    target:
      entity_id: remote.living_room_tv
    data:
      command: select
  # The same for down-button, left-button, right-button, back-button, home-button,
  # hamburger-button (menu), playpause-button (play_pause), rewind-button (rewind),
  # fastforward-button (fast_forward), volume-up-button, volume-down-button and mute-button.
```

## Options

The app list comes from Amazon. It leaves out apps not installed from the Appstore and can still list uninstalled ones. With the [watchdog](#with-the-firetv-reclaim-watchdog), the TV's sideloaded apps and its launcher's HDMI inputs are added. Under the integration's **Configure**:

- **Hide these apps:** drop apps from the list.
- **Extra apps:** add apps, one per line as `Name = package`, e.g. `Wholphin = com.github.damontecres.wholphin`.

Clearing a field clears the setting.

## With the firetv-reclaim watchdog

[firetv-reclaim](https://github.com/nirbhayagga/firetv-reclaim)'s watchdog runs on a server with ADB access to the TVs. It keeps a chosen launcher on the Home button and lets the remote's buttons open any app or HDMI input. Give the integration its address under **Configure** (e.g. `http://homelab:8080`, plus its `REMOTE_PASSWORD` if set), and the TV gets these settings:

| Entity | What it does |
|---|---|
| `select.<name>_home_button` | what Home opens: an app by name, or `amazon_home` |
| `select.<name>_app_button_1` ... `_alexa_button`, `_live_tv_button` | what each remote button opens: an app or HDMI input by name, or `stock` for what it normally does |
| `switch.<name>_install_<app>` | apps from the catalog the watchdog installs; off uninstalls. Apps not on the TV start out disabled |
| `switch.<name>_remove_<app>` | preinstalled apps the watchdog uninstalls; off puts them back |
| `number.<name>_screensaver_delay` | minutes idle before the screensaver starts; with Aerial Views installed by the watchdog |
| `number.<name>_screensaver_run_time` | seconds the screensaver plays before the TV sleeps, 0 for never; with Aerial Views installed |
| `button.<name>_apply_settings_again` | applies everything again now |
| `button.<name>_update_apps` | installs newer releases of the apps the watchdog installed |
| `button.<name>_restart_remote_api` | restarts the TV's remote API over ADB, for when it stops answering Home Assistant |
| `binary_sensor.<name>_home_and_buttons` | whether the helper behind the Home and button settings is running; unknown when nothing is set to open |
| `sensor.<name>_adb_connection` | whether the watchdog can reach the TV over ADB: connected, waiting for you to allow USB debugging on the TV, or held by another computer |
| `sensor.<name>_last_boot` | when the TV last booted from scratch |

The remote shows the app in front as its current activity. A repair notice appears under Settings when the watchdog doesn't know the TV (e.g. its address changed) or refuses the password. Changing the other options doesn't need the watchdog to be up; the address and password are checked when they change, and leaving the password empty keeps the saved one.

Changes are saved in the watchdog's `firetv-<ip>.conf` for the TV, the same file its phone page edits, and applied within seconds. The TV has to be in the watchdog's `DEVICES`.

The watchdog also gives the media player the TV's [real state](#power-state) and what's on, and adds the sideloaded apps and HDMI inputs to its sources, which it opens over ADB.

## Power state

With the [watchdog](#with-the-firetv-reclaim-watchdog), the media player shows what the watchdog last read over ADB, every 10 seconds:

| State | When |
|---|---|
| off | the screen is off |
| idle | the screensaver is on |
| playing, paused | the app in front says so |
| on | otherwise |

It also shows the app in front as the source. For a few seconds after Home Assistant turns the TV on or off, and when the watchdog's reading is over a minute old, it falls back to the assumed state.

Without the watchdog, the Fire TV's API can't say whether the screen is on: a sleeping Fire TV stays on the network and keeps answering. So the state is assumed:

- off after Home Assistant puts it to sleep, and while it's unreachable
- on after Home Assistant wakes it or sends it anything

If you turn it on or off with its own remote, Home Assistant won't know until one of those happens. Both on and off stay available in the UI.

Turning it on wakes the Fire TV over the network. On a Fire TV Edition TV that turns the screen on. A Fire TV Stick wakes too, but the TV it's plugged into only follows over HDMI-CEC, if that's enabled on the TV.

The tested Toshiba stays on the network for 6 minutes after it goes to sleep, then suspends fully and drops off. From there, turning it on takes a Wake-on-LAN packet, which Home Assistant sends when it knows the Fire TV's [MAC address](#install); the Toshiba answered 4 seconds later. Without the MAC address, only its own remote or power button turns it on then.

## Troubleshooting

- **"The Fire TV's PIN screen app is disabled":** a debloat tool disabled `com.amazon.storm.lightning.tutorial`. Re-enable it: `adb shell pm enable com.amazon.storm.lightning.tutorial`.
- **Commands time out:** the Fire TV's API server occasionally stops answering until it's restarted. Restart the Fire TV, or with ADB: `adb shell am force-stop com.amazon.tv.turnstile`.
- **Pairing lost** (e.g. after a factory reset): Home Assistant asks to pair again; follow its notification.
- **Reporting a problem:** attach the integration's diagnostics (the device page > Download diagnostics). The pairing token, addresses and the watchdog's password are left out.

## Removal

Delete the integration from Settings > Devices & services. That also deletes its saved sleep timer. The pairing stays on the TV; to drop it there, open the Fire TV's Settings > Controllers & Bluetooth Devices > Fire TV App and forget "Home Assistant".

## Tested

| Device | Fire OS |
|---|---|
| Toshiba Fire TV Edition 4K (AFTKMST12) | 6.7.1.1 |

Other Fire OS 6 to 8 devices use the same API but haven't been tried yet.

## How it works

The Fire TV runs an HTTPS server on port 8080 (self-signed certificate) for Amazon's phone app. It starts when asked through the device's DIAL service on port 8009, which also wakes the device. Requests carry a fixed API key and, after pairing, the client token the PIN exchange returned. Home Assistant polls the DIAL port, which doesn't start or wake anything.

Part of [firetv-reclaim](https://github.com/nirbhayagga/firetv-reclaim), which debloats Fire TVs and replaces their home screen; this integration also works without it.

## Development

```sh
pip install -r requirements_test.txt
pytest
```

Releases are `v*` tags matching `version` in `manifest.json`; the tag's section of [CHANGELOG.md](CHANGELOG.md) becomes the release notes. CI runs the tests against the newest Home Assistant and the oldest one `hacs.json` allows.

`custom_components/firetv_local/brand/` holds the icon and logo. Home Assistant 2026.3 and later show them from there, so they aren't in [home-assistant/brands](https://github.com/home-assistant/brands); older versions show a placeholder.

## License

MIT, see [LICENSE](LICENSE).
