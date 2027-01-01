# OC Tunneled Jukebox

The [OpenCreator Jukebox](https://github.com/pappicio/oc-jukebox) for the **SBC** (Raspberry, Radxa, Orange Pi, Banana Pi...) of a
Creator 5: melodies with the X/Y motors, and a bass line with the bed (Z motor), from a web page. In Python, standard library only:
nothing to compile, and nothing runs on the printer.

> **Disclaimer**
>
> This plugin is provided "as is", without warranty of any kind, express or implied. Whoever installs or uses it does so entirely at
> their own risk and under their own full responsibility. To the maximum extent permitted by law, the author accepts no
> liability of any kind for any damage, loss or injury, direct or indirect, to the printer, to prints, to property, to data or
> to people, arising from installing it, using it or not being able to use it. By installing it you accept these terms.
>
> Keep the bed clear and your hands out while it plays.

```sh
oc-plugin install https://github.com/pappicio/oc-tunneled-jukebox
```

Page: `http://<SBC IP>:8794/`, also in the menu of Mainsail. Italian / English.

Included, all traditional or public-domain tunes: Jingle Bells, Tu scendi dalle stelle, Astro del ciel (Silent Night),
We Wish You a Merry Christmas, Deck the Halls, Joy to the World.

## Printer or SBC?

The page, the songs and the moves are the same as in the version for the printer. **One is enough**: the installer stops if the
printer has its own. Before stopping it copies songs and settings here, so to move it: install it here (it stops),
`oc-plugin remove oc-jukebox` on the printer, install it here again.

## Which Klipper plays

| Printer mode | The moves go to |
|---|---|
| **Tunneled** | the Klipper of this SBC |
| **SoC** | the Klipper of the printer, through its Moonraker |

It is found out at every Play, there is nothing to set. If the mode changes while a song plays, it stops.

## What it does when you press Play

1. checks that the printer is not printing or busy
2. `G28`, then lowers the bed by 50 mm and moves to the center of the window
3. plays: each note is one straight move, always inside X 50-220, Y 45-205 (Settings; X can never pass 245, because the tool docks are
   approached from X250). The bed plays the bass in the same moves, always between its lowered position and 30 mm below it
4. at the end restores acceleration, minimum cruise ratio, motor bandwidth and the G-code state, and turns the motors off (Settings)

It stops by itself if a print starts, the motors are turned off or something else moves the head. Stop takes about 2-3 seconds: the
moves already queued in Klipper are finished. For an emergency use the emergency stop.

Movement, volume, format of the songs (RTTTL, with the bass as an optional fourth part):
[manual of oc-jukebox](https://github.com/pappicio/oc-jukebox#songs).

## On the touchscreen

With [HappyScreen](https://opencreatorcfw.github.io/happyscreen/) 0.8.0 or newer the touchscreen can have a **Jukebox** page. Turn on
**Add to HappyScreen** in the web page and tick the songs you want there; it is saved at once. It is off until you want it. On the
screen: **Settings**, **HappyPlugins**, or hold a widget on the home screen and add **Jukebox**.

- One button for each ticked song, and **Next** and **Stop** while one plays. It plays once, with the choices of the web page.
- **A song takes two taps**, because the head and the bed move: before the second one check that the bed is clear and nobody has their
  hands inside. Never during a print.
- It works in SoC and in tunneled mode, through Moonraker: nothing is asked while its page is closed. The API Server of the printer
  (1.34.0 or newer) puts the page there, and takes it away when it is turned off or the plugin is removed.

## Files

Songs and settings: `~/printer_data/oc_jukebox_data/` (`songs/*.rtttl`, `settings.conf`). They survive updates and uninstall. The
included songs are copied there once each: if you change or delete one, it does not come back. Nothing is written in the Klipper config.
Log: `oc-plugin logs oc-tunneled-jukebox`

## What it installs or checks

The OpenCreator plugins work together, so installing or updating any of them checks that these are present on both
machines, and installs the missing ones:

| Machine | Plugin | What it is for |
|---|---|---|
| Creator 5 | [api-server](https://github.com/pappicio/api-server) | dashboard of the Creator, SoC / tunneled switch, sync with the SBC |
| SBC | [oc-tunneled-mode-monitor](https://github.com/pappicio/oc-tunneled-mode-monitor) | dashboard of the SBC, SoC / tunneled switch, sync with the Creator |

The two machines find each other with OpenCreator's own link ([oc-plugin link](https://opencreatorcfw.github.io/cfw/rpi-klipper/link/)): mDNS is not needed any more. The plugins opencreator-mdns and oc-tunneled-mdns are removed when all the plugins on both machines are up to date.

For itself, this plugin also installs or checks:

- the Mainsail menu entry of the SBC

- After `oc-plugin link` nothing asks for a password. Without the link the installer asks user, SSH port and password of the
  other machine; the password goes to `ssh` only and is not stored.
- **An update asks nothing** when everything is there. During a print nothing is installed on the other machine.
- **Uninstalling** removes only this plugin, never the ones in the table.

## Tests

`python3 tests/run_tests.py` (the tests of oc-jukebox) and `python3 tests/test_modes.py [OC_JUKEBOX]`: with the C version built for the PC
it also checks that the G-code is the same, line by line. License: GPLv3.

`python3 tests/test_happyscreen.py`: the page of the touchscreen.
