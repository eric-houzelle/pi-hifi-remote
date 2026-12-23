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
- **Listening statistics** (*Écoutes*, then *Statistiques*): for this week, month, year or
  everything, the total time listened, a bar chart by day or month, and the ten most
  heard tracks, artists and albums. Tap a bar to read it, a track to play it, an artist or
  an album to open its page.
- **Lyrics** (*Paroles*, in *En cours*): a full-screen karaoke view, where the current line
  stands out and the text scrolls with the music (see [Karaoke view](#karaoke-view)).
- **Party mode**: guests propose tracks and vote, the best ranked one plays next (see
  [Party mode](#party-mode)). The host runs it from *En cours* (*Soirée*); guests get their
  own page, `/soiree`, by scanning a QR code.
- Installable as an app on the home screen (PWA).

The interface is in French.

## How it works

```
phone ──HTTP :8090──▶ server.py ──DevTools :9222──▶ Chromium (deezer.com)
                          │
                          ├── D-Bus MPRIS (fallback when DevTools is unavailable)
                          ├── HTTPS ──▶ LRCLIB (lyrics, kept on disk)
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
  tells its subscribers when the track or the playback status changes. It reads once more
  right after the expected end of a track.
- `plays.py`: works out from those readings what was really listened to, records it in
  SQLite and reads the history back page by page.
- `play_stats.py`: adds those plays up by period, and ranks tracks, artists and albums.
- `party.py`: the party: guests, common queue, votes, and which track plays next.
- `party_invite.py`: the address and the QR code given to guests; `qr.py` draws the QR code,
  without any dependency or outside service.
- `lyrics.py`: finds the current track's lyrics on LRCLIB and keeps them on disk;
  `lrc.py` reads the LRC format (lines with their times).
- `demo_player.py`, `demo_sound.py`, `demo_lyrics.py`: the simulated player of the
  demo mode (below).
- `static/`: the interface, plain HTML/JS with no dependencies: `index.html` is the remote,
  `soiree.html` the guests' page, `party-host.js` the host's party screen and `party.js` what
  both share. `karaoke.js` works out the current line of the lyrics, `karaoke-view.js` and
  `karaoke.css` show it.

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
(default `~/.local/share/deezer-remote`, where plays, lyrics and the party are kept),
`REMOTE_LYRICS` (`0` turns lyrics off, see [Lyrics](#lyrics)).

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

The *Écoutes* tab reads and edits this history through these requests:

- `GET /api/plays?before=<id>&limit=50` returns `{"plays": [...], "more": true}`, latest
  first. `before` is the id of the last play already received, left out for the first
  page; `limit` is 50 by default, 200 at most; `more` tells whether older plays remain.
- `DELETE /api/plays/<id>` removes one play for good. Removing the play in progress works
  too: the rest of that play is not recorded. The id of the latest play can be given again
  once it is removed: add `?started_at=<its started_at>` to remove that very play or
  nothing (404).
- `GET /api/plays/stats?period=week|month|year|all` (`week` by default) returns the
  statistics of the current week (from Monday), month or year, or of every play:
  - `listened` (seconds) and `count` (plays) for the whole period;
  - `buckets`, `[{"date": "2026-12-21", "listened": 5400}, ...]`: the time per day, or per
    month (`"2026-12"`) for `year` and `all`, as told by `unit` (`day` or `month`). Days
    without plays, and those still to come, are there at zero; `current` is today's
    `date`. `all` starts with the month of the first play;
  - `tracks`, `artists`, `albums`: ten at most, by time listened, then by number of plays,
    then the latest heard. Each has its `id`, `cover`, `listened` and `count`.

  Days and months follow the Pi's time zone, unlike the history list, which uses the
  phone's. A play across midnight counts entirely on the day it starts.

The schema version is in `PRAGMA user_version`. In demo mode, plays go to `demo.db`
instead, so invented tracks never mix with yours.

## Party mode

The host starts a party with a background playlist and gives its 5-character code to the
guests. There is one party at a time.

**Host.** In *En cours*, *Soirée* opens the party screen: choose the background playlist and
start. It then shows the guests' address, the code and a QR code that opens their page with the
code filled in, the current track, and the queue with its votes. From there the host removes a
track, skips to the next one, or ends the party (after a confirmation).

The address is the one the host's own page was opened with. Opened on the Pi itself
(`localhost` or `0.0.0.0`), it is replaced by the Pi's name on the local network, such as
`raspberrypi.local`, which some Android phones do not understand: open the remote by its IP
address when in doubt.

**Guests.** `/soiree` asks for a first name and the code, then shows the current track, the
ranked queue and a search to propose tracks. A tap votes, another one withdraws the vote. The
page has no playback, volume or equalizer control, and no link to the remote. It follows the
queue live, reconnects by itself when the Wi-Fi comes back, and the phone remembers the guest
across reloads until the party ends.

The rules:

- A guest joins with the code and a first name (20 characters at most) and gets a secret
  token. Two guests may have the same name.
- A guest can have 3 proposals waiting. Proposing counts as a vote; proposing a track that
  is already waiting votes for it. A track played less than an hour ago is refused (one
  interrupted before 30 seconds does not count as played).
- One vote per guest and per track, which can be withdrawn. Most votes first, then the
  oldest proposal. A track left with no vote stays in the queue, last.
- When a track ends, the best ranked one plays; without proposals the background playlist
  goes on where it was, in a loop. A track in progress is never cut, including the one
  playing when the party starts or one chosen by hand: the queue takes over at its end.
  Only the "next" button skips it, and it then follows the common queue.
- A track Deezer refuses is removed and the next one is tried. If the failure may come from
  elsewhere (network, Chromium), the track stays in the queue for another time.
- Stopping the party leaves the music playing, and the tokens stop working.

Deezer's player starts the next background track by itself: it may be heard for an instant
before the guests' choice replaces it. As with recorded plays, chaining needs the DevTools
port.

The party is saved at every change in `REMOTE_DATA_DIR/party.json` (`party-demo.json` in demo
mode), readable by its owner only since it holds the code and the tokens, and goes on after a
restart. An unreadable file is renamed `party.json.illisible`. The code and the tokens are
never written to a log.

| Request | Body | Who |
|---|---|---|
| `GET /api/party` | | host: queue and code |
| `GET /api/party/invite` | | host: `code`, `url` of the guests' page and `qr` (SVG) |
| `POST /api/party/start` | `playlist_id` (or `"loved"`) | host |
| `POST /api/party/stop`, `POST /api/party/next` | | host |
| `POST /api/party/remove` | `id` (of the proposal) | host |
| `POST /api/party/join` | `code`, `name` → `token` | guest |
| `POST /api/party/propose` | `token`, `track_id` | guest |
| `POST /api/party/vote` | `token`, `id`, `value` (`true` or `false`) | guest |
| `GET /api/party/events?token=…` | | live queue (SSE) |

`events` sends the queue on connection and at every change. With a token it also tells what
that guest proposed (`mine`) and voted for (`voted`), and ends with the party; the token is
optional, for the host. A quiet stream sends a comment every 5 seconds, so that a page can tell
a dropped connection from a calm evening. Refusals come as `{"error": "…"}`, in French: 403 for a wrong code or
token, 409 when the party's rules say no, 400 for an invalid request.

## Lyrics

`GET /api/lyrics` returns the lyrics of the current track:

```json
{"track_id": "123", "kind": "synced", "lines": [{"at": 12.3, "text": "…"}], "source": "lrclib"}
```

- `kind` is `synced`, `plain`, `instrumental` or `none` (no lyrics found). `at` is in
  seconds, `null` for plain lyrics; a synced line with an empty text is a silence.
- `track_id` is `null` when only MPRIS is available, as it does not give Deezer's ids.
- Lyrics come from [LRCLIB](https://lrclib.net), a free public database. **The title,
  artist, album and duration of the track are sent to it**, only when lyrics are asked for
  and not already on disk. `REMOTE_LYRICS=0` turns lyrics off: nothing is sent, and `kind`
  is always `none`.
- Only the same artist, an equivalent title and a duration within 3 seconds are accepted:
  no lyrics rather than those of another version. "(Remastered 2011)" or "feat." do not
  matter; "(Live)" or "(Remix)" do.
- Answers are kept in the `lyrics` folder of `REMOTE_DATA_DIR`, for good when lyrics were
  found and for a week when there are none. Delete the folder to ask again.
- When LRCLIB is down or takes more than 4 seconds, the answer is an error 503 with a
  message in `error`. It is not kept, playback is not affected, and a slow search goes on
  in the background for the next request.

### Karaoke view

The *Paroles* button of *En cours* opens the lyrics in full screen; they are only asked for
while this view is open, and follow the track by themselves.

- The page reads the player's position every 1.5 seconds and estimates it in between.
  `age`, in `GET /api/state`, is the number of seconds between the reading of the position
  and the answer, so that a slow answer does not delay the lyrics.
- *Retarder* and *Avancer* show the lyrics half a second later or earlier. The setting is
  kept for that track, in that phone's browser.
- Touching a line plays from there. Scrolling by hand stops following the music;
  *Reprendre* starts again. In limited mode (MPRIS alone), Deezer ignores jumps.
- Lyrics without times are shown whole, to scroll by hand.
- The text gets bigger on a large screen or in landscape, to be read from a distance.
- The screen stays on if the browser allows it. Most only do over HTTPS, which this server
  does not provide: the screen then turns off as usual.
- With the system's "reduce motion" setting, lines change without animation.

## Demo mode

To work on the interface without a Pi, Chromium or a Deezer account:

```sh
REMOTE_DEMO=1 python3 server.py
```

A simulated player replaces Chromium and MPRIS. It knows about twenty invented
tracks, with a few albums, artists and playlists; playback, queue, likes, search
and the album and artist pages all work from them, with no Internet access. Several
tracks have invented lyrics, with every kind in the first playlist. The
remote shows a "Démo" bar at the top of every page.

Only Python's standard library is needed: none of the packages listed above.
There is no sound, so the *Son* page stays empty: the equalizer is reported as
stopped and the spectrum shows nothing, even on the Pi.

`REMOTE_DEMO_SPEED` (default `1`) speeds up the player's time: at `20`, a
3-minute track lasts 9 seconds.

## Tests

```sh
python3 -m unittest discover -s tests
```

They need neither Chromium, D-Bus nor a network. Those of `static/karaoke.js`, and those that
check how the party pages reconnect and remember the guest, run the JavaScript with Node.js, and
are skipped where it is not installed.

## Security

The server has no password and no HTTPS: it is meant for your home network. Do
not expose it to the Internet (no port forwarding to 8090).

Party mode does not change that: its code and tokens tell guests apart, they do not protect
the rest of the remote. Anyone on the local network who knows the main address can control
everything, the party included.
