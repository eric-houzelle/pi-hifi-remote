"""Lecteur de démonstration seul, avec une horloge que le test fait avancer."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import demo_player

# Formes renvoyées par PAGE_JS (server.py) : l'interface compte sur ces clés.
STATE_KEYS = {"ready", "playing", "position", "duration", "track", "liked", "quality", "flow", "upnext"}
TRACK_KEYS = {"id", "title", "artist", "album", "album_id", "artist_id", "cover", "duration", "files", "year"}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class DemoPlayerTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.player = self.make()

    def make(self, speed=1.0):
        return demo_player.DemoPlayer(speed=speed, clock=self.clock, rng=random.Random(1))

    def state(self):
        return self.player.call("state")

    def album_tracks(self, album_id):
        return [t["id"] for t in self.player.album(album_id)["tracks"]]

    def first_album(self):
        return self.player.call("library")["albums"][0]["id"]

    def test_state_has_the_shape_of_the_real_player(self):
        s = self.state()
        self.assertEqual(set(s), STATE_KEYS)
        self.assertEqual(set(s["track"]), TRACK_KEYS)
        self.assertTrue(s["ready"] and s["playing"])
        self.assertEqual(set(s["upnext"][0]), TRACK_KEYS | {"index"})
        self.assertEqual(s["upnext"][0]["index"], 1)
        self.assertLessEqual(len(s["upnext"]), 15)

    def test_position_follows_the_clock_and_pause_stops_it(self):
        self.clock.now += 10
        self.assertAlmostEqual(self.state()["position"], 10)
        self.player.call("control", "pause")
        self.clock.now += 50
        s = self.state()
        self.assertFalse(s["playing"])
        self.assertAlmostEqual(s["position"], 10)
        self.player.call("control", "toggle")
        self.clock.now += 5
        self.assertAlmostEqual(self.state()["position"], 15)

    def test_speed(self):
        self.player = self.make(speed=20)
        self.player.call("control", "pause")
        s = self.state()
        self.player.call("control", "play")
        self.clock.now += 5
        self.assertAlmostEqual(self.state()["position"], 100)
        self.clock.now += s["duration"] / 20 - 5 + 0.1
        after = self.state()
        self.assertEqual(after["track"]["id"], s["upnext"][0]["id"])
        self.assertAlmostEqual(after["position"], 2)

    def test_several_tracks_can_end_between_two_calls(self):
        s = self.state()
        self.clock.now += s["duration"] + s["upnext"][0]["duration"] + 3
        after = self.state()
        self.assertEqual(after["track"]["id"], s["upnext"][1]["id"])
        self.assertAlmostEqual(after["position"], 3)

    def test_playback_stops_after_the_last_track(self):
        album = self.first_album()
        last = self.album_tracks(album)[-1]
        self.player.call("playIn", "album", album, last, False)
        self.clock.now += 100000
        s = self.state()
        self.assertEqual((s["track"]["id"], s["playing"], s["position"], s["upnext"]), (last, False, 0, []))
        self.player.call("control", "next")
        self.assertFalse(self.state()["playing"])

    def test_next_prev_and_jump(self):
        s = self.state()
        self.clock.now += 4
        self.player.call("control", "next")
        self.assertEqual(self.state()["track"]["id"], s["upnext"][0]["id"])
        self.assertEqual(self.state()["position"], 0)
        self.player.call("control", "prev")
        self.assertEqual(self.state()["track"]["id"], s["track"]["id"])
        self.player.call("jump", s["upnext"][2]["index"])
        self.assertEqual(self.state()["track"]["id"], s["upnext"][2]["id"])
        with self.assertRaises(RuntimeError):
            self.player.call("jump", 999)

    def test_seek_stays_inside_the_track(self):
        s = self.state()
        self.player.call("seek", 42)
        self.assertAlmostEqual(self.state()["position"], 42)
        self.player.call("seek", -5)
        self.assertEqual(self.state()["position"], 0)
        self.player.call("seek", 99999)
        after = self.state()
        self.assertEqual(after["track"]["id"], s["track"]["id"])
        self.assertLess(after["position"], s["duration"])
        with self.assertRaises(ValueError):
            self.player.call("seek", float("nan"))

    def test_play_in_an_album_from_a_track(self):
        album = self.first_album()
        ids = self.album_tracks(album)
        self.player.call("playIn", "album", album, ids[1], False)
        s = self.state()
        self.assertEqual([s["track"]["id"]] + [t["id"] for t in s["upnext"]], ids[1:])
        self.assertTrue(s["playing"])

    def test_unavailable_tracks_are_listed_but_never_played(self):
        found = False
        for p in self.player.call("library")["playlists"]:
            tracks = self.player.call("playlist", p["id"])["tracks"]
            ok = [t["id"] for t in tracks if t["available"]]
            found = found or len(ok) < len(tracks)
            for start in tracks:
                self.player.call("playIn", "playlist", p["id"], start["id"], False)
                s = self.state()
                self.assertIn(s["track"]["id"], ok)
                if start["available"]:
                    self.assertEqual(s["track"]["id"], start["id"])
        self.assertTrue(found)

    def test_shuffle_keeps_the_same_tracks(self):
        pid = self.player.call("library")["playlists"][1]["id"]
        ids = [t["id"] for t in self.player.call("playlist", pid)["tracks"] if t["available"]]
        self.player.call("playIn", "playlist", pid, None, True)
        s = self.state()
        played = [s["track"]["id"]] + [t["id"] for t in s["upnext"]]
        self.assertCountEqual(played, ids)
        self.assertNotEqual(played, ids)

    def test_play_types(self):
        artist = self.player.call("library")["artists"][0]
        self.player.call("play", "artist", artist["id"], None, False)
        s = self.state()
        self.assertEqual({t["artist"] for t in [s["track"]] + s["upnext"]}, {artist["name"]})
        self.assertFalse(s["flow"])
        for args in (("artist", artist["id"], None, True), ("user", "", None, True), ("multi_flow", "chill", None, True)):
            self.player.call("play", *args)
            self.assertTrue(self.state()["flow"])
            self.clock.now += 1e6  # une radio ne s'arrête jamais
            s = self.state()
            self.assertTrue(s["playing"] and s["upnext"])
        self.player.call("play", "track", self.album_tracks(self.first_album())[0], None, False)
        self.assertEqual(self.state()["upnext"], [])

    def test_unknown_things_are_refused_and_change_nothing(self):
        before = self.state()
        for call in (("play", "podcast", "1", None, False), ("play", "track", "1", None, False),
                     ("playIn", "album", "1", None, False), ("playlist", "1"), ("control", "dance"), ("_sync",)):
            with self.assertRaises(RuntimeError, msg=call):
                self.player.call(*call)
        self.assertEqual(self.state(), before)

    def test_like_goes_to_the_loved_playlist(self):
        def loved():
            return [t["id"] for t in self.player.call("playlist", "loved")["tracks"]]
        s = self.state()
        self.assertEqual(s["liked"], s["track"]["id"] in loved())
        self.player.call("toggleLike")
        self.assertEqual(self.state()["liked"], not s["liked"])
        self.assertEqual(s["track"]["id"] in loved(), not s["liked"])

    def test_library_and_playlist_shapes(self):
        lib = self.player.call("library")
        self.assertEqual(set(lib), {"loved_id", "playlists", "albums", "artists"})
        self.assertEqual(set(lib["playlists"][0]), {"id", "title", "count", "cover"})
        self.assertEqual(set(lib["albums"][0]), {"id", "title", "artist", "cover"})
        self.assertEqual(set(lib["artists"][0]), {"id", "name", "picture"})
        self.assertIn(lib["loved_id"], [p["id"] for p in lib["playlists"]])
        p = self.player.call("playlist", lib["playlists"][1]["id"])
        self.assertEqual(set(p), {"id", "title", "owner", "count", "duration", "cover", "tracks"})
        self.assertEqual(set(p["tracks"][0]), TRACK_KEYS | {"available"})
        self.assertEqual(p["count"], len(p["tracks"]))
        self.assertGreaterEqual(sum(len(self.album_tracks(a["id"])) for a in lib["albums"]), 18)

    def test_search(self):
        r = self.player.search("ÉCLUSE")
        self.assertEqual(set(r), {"tracks", "albums", "artists", "playlists"})
        self.assertEqual(r, self.player.search("ecluse"))
        self.assertTrue(r["tracks"])
        self.assertTrue(self.player.search("l'écluse")["tracks"])
        self.assertEqual(self.player.search("l’écluse"), self.player.search("l'écluse"))
        self.assertEqual(set(r["tracks"][0]), {"id", "title", "artist", "album", "album_id", "cover", "duration"})
        artist = self.player.call("library")["artists"][0]
        r = self.player.search(artist["name"])
        self.assertEqual(set(r["artists"][0]), {"id", "name", "picture", "fans"})
        self.assertEqual(r["artists"][0]["id"], artist["id"])
        self.assertEqual(set(r["albums"][0]), {"id", "title", "artist", "artist_id", "cover", "year"})
        self.assertEqual(self.player.search("zzz"), {"tracks": [], "albums": [], "artists": [], "playlists": []})

    def test_album_and_artist_pages(self):
        a = self.player.album(self.first_album())
        self.assertEqual(set(a), {"id", "title", "artist", "artist_id", "cover", "year", "tracks", "duration", "label"})
        self.assertEqual(set(a["tracks"][0]), {"id", "title", "duration", "artist"})
        self.assertEqual(a["duration"], sum(t["duration"] for t in a["tracks"]))
        p = self.player.artist(a["artist_id"])
        self.assertEqual(set(p), {"id", "name", "picture", "fans", "top", "albums"})
        self.assertIn(a["id"], [x["id"] for x in p["albums"]])
        for page in (self.player.album, self.player.artist):
            with self.assertRaises(RuntimeError):
                page("1")

    def test_covers_need_no_internet(self):
        self.assertTrue(self.state()["track"]["cover"].startswith("data:image/svg+xml,"))

    def test_parse_speed(self):
        self.assertEqual(demo_player.parse_speed("20"), 20)
        self.assertEqual(demo_player.parse_speed("0.5"), 0.5)
        for bad in ("0", "-1", "nan", "inf", "vite"):
            with self.assertRaisesRegex(ValueError, "REMOTE_DEMO_SPEED"):
                demo_player.parse_speed(bad)


if __name__ == "__main__":
    unittest.main()
