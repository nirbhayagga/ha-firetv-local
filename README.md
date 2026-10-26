# Fire TV Local

A Home Assistant integration that controls an Amazon Fire TV (a Fire TV Edition TV or a Fire TV Stick) over your own network, through the remote API the Fire TV's phone app uses.

- No Amazon account, cloud or internet connection: pairing is a PIN on the TV.
- No ADB, so it doesn't take the device's single ADB slot from other tools.
- Power, D-pad and media buttons, volume, opening apps, and typing into the TV's text boxes (any characters, emoji included).

## Install

1. In HACS, open the menu > Custom repositories, add `https://github.com/nirbhayagga/ha-firetv-local` as an Integration, and download **Fire TV Local**.
2. Restart Home Assistant.
3. Settings > Devices & services > Add integration > **Fire TV Local**.
4. Enter the Fire TV's IP address. The TV shows a 4-digit PIN; enter it.

Give the Fire TV a fixed address in your router. If its address changes anyway, use **Reconfigure** on the integration; the pairing is kept.

## Entities

| Entity | What it does |
|---|---|
| `media_player.<name>` | on/off, volume up/down, play/pause, pause, and **source** to open an app |
| `remote.<name>` | buttons with `remote.send_command`, apps as **activities**, on/off, and the `firetv_local.send_text` action |

`remote.send_command` commands: `up`, `down`, `left`, `right`, `select`, `back`, `home`, `menu`, `play_pause`, `pause`, `volume_up`, `volume_down`, `mute`, `guide`, `sleep`. It takes `num_repeats` and `delay_secs`.

```yaml
action: remote.send_command
target:
  entity_id: remote.living_room_tv
data:
  command: [down, down, select]
```

Open an app by its name in the source list, or by package name:

```yaml
action: media_player.select_source
target:
  entity_id: media_player.living_room_tv
data:
  source: org.jellyfin.androidtv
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

## Options

The app list comes from Amazon. It leaves out apps not installed from the Appstore and can still list uninstalled ones. Under the integration's **Configure**:

- **Hide these apps:** drop apps from the list.
- **Extra apps:** add apps, one per line as `Name = package`, e.g. `Wholphin = com.github.damontecres.wholphin`.

## With the firetv-reclaim watchdog

[firetv-reclaim](https://github.com/nirbhayagga/firetv-reclaim)'s watchdog runs on a server with ADB access to the TVs. It keeps a chosen launcher on the Home button and lets the remote's buttons open any app or HDMI input. Give the integration its address under **Configure** (e.g. `http://homelab:8080`, plus its `REMOTE_PASSWORD` if set), and the TV gets these settings:

| Entity | What it does |
|---|---|
| `select.<name>_home_button` | what Home opens: an app, or Amazon's home screen |
| `select.<name>_app_button_1` ... `_alexa_button`, `_live_tv_button` | what each remote button opens: an app, an HDMI input, or what it normally does |
| `switch.<name>_install_<app>` | apps from the catalog the watchdog installs; off uninstalls. Apps not on the TV start out disabled |
| `switch.<name>_remove_<app>` | preinstalled apps the watchdog uninstalls; off puts them back |
| `button.<name>_apply_settings_again` | applies everything again now |
| `binary_sensor.<name>_home_and_buttons` | whether the helper behind the Home and button settings is running |
| `sensor.<name>_last_boot` | when the TV last booted from scratch |

Changes are saved in the watchdog's `firetv-<ip>.conf` for the TV, the same file its phone page edits, and applied within seconds. The TV has to be in the watchdog's `DEVICES`.

## Power state

The Fire TV's API can't say whether the screen is on: a sleeping Fire TV stays on the network and keeps answering. So the state is assumed:

- off after Home Assistant puts it to sleep, and while it's unreachable
- on after Home Assistant wakes it or sends it anything

If you turn it on or off with its own remote, Home Assistant won't know until one of those happens. Both on and off stay available in the UI.

Turning it on wakes the Fire TV over the network. On a Fire TV Edition TV that turns the screen on. A Fire TV Stick wakes too, but the TV it's plugged into only follows over HDMI-CEC, if that's enabled on the TV.

This only works while the Fire TV is still on the network. The tested Toshiba stays reachable for 6 minutes after it goes to sleep, then suspends fully and drops off the network; after that it shows as off, and only its own remote or power button turns it on.

## Troubleshooting

- **"The Fire TV's PIN screen app is disabled":** a debloat tool disabled `com.amazon.storm.lightning.tutorial`. Re-enable it: `adb shell pm enable com.amazon.storm.lightning.tutorial`.
- **Commands time out:** the Fire TV's API server occasionally stops answering until it's restarted. Restart the Fire TV, or with ADB: `adb shell am force-stop com.amazon.tv.turnstile`.
- **Pairing lost** (e.g. after a factory reset): Home Assistant asks to pair again; follow its notification.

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
