"""GET /api/lyrics dans server.py, en démonstration et avec le vrai lecteur."""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import demo_lyrics
import demo_player
import demo_sound
import lyrics
from test_server_demo import load_server

KEYS = {"track_id", "kind", "lines", "source"}


def get(server, path):
    """Réponse de Handler à un GET, sans ouvrir de port."""
    handler = server.Handler.__new__(server.Handler)
    handler.path = path
    with mock.patch.object(handler, "_send") as send:
        handler.do_GET()
    status, body = send.call_args[0][:2]
    return int(status), json.loads(json.dumps(body, allow_nan=False))


class DemoLyricsTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        no_net = mock.patch("urllib.request.urlopen", side_effect=AssertionError("appel réseau"))
        no_net.start()
        self.addCleanup(no_net.stop)

    def load(self, **env):
        return load_server({"REMOTE_DEMO": "1", "REMOTE_DATA_DIR": self.folder.name, **env})

    def test_every_kind_is_in_the_first_playlist(self):
        server, kinds = self.load(), []
        queue = 1 + len(server.current_state()["upnext"])
        for index in range(queue):
            server.control("jump", index)
            status, body = get(server, "/api/lyrics")
            self.assertEqual((status, set(body)), (200, KEYS))
            self.assertEqual(body["track_id"], server.current_state()["track"]["id"])
            kinds.append(body["kind"])
        self.assertEqual(set(kinds), {"synced", "plain", "instrumental", "none"})
        self.assertGreater(kinds.count("synced"), 1)
        self.assertEqual(kinds[0], "synced")
        self.assertEqual(os.listdir(self.folder.name), [])

    def test_lyrics_belong_to_tracks_and_fit_in_them(self):
        tracks = {t["title"]: t for t in demo_player.DemoPlayer().search("")["tracks"]}
        for a in demo_player.DemoPlayer().call("library")["albums"]:
            tracks.update({t["title"]: t for t in demo_player.DemoPlayer().album(a["id"])["tracks"]})
        for title in demo_lyrics.TITLES:
            found = demo_lyrics.DemoLyrics().find(tracks[title])
            times = [line["at"] for line in found["lines"]]
            if found["kind"] == "synced":
                self.assertEqual(times, sorted(times))
                self.assertLess(times[-1], tracks[title]["duration"])
            else:
                self.assertEqual(set(times), {None} if found["kind"] == "plain" else set())

    def test_turned_off(self):
        status, body = get(self.load(REMOTE_LYRICS="0"), "/api/lyrics")
        self.assertEqual((status, body), (200, {"track_id": "7005", "kind": "none", "lines": [], "source": None}))


class RealLyricsTest(unittest.TestCase):
    TRACK = {"id": "42", "title": "Le Seau", "artist": "Les Brouettes", "album": "Jardin", "duration": 200}
    FOUND = {"kind": "plain", "lines": [{"at": None, "text": "Le seau fuit"}], "source": "lrclib"}

    def load(self, **env):
        stubs = {"dbus": types.ModuleType("dbus"), "websocket": types.ModuleType("websocket"), "sound": demo_sound}
        server = load_server(env, stubs)
        self.call = mock.patch.object(server.chromium, "call", return_value={
            "ready": True, "playing": True, "duration": 201.7, "track": self.TRACK}).start()
        self.mpris = mock.patch.object(server.mpris, "state", return_value={
            "title": "Le Seau", "artist": "Les Brouettes", "album": "Jardin", "duration": 200.4}).start()
        self.find = mock.patch.object(server.lyrics_finder, "find", return_value=self.FOUND).start()
        self.addCleanup(mock.patch.stopall)
        return server

    def test_lyrics_of_the_current_track(self):
        self.assertEqual(get(self.load(), "/api/lyrics"), (200, {"track_id": "42", **self.FOUND}))
        self.find.assert_called_once_with(self.TRACK)

    def test_cache_folder(self):
        server = self.load(REMOTE_DATA_DIR="/quelque/part")
        self.assertEqual(server.lyrics_finder.folder, "/quelque/part/lyrics")

    def test_with_mpris_alone(self):
        server = self.load()
        self.call.side_effect = server.Unavailable("pas de DevTools")
        with mock.patch.object(server, "hires_cover", side_effect=AssertionError("appel réseau")):
            self.assertEqual(get(server, "/api/lyrics"), (200, {"track_id": None, **self.FOUND}))
        self.assertEqual(self.find.call_args[0][0]["duration"], 200.4)

    def test_nothing_playing(self):
        server = self.load()
        self.call.return_value = {"ready": True, "playing": False, "track": None}
        self.assertEqual(get(server, "/api/lyrics"),
                         (200, {"track_id": None, "kind": "none", "lines": [], "source": None}))
        self.find.assert_not_called()

    def test_failures_are_explained(self):
        server = self.load()
        self.find.side_effect = lyrics.LyricsUnavailable("LRCLIB est injoignable")
        self.assertEqual(get(server, "/api/lyrics"), (503, {"error": "LRCLIB est injoignable"}))
        self.call.side_effect = self.mpris.side_effect = server.Unavailable("Chromium absent")
        self.assertEqual(get(server, "/api/lyrics"), (503, {"error": "Chromium absent"}))

    def test_turned_off_nothing_is_asked(self):
        body = get(self.load(REMOTE_LYRICS="0"), "/api/lyrics")[1]
        self.assertEqual((body["track_id"], body["kind"]), ("42", "none"))
        self.find.assert_not_called()


if __name__ == "__main__":
    unittest.main()
