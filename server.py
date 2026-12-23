#!/usr/bin/env python3
"""Télécommande web du lecteur Deezer (Chromium) du Raspberry.

Sert une page pour téléphone et pilote le lecteur qui tourne déjà sur le Pi :
- MPRIS (D-Bus) pour l'état de lecture et les commandes de base, toujours
  disponible tant que Chromium joue quelque chose ;
- le protocole DevTools de Chromium (port local 9222, si Chromium a été lancé
  avec --remote-debugging-port) pour le reste : lancer un album, une playlist,
  le Flow, lire la bibliothèque, les favoris, la file d'attente.

Le son ne passe jamais par ce programme : il reste Deezer -> Chromium ->
PipeWire (-> EasyEffects) -> DAC. Le module sound.py règle l'égaliseur
EasyEffects et calcule le spectre de ce qui part vers le DAC.

Avec REMOTE_DEMO=1, un lecteur simulé (demo_player.py) remplace Chromium et MPRIS.
"""
import hashlib
import json
import os
import re
import socket
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Demo mode must run on machines that have neither the Pi's packages nor its sound chain.
DEMO = os.environ.get("REMOTE_DEMO") == "1"
if DEMO:
    import demo_lyrics
    import demo_player
    import demo_sound as sound
else:
    import dbus
    import websocket

    import sound
import lyrics
import party
import party_invite
import play_stats
import player_watch
import plays
from sleep_timer import SleepTimer

HOST = os.environ.get("REMOTE_HOST", "0.0.0.0")
PORT = int(os.environ.get("REMOTE_PORT", "8090"))
CDP_PORT = int(os.environ.get("CDP_PORT", "9222"))
DATA_DIR = os.path.expanduser(os.environ.get("REMOTE_DATA_DIR") or "~/.local/share/deezer-remote")
LYRICS = os.environ.get("REMOTE_LYRICS") != "0"
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
DEEZER_API = "https://api.deezer.com"

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/manifest+json",
    ".png": "image/png",
}
# Addresses given to people; every other file is asked for by its name.
PAGES = {"": "index.html", "/": "index.html", party_invite.PAGE: "soiree.html"}

# Seconds between two signs of life on a quiet party stream: a page that hears nothing for
# longer knows that its Wi-Fi dropped, and reconnects.
PARTY_HEARTBEAT = 5


class Unavailable(Exception):
    """The player (or one of its control channels) cannot be reached."""


class NotFound(Exception):
    """What the request names does not exist (any more)."""


# --------------------------------------------------------------------------
# MPRIS: playback state and basic commands, through Chromium's media session.
# --------------------------------------------------------------------------
class Mpris:
    PLAYER = "org.mpris.MediaPlayer2.Player"
    PATH = "/org/mpris/MediaPlayer2"

    def __init__(self):
        self.lock = threading.Lock()
        self.bus = None

    def _proxy(self):
        if self.bus is None:
            self.bus = dbus.SessionBus()
        names = [str(n) for n in self.bus.list_names()
                 if str(n).startswith("org.mpris.MediaPlayer2.chromium")]
        if not names:
            raise Unavailable("Chromium ne joue rien (pas de lecteur MPRIS)")
        return self.bus.get_object(names[0], self.PATH)

    def _run(self, fn):
        with self.lock:
            try:
                return fn(self._proxy())
            except dbus.DBusException as exc:
                self.bus = None
                raise Unavailable(f"MPRIS : {exc.get_dbus_message()}") from exc

    def state(self):
        def read(obj):
            props = dbus.Interface(obj, "org.freedesktop.DBus.Properties").GetAll(self.PLAYER)
            md = props.get("Metadata", {})
            artists = md.get("xesam:artist", [])
            return {
                "status": str(props.get("PlaybackStatus", "Stopped")),
                "position": int(props.get("Position", 0)) / 1e6,
                "duration": int(md.get("mpris:length", 0)) / 1e6,
                "trackid": str(md.get("mpris:trackid", "")),
                "title": str(md.get("xesam:title", "")),
                "artist": ", ".join(str(a) for a in artists),
                "album": str(md.get("xesam:album", "")),
                "art_file": str(md.get("mpris:artUrl", "")),
            }
        return self._run(read)

    def command(self, action, value=None):
        def do(obj):
            player = dbus.Interface(obj, self.PLAYER)
            if action == "toggle":
                player.PlayPause()
            elif action == "play":
                player.Play()
            elif action == "pause":
                player.Pause()
            elif action == "next":
                player.Next()
            elif action == "prev":
                player.Previous()
            elif action == "seek":
                props = dbus.Interface(obj, "org.freedesktop.DBus.Properties")
                trackid = props.Get(self.PLAYER, "Metadata").get("mpris:trackid")
                player.SetPosition(trackid, dbus.Int64(int(float(value) * 1e6)))
            else:
                raise ValueError(f"commande inconnue : {action}")
        self._run(do)


# --------------------------------------------------------------------------
# Chromium DevTools: drives the Deezer web player from inside its page.
# --------------------------------------------------------------------------
PAGE_JS = r"""
window.__remote = (() => {
  const pic = (kind, md5, size) => md5
    ? `https://cdn-images.dzcdn.net/images/${kind}/${md5}/${size || 500}x${size || 500}-000000-80-0-0.jpg`
    : null;
  let token = null, user = null;

  async function ensureUser() {
    if (!user || !token) {
      const r = await fetch('/ajax/gw-light.php?method=deezer.getUserData&input=3&api_version=1.0&api_token=',
                            {credentials: 'include'});
      const j = await r.json();
      token = j.results.checkForm;
      user = j.results.USER;
    }
    return user;
  }

  async function gw(method, params, retried) {
    await ensureUser();
    const r = await fetch(`/ajax/gw-light.php?method=${method}&input=3&api_version=1.0&api_token=${token}`,
                          {method: 'POST', credentials: 'include', body: JSON.stringify(params || {})});
    const j = await r.json();
    if (j.error && Object.keys(j.error).length) {
      token = null;
      // The token expires after a while: a page left alone for hours needs a new one.
      if (!retried && /TOKEN/.test(JSON.stringify(j.error))) return gw(method, params, true);
      throw new Error(method + ' : ' + JSON.stringify(j.error));
    }
    return j.results;
  }

  const track = t => t && {
    id: String(t.SNG_ID),
    title: t.SNG_TITLE + (t.VERSION ? ' ' + t.VERSION : ''),
    artist: t.ART_NAME,
    album: t.ALB_TITLE,
    album_id: String(t.ALB_ID || ''),
    artist_id: String(t.ART_ID || ''),
    cover: pic('cover', t.ALB_PICTURE, 1000),
    duration: Number(t.DURATION) || 0,
    files: {flac: Number(t.FILESIZE_FLAC) > 0, mp3_320: Number(t.FILESIZE_MP3_320) > 0},
    year: ((d => /^[12]\d{3}/.test(d) ? d.slice(0, 4) : '')(t.PHYSICAL_RELEASE_DATE || t.DIGITAL_RELEASE_DATE || '')),
  };
  const byTestId = id => document.querySelector(`[data-testid="${id}"]`);

  // Track list of an album or a playlist, as Deezer's own pages load it.
  async function listOf(kind, id) {
    if (kind === 'album') {
      const r = await gw('song.getListByAlbum', {alb_id: String(id), nb: 500, start: 0});
      return {info: {}, songs: r.data || []};
    }
    const r = await gw('deezer.pagePlaylist', {playlist_id: String(id), lang: 'fr', nb: 2000, start: 0,
                                               tab: 0, tags: true, header: true});
    return {info: r.DATA || {}, songs: (r.SONGS && r.SONGS.data) || []};
  }
  // The tracks the player accepts (Deezer drops unavailable ones before playing).
  // Its filter returns each kept track wrapped as {data, context}: unwrap them.
  function playable(songs) {
    try {
      return window.dzPlayer._getFilteredTrackListData({data: songs}).filteredTrack
        .map(x => (x && x.data) || x).filter(x => x && x.SNG_ID);
    } catch (e) { return songs; }
  }
  // Per track: will the player accept it? Asked one track at a time, because Deezer
  // may swap an unavailable version for another one with a different id.
  function availability(songs) {
    return songs.map(s => {
      try { return window.dzPlayer._getFilteredTrackListData({data: [s]}).filteredTrack.length > 0; }
      catch (e) { return true; }
    });
  }

  return {
    state() {
      const p = window.dzPlayer;
      if (!p || !p.getTrackList) return {ready: false};
      const list = p.getTrackList() || [];
      const i = p.getIndexSong();
      return {
        ready: true,
        playing: typeof p.isPlaying === 'function' ? !!p.isPlaying() : !!p.playing,
        position: Number(p.position) || 0,
        duration: Number(p.duration) || 0,
        track: track(list[i]),
        liked: !!byTestId('add_to_favorite_button_on'),
        quality: p.control.getAudioQuality ? p.control.getAudioQuality() : null,
        flow: p.isRadio ? !!p.isRadio() : false,
        upnext: list.slice(i + 1, i + 16).map((t, k) => Object.assign(track(t), {index: i + 1 + k})),
      };
    },

    control(action) {
      const c = window.dzPlayer.control;
      const fn = {toggle: c.togglePause, play: c.play, pause: c.pause, next: c.nextSong, prev: c.prevSong}[action];
      if (!fn) throw new Error('commande inconnue : ' + action);
      fn.call(c);
      return true;
    },

    seek(seconds) {
      // dzPlayer.control.seek takes a fraction of the track (0..1), not seconds.
      const d = Number(window.dzPlayer.duration);
      if (!d) return false;
      window.dzPlayer.control.seek(Math.min(Math.max(Number(seconds) / d, 0), 0.999));
      return true;
    },

    jump(index) {
      window.dzPlayer.playTrackAtIndex(index);
      return true;
    },

    toggleLike() {
      const b = byTestId('add_to_favorite_button_off') || byTestId('add_to_favorite_button_on');
      if (!b) return false;
      b.click();
      return true;
    },

    // Plays an album or a playlist from a given track, found by its id: unavailable
    // tracks are left out first, so they cannot shift the starting point.
    async playIn(kind, id, sngId, shuffle) {
      if (kind === 'loved' || id === 'loved') { kind = 'playlist'; id = (await ensureUser()).LOVEDTRACKS_ID; }
      const {songs} = await listOf(kind, id);
      let list = playable(songs);
      if (!list.length) throw new Error('aucun titre jouable');
      // The filtered list keeps one entry per playable track, in order: the start
      // index is the number of playable tracks before the chosen one.
      let index = 0;
      if (sngId) {
        const pos = songs.findIndex(t => String(t.SNG_ID) === String(sngId));
        if (pos > 0) index = availability(songs.slice(0, pos)).filter(Boolean).length;
      }
      if (shuffle) {
        list = list.slice();
        for (let i = list.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [list[i], list[j]] = [list[j], list[i]]; }
        index = 0;
      }
      const started = await window.dzPlayer.play({type: kind, id: String(id), data: list, index, autoplay: true,
                                                  radio: false, context: {ID: String(id), TYPE: kind + '_page'}});
      if (started === false) throw new Error('le lecteur Deezer a refusé de lancer la lecture');
      return true;
    },

    // Plays one track (or none) followed by a whole playlist, taken up after one of its
    // tracks and looped: the music goes on even if this server stops. Returns the track
    // that plays and the playlist's ids, or null when Deezer does not play that track.
    async playParty(sngId, id, afterId) {
      if (id === 'loved') id = (await ensureUser()).LOVEDTRACKS_ID;
      let first = [];
      if (sngId) {
        let song;
        try { song = await gw('song.getData', {sng_id: String(sngId)}); }
        catch (e) { if (/DATA_ERROR/.test(e.message)) return null; throw e; }
        first = playable([song]);
        if (!first.length) return null;
      }
      let rest = [];
      try { rest = playable((await listOf('playlist', id)).songs); }
      catch (e) { if (!sngId) throw e; }
      const next = rest.findIndex(t => String(t.SNG_ID) === String(afterId)) + 1;
      const list = first.concat(rest.slice(next), rest.slice(0, next));
      if (!list.length) return null;
      const started = await window.dzPlayer.play({type: 'playlist', id: String(id), data: list, index: 0, autoplay: true,
                                                  radio: false, context: {ID: String(id), TYPE: 'playlist_page'}});
      if (started === false) return null;
      return {track: track(list[0]), background: rest.map(t => String(t.SNG_ID))};
    },

    async playlist(id) {
      if (id === 'loved') id = (await ensureUser()).LOVEDTRACKS_ID;
      const {info, songs} = await listOf('playlist', id);
      const ok = availability(songs);
      return {
        id: String(id), title: info.TITLE || '', owner: info.PARENT_USERNAME || '',
        count: Number(info.NB_SONG) || songs.length, duration: Number(info.DURATION) || 0,
        cover: pic(info.PICTURE_TYPE || 'playlist', info.PLAYLIST_PICTURE, 500),
        tracks: songs.map((t, i) => Object.assign(track(t), {available: ok[i]})),
      };
    },

    async play(type, id, index, radio) {
      if (type === 'user') id = (await ensureUser()).USER_ID;
      if (type === 'loved') { type = 'playlist'; id = (await ensureUser()).LOVEDTRACKS_ID; }
      const opts = {
        type, id: String(id), radio: !!radio, autoplay: true,
        context: {ID: String(id), TYPE: type + (radio ? '_radio' : '_page')},
      };
      if (index !== null && index !== undefined) opts.index = Number(index);
      await window.dzPlayer.play(opts);
      return true;
    },

    async library() {
      const u = await ensureUser();
      const tab = name => gw('deezer.pageProfile', {user_id: u.USER_ID, tab: name, nb: 2000})
        .then(r => (r.TAB[name] || {}).data || []);
      const [playlists, albums, artists] = await Promise.all([tab('playlists'), tab('albums'), tab('artists')]);
      return {
        loved_id: String(u.LOVEDTRACKS_ID || ''),
        playlists: playlists.map(p => ({
          id: String(p.PLAYLIST_ID), title: p.TITLE, count: Number(p.NB_SONG) || 0,
          cover: pic(p.PICTURE_TYPE || 'playlist', p.PLAYLIST_PICTURE, 250),
        })),
        albums: albums.map(a => ({
          id: String(a.ALB_ID), title: a.ALB_TITLE, artist: a.ART_NAME,
          cover: pic('cover', a.ALB_PICTURE, 250),
        })),
        artists: artists.map(a => ({
          id: String(a.ART_ID), name: a.ART_NAME, picture: pic('artist', a.ART_PICTURE, 250),
        })),
      };
    },
  };
})();
"""


PAGE_JS_VERSION = hashlib.sha1(PAGE_JS.encode()).hexdigest()[:12]


class Chromium:
    def __init__(self, port):
        self.port = port
        self.lock = threading.Lock()
        self.ws = None
        self.msg_id = 0
        self.down_until = 0.0

    def _connect(self):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=2) as r:
                targets = json.load(r)
        except OSError as exc:
            raise Unavailable("Chromium n'a pas son accès local (DevTools) ouvert") from exc
        pages = [t for t in targets if t.get("type") == "page" and "deezer.com" in t.get("url", "")]
        if not pages:
            raise Unavailable("aucun onglet Deezer dans Chromium")
        self.ws = websocket.create_connection(pages[0]["webSocketDebuggerUrl"], timeout=15,
                                              suppress_origin=True)

    def _close(self):
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass
        self.ws = None

    def call(self, name, *args, timeout=15):
        """Call `window.__remote.<name>(*args)` in the Deezer page and return its value."""
        js_call = f"{name}({', '.join(json.dumps(a) for a in args)})"
        # The page keeps what was injected until it reloads: re-inject when this
        # server's version of PAGE_JS differs from the one already there.
        expr = (f"(async () => {{ if (window.__remoteVersion !== '{PAGE_JS_VERSION}') {{ {PAGE_JS}; "
                f"window.__remoteVersion = '{PAGE_JS_VERSION}'; }} return await window.__remote.{js_call}; }})()")
        with self.lock:
            if time.monotonic() < self.down_until:
                raise Unavailable("Chromium n'a pas son accès local (DevTools) ouvert")
            for attempt in (1, 2):
                try:
                    if self.ws is None:
                        self._connect()
                    self.msg_id += 1
                    self.ws.settimeout(timeout)
                    self.ws.send(json.dumps({
                        "id": self.msg_id,
                        "method": "Runtime.evaluate",
                        "params": {"expression": expr, "awaitPromise": True,
                                   "returnByValue": True, "userGesture": True},
                    }))
                    while True:
                        msg = json.loads(self.ws.recv())
                        if msg.get("id") == self.msg_id:
                            break
                    break
                except Unavailable:
                    self._close()
                    self.down_until = time.monotonic() + 5
                    raise
                except (OSError, websocket.WebSocketException, ValueError) as exc:
                    self._close()
                    if attempt == 2:
                        self.down_until = time.monotonic() + 5
                        raise Unavailable(f"Chromium injoignable : {exc}") from exc
        if "error" in msg:
            raise RuntimeError(msg["error"].get("message", str(msg["error"])))
        result = msg.get("result", {})
        if "exceptionDetails" in result:
            details = result["exceptionDetails"]
            raise RuntimeError(details.get("exception", {}).get("description", details.get("text", "erreur JS")))
        return result.get("result", {}).get("value")


# --------------------------------------------------------------------------
# Deezer public API (search, album and artist pages): no login needed.
# --------------------------------------------------------------------------
_api_cache = {}
_api_lock = threading.Lock()


def deezer_api(path, ttl=600):
    now = time.monotonic()
    with _api_lock:
        hit = _api_cache.get(path)
        if hit and now - hit[0] < ttl:
            return hit[1]
    req = urllib.request.Request(DEEZER_API + path, headers={"User-Agent": "pi-remote/1.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.load(r)
    if isinstance(data, dict) and "error" in data:
        raise RuntimeError(f"API Deezer : {data['error'].get('message', data['error'])}")
    with _api_lock:
        _api_cache[path] = (now, data)
        if len(_api_cache) > 300:
            for key, _ in sorted(_api_cache.items(), key=lambda kv: kv[1][0])[:100]:
                del _api_cache[key]
    return data


def _album_item(a, artist=None):
    return {"id": str(a["id"]), "title": a.get("title", ""),
            "artist": (a.get("artist") or {}).get("name", artist or ""),
            "artist_id": str((a.get("artist") or {}).get("id", "")),
            "cover": a.get("cover_big") or a.get("cover_medium"),
            "year": (a.get("release_date") or "")[:4]}


def _track_item(t):
    return {"id": str(t["id"]), "title": t.get("title", ""),
            "artist": (t.get("artist") or {}).get("name", ""),
            "album": (t.get("album") or {}).get("title", ""),
            "album_id": str((t.get("album") or {}).get("id", "")),
            "cover": (t.get("album") or {}).get("cover_medium"),
            "duration": t.get("duration", 0)}


def search(q):
    enc = urllib.parse.quote(q)
    paths = {
        "tracks": f"/search/track?q={enc}&limit=15",
        "albums": f"/search/album?q={enc}&limit=12",
        "artists": f"/search/artist?q={enc}&limit=8",
        "playlists": f"/search/playlist?q={enc}&limit=8",
    }
    with ThreadPoolExecutor(4) as pool:
        raw = dict(zip(paths, pool.map(lambda p: deezer_api(p, ttl=120), paths.values())))
    return {
        "tracks": [_track_item(t) for t in raw["tracks"].get("data", [])],
        "albums": [_album_item(a) for a in raw["albums"].get("data", [])],
        "artists": [{"id": str(a["id"]), "name": a["name"], "picture": a.get("picture_medium"),
                     "fans": a.get("nb_fan", 0)} for a in raw["artists"].get("data", [])],
        "playlists": [{"id": str(p["id"]), "title": p["title"], "count": p.get("nb_tracks", 0),
                       "cover": p.get("picture_medium"), "owner": (p.get("user") or {}).get("name", "")}
                      for p in raw["playlists"].get("data", [])],
    }


def track_info(track_id):
    return _track_item(deezer_api(f"/track/{int(track_id)}"))


def album(album_id):
    a = deezer_api(f"/album/{int(album_id)}")
    item = _album_item(a)
    item["cover"] = a.get("cover_xl") or item["cover"]
    item["tracks"] = [{"id": str(t["id"]), "title": t["title"], "duration": t.get("duration", 0),
                       "artist": (t.get("artist") or {}).get("name", "")}
                      for t in (a.get("tracks") or {}).get("data", [])]
    item["duration"] = a.get("duration", 0)
    item["label"] = a.get("label", "")
    return item


def artist(artist_id):
    aid = int(artist_id)
    with ThreadPoolExecutor(3) as pool:
        info, top, albums = pool.map(deezer_api, [f"/artist/{aid}", f"/artist/{aid}/top?limit=10",
                                                  f"/artist/{aid}/albums?limit=100"])
    return {
        "id": str(aid), "name": info.get("name", ""), "picture": info.get("picture_xl"),
        "fans": info.get("nb_fan", 0),
        "top": [_track_item(t) for t in top.get("data", [])],
        "albums": [_album_item(a, info.get("name")) for a in albums.get("data", [])
                   if a.get("record_type") in (None, "album", "ep")],
    }


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
if DEMO:
    chromium = demo_player.DemoPlayer(demo_player.parse_speed(os.environ.get("REMOTE_DEMO_SPEED") or "1"))
    mpris = demo_player.DemoMpris(chromium)
    search, album, artist = chromium.search, chromium.album, chromium.artist
    track_info = chromium.track_info
else:
    mpris = Mpris()
    chromium = Chromium(CDP_PORT)
easyeffects = sound.EasyEffects()
spectrum = sound.Spectrum(sound.dac_sink)
sleep_timer = SleepTimer(lambda: control("pause"))
lyrics_finder = demo_lyrics.DemoLyrics() if DEMO else lyrics.LyricsFinder(os.path.join(DATA_DIR, "lyrics"))


def sound_command(body):
    action = body.get("action")
    if action == "enable":
        easyeffects.set_enabled(bool(body.get("value")))
    elif action == "preset":
        easyeffects.load_preset(str(body.get("name", "")))
    elif action == "band":
        easyeffects.set_band(int(body["index"]), float(body["gain"]))
    elif action == "preamp":
        easyeffects.set_preamp(float(body["value"]))
    elif action == "flat":
        easyeffects.flatten()
    elif action == "save":
        easyeffects.save_preset(str(body.get("name", "")))
    elif action == "start":
        easyeffects.start()
    else:
        raise ValueError(f"action inconnue : {action}")
    _sound_cache["at"] = 0.0
    return easyeffects.state()
_library = {"at": 0.0, "data": None}
_library_lock = threading.Lock()


_hires = {}
_hires_lock = threading.Lock()


def hires_cover(artists, album_title):
    """1000x1000 cover found on the Deezer API from the artist and album names.

    Chromium's MPRIS artwork is only 150x150; this looks the album up once and
    caches the answer, misses included. Returns None when nothing matches.
    """
    artist_name = artists.split(", ")[0].strip()
    key = (artist_name.lower(), album_title.lower())
    if not artist_name or not album_title:
        return None
    with _hires_lock:
        if key in _hires:
            return _hires[key]
    url = None
    try:
        q = urllib.parse.quote(f'artist:"{artist_name}" album:"{album_title}"')
        found = deezer_api(f"/search/album?q={q}&limit=5", ttl=86400).get("data", [])
        exact = [a for a in found if a.get("title", "").lower() == key[1]]
        pick = (exact or found or [None])[0]
        url = pick.get("cover_xl") if pick else None
    except Exception:
        return None  # API unreachable: retry on the next poll, keep the small cover meanwhile
    with _hires_lock:
        _hires[key] = url
    return url


def cover_url(m):
    """URL of the MPRIS album art, unique per image.

    Chromium keeps the same MPRIS track id for every song, so the URL is built
    from the song and the art file's modification time: it changes with the
    song, and again when Chromium rewrites the file with the new artwork.
    """
    path = urllib.parse.urlparse(m["art_file"]).path if m["art_file"].startswith("file://") else ""
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return None
    key = hashlib.sha1(f"{path}|{mtime}|{m['title']}|{m['album']}".encode()).hexdigest()[:16]
    return f"/api/cover?k={key}"


def source_format(track, quality):
    """What Deezer streams for this track, from the quality setting and the files it has.

    Deezer's lossless catalogue is CD quality: FLAC 16 bits / 44.1 kHz.
    """
    files = (track or {}).get("files") or {}
    if quality == "lossless" and files.get("flac"):
        return {"codec": "FLAC", "bits": 16, "rate": 44100}
    if quality in ("lossless", "high") and files.get("mp3_320", True):
        return {"codec": "MP3", "kbps": 320, "rate": 44100}
    if quality:
        return {"codec": "MP3", "kbps": 128, "rate": 44100}
    return None


_sound_cache = {"at": 0.0, "data": None}


def sound_summary():
    """EasyEffects on/off and preset, refreshed every 3 s at most (it forks pgrep)."""
    now = time.monotonic()
    if now - _sound_cache["at"] > 3:
        try:
            st = easyeffects.state()
            data = {"running": st["running"], "enabled": st["running"] and st["enabled"], "preset": st["preset"]}
        except Exception:
            data = None
        _sound_cache.update(at=now, data=data)
    return _sound_cache["data"]


def current_state():
    state = playback_state()
    read_at = state.pop("read_at", None)
    state["source"] = source_format(state["track"], state["quality"]) if state["mode"] == "full" else None
    state["dac"] = sound.dac_format()
    state["eq"] = sound_summary()
    state["sleep"] = sleep_timer.remaining()
    state["party"] = soiree.active
    state["ui"] = ui_version()
    if DEMO:
        state["demo"] = {"speed": chromium.speed}
    # The rest can take a while to read: the page needs it to know where playback is now.
    state["age"] = round(time.monotonic() - read_at, 3) if read_at is not None else 0
    return state


def ui_version():
    """Date de la dernière modification de l'interface : la page se recharge quand elle change."""
    return str(max((e.stat().st_mtime_ns for e in os.scandir(STATIC_DIR) if e.is_file()), default=0))


def deezer_state():
    """Playback state from the Deezer player alone, or None while its page is not ready."""
    c = chromium.call("state")
    if not c or not c.get("ready"):
        return None
    track = c.get("track")
    return {
        "mode": "full",
        "status": "Playing" if c.get("playing") else ("Paused" if track else "Stopped"),
        "position": c.get("position") or 0,
        "duration": c.get("duration") or (track or {}).get("duration", 0),
        "track": track, "liked": c.get("liked"), "quality": c.get("quality"),
        "upnext": c.get("upnext") or [], "flow": c.get("flow", False),
    }


def playback_state():
    """Playback state: from the Deezer player when DevTools is open, else from MPRIS."""
    state = {"mode": "off", "status": "Stopped", "position": 0, "duration": 0, "track": None,
             "liked": None, "quality": None, "upnext": [], "flow": False, "message": None}
    try:
        full = deezer_state()
        if full:
            state.update(full, read_at=time.monotonic())
            return state
    except Unavailable as exc:
        state["message"] = str(exc)
    except RuntimeError as exc:
        state["message"] = f"Lecteur Deezer : {exc}"
    try:
        m = mpris.state()
        state.update(mode="basic", status=m["status"], position=m["position"], duration=m["duration"],
                     read_at=time.monotonic())
        if m["title"]:
            state["track"] = {"title": m["title"], "artist": m["artist"], "album": m["album"],
                              "cover": hires_cover(m["artist"], m["album"]) or cover_url(m)}
    except Unavailable as exc:
        state["message"] = state["message"] or str(exc)
    return state


def current_track():
    """The current track alone, or None: unlike playback_state, never looks a cover up online."""
    try:
        state = deezer_state()
        if state:
            track = state["track"]
            return track and {**track, "duration": track.get("duration") or state["duration"]}
    except (Unavailable, RuntimeError):
        pass
    m = mpris.state()
    if not m["title"]:
        return None
    return {"id": None, **{k: m[k] for k in ("title", "artist", "album", "duration")}}


def current_lyrics():
    track = current_track()
    found = lyrics_finder.find(track) if track and LYRICS else lyrics.NOTHING
    return {"track_id": track and track["id"], **found}


def make_watcher():
    """Background watcher of the Deezer player.

    It does not fall back to MPRIS, which gives neither Deezer's ids nor the same
    titles: one track would look like two whenever DevTools drops out.
    """
    if DEMO:  # observe in the simulated player's time, as often as in its real one
        interval = min(max(player_watch.INTERVAL / chromium.speed, 0.1), player_watch.INTERVAL)
        return player_watch.PlayerWatcher(deezer_state, lambda: time.monotonic() * chromium.speed,
                                          interval, chromium.speed)
    return player_watch.PlayerWatcher(deezer_state)


watcher = make_watcher()


# The demo's invented tracks get their own file.
play_store = plays.PlayStore(os.path.join(DATA_DIR, "demo.db" if DEMO else "plays.db"))
stats = play_stats.PlayStats(play_store)


soiree = party.Party(
    launch=lambda track_id, playlist_id, after: chromium.call("playParty", track_id, playlist_id, after, timeout=30),
    lookup=lambda track_id: track_info(track_id),
    playlist=lambda playlist_id: chromium.call("playlist", playlist_id, timeout=30),
    store=party.PartyStore(os.path.join(DATA_DIR, "party-demo.json" if DEMO else "party.json")),
    clock=watcher.clock)


def start_party():
    """Take up the party of the previous process, and chain tracks from now on."""
    soiree.restore()
    watcher.follow(soiree.observe)


def party_command(action, body):
    if not isinstance(body, dict):
        raise ValueError("requête invalide")
    if action == "join":
        return soiree.join(body.get("code"), body.get("name"))
    if action == "propose":
        return soiree.propose(body.get("token"), body.get("track_id"))
    if action == "vote":
        return soiree.vote(body.get("token"), body.get("id"), body.get("value"))
    # The host's commands: like the rest of the remote, open to whoever knows the address.
    if action == "start":
        soiree.start(body.get("playlist_id"))
    elif action == "stop":
        soiree.stop()
    elif action == "remove":
        soiree.remove(body.get("id"))
    elif action == "next":
        soiree.skip()
    else:
        raise ValueError("action inconnue")
    return soiree.host_view()


def party_invitation(host):
    """What the host shows to the guests; `host` is the address the host's own page was opened with."""
    view = soiree.host_view()
    if not view["active"]:
        raise party.PartyError("Aucune soirée en cours")
    return party_invite.invite(host, PORT, view["code"], socket.gethostname())


def start_recording():
    """Record plays in the background."""
    watcher.follow(plays.PlayRecorder(play_store).observe)
    watcher.start()


def whole_number(text):
    if not re.fullmatch(r"[0-9]{1,18}", text):  # 18 digits always fit an SQLite integer
        raise ValueError(f"nombre entier attendu : {text or 'rien'}")
    return int(text)


def plays_page(before=None, limit="50"):
    before, limit = before and whole_number(before), whole_number(limit)
    try:
        return play_store.page(before, limit)
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        raise RuntimeError(f"Historique illisible : {exc}") from exc


def plays_stats(period="week"):
    try:
        return stats.read(period)
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        raise RuntimeError(f"Historique illisible : {exc}") from exc


def remove_play(play_id, started_at=None):
    play_id = whole_number(play_id)
    try:
        removed = play_store.remove(play_id, started_at)
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        raise RuntimeError(f"Historique inutilisable : {exc}") from exc
    if not removed:
        raise NotFound("Cette écoute n'est plus dans l'historique")
    return True


def control(action, value=None):
    """Basic commands: through the Deezer player when possible, else MPRIS.

    Chromium accepts MPRIS SetPosition but Deezer ignores it, so seeking only
    works through the Deezer player; MPRIS remains a fallback for the rest.
    """
    if action == "sleep":
        sleep_timer.set(value)
        return True
    if action == "jump":
        return chromium.call("jump", int(value))
    try:
        if action == "seek":
            return chromium.call("seek", float(value))
        if action == "next" and soiree.active:
            soiree.skip()  # the guests' choice, not whatever follows in the player's queue
            return True
        return chromium.call("control", action)
    except Unavailable:
        pass
    mpris.command(action, value)
    return True


def play(body):
    kind = body.get("type")
    item_id = body.get("id")
    index = body.get("index")
    if kind == "track":
        # A track is played inside its album, from that track on, like a record.
        album_id = body.get("album_id")
        if album_id:
            return chromium.call("playIn", "album", str(album_id), str(item_id), False, timeout=30)
        return chromium.call("play", "track", str(item_id), None, False)
    if kind in ("album", "playlist", "loved"):
        track_id = body.get("track_id")
        return chromium.call("playIn", kind, str(item_id or ""), str(track_id) if track_id else None,
                             bool(body.get("shuffle")), timeout=30)
    mapping = {
        "artist_top": ("artist", False),
        "artist_mix": ("artist", True),
        "flow": ("user", True),
        "flow_mood": ("multi_flow", True),
    }
    if kind not in mapping:
        raise ValueError(f"type inconnu : {kind}")
    dz_type, radio = mapping[kind]
    return chromium.call("play", dz_type, str(item_id or ""), index, radio)


def library(refresh=False):
    with _library_lock:
        if not refresh and _library["data"] and time.monotonic() - _library["at"] < 300:
            return _library["data"]
    data = chromium.call("library", timeout=30)
    with _library_lock:
        _library.update(at=time.monotonic(), data=data)
    return data


class Handler(BaseHTTPRequestHandler):
    server_version = "pi-remote/1.0"
    # Spectrum frames are small writes: send each at once instead of letting
    # TCP hold it back until the previous one is acknowledged (Nagle).
    disable_nagle_algorithm = True

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body, ctype="application/json; charset=utf-8", cache="no-store"):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _guard(self, fn):
        try:
            self._send(HTTPStatus.OK, fn())
        except (Unavailable, lyrics.LyricsUnavailable) as exc:
            self._send(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
        except NotFound as exc:
            self._send(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except party.PartyError as exc:
            self._send(exc.status, {"error": str(exc)})
        except (ValueError, KeyError, sound.SoundError) as exc:
            self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:  # report, never crash the server
            self._send(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        path = url.path
        if path == "/api/state":
            return self._guard(current_state)
        if path == "/api/lyrics":
            return self._guard(current_lyrics)
        if path == "/api/search":
            term = (q.get("q") or [""])[0].strip()
            return self._guard(lambda: search(term) if term else {"tracks": [], "albums": [], "artists": [], "playlists": []})
        if path.startswith("/api/album/"):
            return self._guard(lambda: album(path.rsplit("/", 1)[1]))
        if path.startswith("/api/artist/"):
            return self._guard(lambda: artist(path.rsplit("/", 1)[1]))
        if path.startswith("/api/playlist/"):
            pid = path.rsplit("/", 1)[1]
            if not (pid.isdigit() or pid == "loved"):
                return self._send(HTTPStatus.BAD_REQUEST, {"error": "playlist inconnue"})
            return self._guard(lambda: chromium.call("playlist", pid, timeout=30))
        if path == "/api/library":
            return self._guard(lambda: library(refresh="refresh" in q))
        if path == "/api/plays":
            return self._guard(lambda: plays_page(**{k: q[k][0] for k in ("before", "limit") if k in q}))
        if path == "/api/plays/stats":
            return self._guard(lambda: plays_stats(**{k: q[k][0] for k in ("period",) if k in q}))
        if path == "/api/cover":
            return self._cover()
        if path == "/api/sound":
            return self._guard(easyeffects.state)
        if path == "/api/spectrum":
            return self._spectrum()
        if path == "/api/party":
            return self._guard(soiree.host_view)
        if path == "/api/party/invite":
            return self._guard(lambda: party_invitation(self.headers.get("Host")))
        if path == "/api/party/events":
            return self._party_events((q.get("token") or [None])[0])
        return self._static(path)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(HTTPStatus.BAD_REQUEST, {"error": "JSON invalide"})
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/control":
            action = body.get("action")
            value = body.get("index") if action == "jump" else body.get("value")
            return self._guard(lambda: control(action, value))
        if path == "/api/like":
            return self._guard(lambda: chromium.call("toggleLike"))
        if path == "/api/play":
            return self._guard(lambda: play(body))
        if path == "/api/sound":
            return self._guard(lambda: sound_command(body))
        if path.startswith("/api/party/"):
            return self._guard(lambda: party_command(path.rsplit("/", 1)[1], body))
        return self._send(HTTPStatus.NOT_FOUND, {"error": "introuvable"})

    def do_DELETE(self):
        url = urllib.parse.urlparse(self.path)
        path, q = url.path, urllib.parse.parse_qs(url.query)
        if path.startswith("/api/plays/"):
            return self._guard(lambda: remove_play(path.rsplit("/", 1)[1], (q.get("started_at") or [None])[0]))
        return self._send(HTTPStatus.NOT_FOUND, {"error": "introuvable"})

    def _party_events(self, token):
        """Server-sent events: the party's queue, now and at every change.

        With a guest's token the stream ends with the party; without one it goes on.
        """
        if token is not None:
            try:
                soiree.check(token)
            except party.PartyError as exc:
                return self._send(exc.status, {"error": str(exc)})
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.close_connection = True
        version = None
        try:
            while True:
                view, version = soiree.next_view(token, version, PARTY_HEARTBEAT)
                if view is None:
                    self.wfile.write(b": en attente\n\n")
                else:
                    self.wfile.write(("data: " + json.dumps(view, ensure_ascii=False) + "\n\n").encode())
                self.wfile.flush()
                if token is not None and view is not None and not view["active"]:
                    return
        except OSError:
            pass

    def _spectrum(self):
        """Server-sent events: one spectrum frame every 50 ms while the page listens."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        spectrum.watch()
        try:
            self.wfile.write(("event: meta\ndata: " + json.dumps({"centers": spectrum.centers}) + "\n\n").encode())
            seq = -1
            while True:
                frame, seq = spectrum.next_frame(seq)
                if frame is None:
                    self.wfile.write(b": en attente\n\n")
                else:
                    self.wfile.write(("data: " + json.dumps(frame, separators=(",", ":")) + "\n\n").encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            spectrum.unwatch()

    def _cover(self):
        """Album art of the MPRIS metadata (a file Chromium writes under /tmp)."""
        try:
            art = mpris.state()["art_file"]
        except Unavailable:
            art = ""
        path = urllib.parse.urlparse(art).path if art.startswith("file://") else ""
        if not path.startswith("/tmp/.org.chromium.") or not os.path.isfile(path):
            return self._send(HTTPStatus.NOT_FOUND, {"error": "pas de pochette"})
        with open(path, "rb") as f:
            data = f.read()
        ctype = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
        self._send(HTTPStatus.OK, data, ctype)

    def _static(self, path):
        name = PAGES.get(path) or path.lstrip("/")
        full = os.path.realpath(os.path.join(STATIC_DIR, name))
        if not full.startswith(os.path.realpath(STATIC_DIR) + os.sep) or not os.path.isfile(full):
            return self._send(HTTPStatus.NOT_FOUND, {"error": "introuvable"})
        ext = os.path.splitext(full)[1]
        with open(full, "rb") as f:
            data = f.read()
        self._send(HTTPStatus.OK, data, STATIC_TYPES.get(ext, "application/octet-stream"),
                   cache="no-cache")


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    start_party()
    start_recording()
    print(f"Télécommande Deezer sur http://{HOST}:{PORT}{' (démonstration)' if DEMO else ''}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
