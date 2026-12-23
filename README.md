# Hi-Fi remote for a Raspberry Pi Deezer player

A small web app, opened from your phone, to control a Raspberry Pi that plays
Deezer (web player) into a USB DAC: playback, search, library, sound tuning with
EasyEffects and a live spectrum.

No Bluetooth: the audio never leaves the Pi → USB → DAC chain. The phone is only
a remote control, over Wi-Fi.

## Features

- **Now playing** (*En cours*): high-resolution cover art, title, artist, album,
  year, seek bar, previous / play / next, like button and an "Up next" queue.
  It also shows the source format and what the DAC actually receives, e.g.
  `Deezer FLAC 16 bits · 44,1 kHz → DAC 32 bits · 192 kHz (rééchantillonné)`.
  A sleep timer (*Minuterie*) pauses playback after 15, 30 or 60 minutes; it
  lives in the server process, so a restart clears it.
- **Search** (*Chercher*): tracks, albums, artists, with album and artist pages.
- **My music** (*Ma musique*): Flow and its moods, playlists and liked tracks
  (open, play or shuffle), followed artists and albums.
- **Sound** (*Son*): live spectrum (48 bands, 25 Hz – 20 kHz) and EasyEffects'
  10-band equalizer: enable or bypass, switch presets, preamp, band gains, reset
  to flat, save a preset.
- **Play history** (*Écoutes*): the tracks played, grouped by day, at the phone's local
  time. Tap one to play it again, or remove it from the history. They are recorded on
  the Pi even when no phone has the page open (see [Recorded plays](#recorded-plays)).
- Installable as an app on the home screen (PWA).

The interface is in French.

## How it works

```
phone ──HTTP :8090──▶ server.py ──DevTools :9222──▶ Chromium (deezer.com)
                          │
                          ├── D-Bus MPRIS (fallback when DevTools is unavailable)
                          ├── GSettings + CLI ──▶ EasyEffects
                          └── pw-record (DAC monitor) ──▶ FFT ──▶ spectrum (SSE)
```

- `server.py`: HTTP server (Python standard library only). It injects a small
  script into the Deezer tab through the Chrome DevTools Protocol and drives the
  page's own player (`window.dzPlayer`) and the site's internal API. The public
  API at `api.deezer.com` is used for search and 1000 px cover art.
- `sound.py`: EasyEffects control (GSettings and command line), the DAC's real
  output format read from `/proc/asound`, and the spectrum, computed with numpy
  from `pw-record`.
- `sleep_timer.py`: the sleep timer, tested without Chromium or D-Bus by
  `python3 -m unittest discover -s tests`.
- `player_watch.py`: reads the player's state every 2 seconds in the background and
  tells its subscribers when the track or the playback status changes.
- `plays.py`: works out from those readings what was really listened to, records it in
  SQLite and reads the history back page by page.
- `demo_player.py`, `demo_sound.py`: the simulated player of the demo mode (below).
- `static/`: the interface, plain HTML/JS with no dependencies.

> Playback control relies on the internals of Deezer's web player, which are
> neither documented nor guaranteed: a site update can break it. This is a
> personal project, not affiliated with Deezer.

## Installing on the Pi

Tested on a Raspberry Pi 5 running Raspberry Pi OS (trixie), with a labwc
(Wayland) session, PipeWire, a USB DAC and a Deezer account signed in in
Chromium.

1. Packages:

   ```sh
   sudo apt install python3-websocket python3-dbus python3-gi python3-numpy \
                    pipewire-bin easyeffects
   ```

2. Copy this folder to `~/deezer-remote`.

3. Start Chromium on Deezer with the DevTools port open, in
   `~/.config/labwc/autostart` (the port only listens on 127.0.0.1):

   ```sh
   chromium --app=https://www.deezer.com/fr/ \
            --user-data-dir=$HOME/.config/chromium-deezer \
            --remote-debugging-port=9222 \
            --autoplay-policy=no-user-gesture-required &
   ```

   `restart-chromium.sh` restarts that Chromium from this line (handy after
   editing it, or from an SSH session).

4. Start EasyEffects as a service with the session, with
   `~/.config/autostart/easyeffects-service.desktop`:

   ```ini
   [Desktop Entry]
   Type=Application
   Name=EasyEffects (service)
   Exec=easyeffects --gapplication-service
   ```

5. Install the server as a user service:

   ```sh
   mkdir -p ~/.config/systemd/user
   cp ~/deezer-remote/deezer-remote.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now deezer-remote
   ```

6. Open `http://<pi-address>:8090` on your phone, then "Add to home screen".

Optional environment variables: `REMOTE_HOST` (default `0.0.0.0`),
`REMOTE_PORT` (default `8090`), `CDP_PORT` (default `9222`), `REMOTE_DATA_DIR`
(default `~/.local/share/deezer-remote`, where plays are recorded).

`REMOTE_DEMO` and `REMOTE_DEMO_SPEED` are described below.

### Tip: turn off Wi-Fi power saving

The Pi's Wi-Fi power saving delays packets and makes the spectrum stutter. To
turn it off on the connection in use:

```sh
sudo nmcli connection modify "<connection-name>" 802-11-wireless.powersave 2
```

## Recorded plays

Plays are kept in `plays.db`, an SQLite database created in `REMOTE_DATA_DIR` the first
time the server starts. Its `plays` table holds one row per play: Deezer track id, title,
artist, album, their ids, cover, duration, start (UTC) and time really listened, in
seconds.

- A play counts from 30 seconds listened, or half the track when it lasts less than a
  minute. Anything shorter is not kept.
- Pauses and jumps within the track are not counted as listening. A track played again
  from its beginning is a new play.
- The play in progress is saved every 20 seconds. After a restart, a track still in
  progress continues its play.
- Recording needs Chromium's DevTools port: MPRIS alone does not give Deezer's ids.
- If Chromium is missing or the database cannot be used, the remote keeps working and
  the error goes to the log (`journalctl --user -u deezer-remote`). An unreadable
  database is never overwritten: move it away and a new one is created.

The *Écoutes* tab reads and edits this history through two requests:

- `GET /api/plays?before=<id>&limit=50` returns `{"plays": [...], "more": true}`, latest
  first. `before` is the id of the last play already received, left out for the first
  page; `limit` is 50 by default, 200 at most; `more` tells whether older plays remain.
- `DELETE /api/plays/<id>` removes one play for good. Removing the play in progress works
  too: the rest of that play is not recorded.

The schema version is in `PRAGMA user_version`. In demo mode, plays go to `demo.db`
instead, so invented tracks never mix with yours.

## Demo mode

To work on the interface without a Pi, Chromium or a Deezer account:

```sh
REMOTE_DEMO=1 python3 server.py
```

A simulated player replaces Chromium and MPRIS. It knows about twenty invented
tracks, with a few albums, artists and playlists; playback, queue, likes, search
and the album and artist pages all work from them, with no Internet access. The
interface shows a "Démo" bar at the top of every page.

Only Python's standard library is needed: none of the packages listed above.
There is no sound, so the *Son* page stays empty: the equalizer is reported as
stopped and the spectrum shows nothing, even on the Pi.

`REMOTE_DEMO_SPEED` (default `1`) speeds up the player's time: at `20`, a
3-minute track lasts 9 seconds.

## Tests

```sh
python3 -m unittest discover -s tests
```

They need neither Chromium, D-Bus nor a network.

## Security

The server has no password and no HTTPS: it is meant for your home network. Do
not expose it to the Internet (no port forwarding to 8090).
