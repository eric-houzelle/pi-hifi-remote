"""Branchement du lecteur de démonstration dans server.py, et le vrai lecteur sans la variable."""
import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import threading
import types
import unittest
from http.client import HTTPConnection
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import demo_player
import demo_sound


def load_server(env, modules=None):
    """Une copie neuve de server.py, chargée avec ces variables REMOTE_DEMO*."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("REMOTE_DEMO")}
    spec = importlib.util.spec_from_file_location("server_under_test", os.path.join(ROOT, "server.py"))
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(os.environ, {**clean, **env}, clear=True), mock.patch.dict(sys.modules, modules or {}):
        spec.loader.exec_module(module)
    return module


class DemoServerTest(unittest.TestCase):
    def setUp(self):
        # None dans sys.modules : l'import échoue, comme sur une machine sans ces paquets.
        self.server = load_server({"REMOTE_DEMO": "1", "REMOTE_DEMO_SPEED": "20"},
                                  dict.fromkeys(("dbus", "websocket", "gi", "numpy", "sound")))
        no_net = mock.patch("urllib.request.urlopen", side_effect=AssertionError("appel réseau"))
        no_net.start()
        self.addCleanup(no_net.stop)

    def test_state(self):
        s = self.server.current_state()
        self.assertEqual((s["mode"], s["status"], s["message"]), ("full", "Playing", None))
        self.assertEqual(s["demo"], {"speed": 20})
        self.assertEqual(s["source"]["codec"], "FLAC")
        self.assertFalse(s["eq"]["running"])
        json.dumps(s, allow_nan=False)

    def test_age_of_the_position(self):
        """Ce que le serveur lit après la position prend du temps : la page doit pouvoir en tenir compte."""
        clock = mock.Mock(**{"monotonic.return_value": 100.0})

        def slow_dac():
            clock.monotonic.return_value += 0.7

        with mock.patch.object(self.server, "time", clock), \
                mock.patch.object(self.server.sound, "dac_format", side_effect=slow_dac):
            s = self.server.current_state()
        self.assertEqual(s["age"], 0.7)
        self.assertNotIn("read_at", s)

    def test_the_page_finds_its_files(self):
        with open(os.path.join(ROOT, "static", "index.html"), encoding="utf-8") as f:
            names = re.findall(r'(?:src|href)="([\w-]+\.(?:js|css))"', f.read())
        self.assertIn("karaoke.js", names)
        for name in names:
            handler = self.server.Handler.__new__(self.server.Handler)
            handler.path = "/" + name
            with mock.patch.object(handler, "_send") as send:
                handler.do_GET()
            self.assertEqual(send.call_args[0][0], 200, name)
            self.assertRegex(send.call_args[0][2], "^text/(javascript|css)")

    def test_commands_go_through_the_usual_functions(self):
        srv = self.server
        srv.control("pause")
        self.assertEqual(srv.current_state()["status"], "Paused")
        srv.control("seek", 30)
        self.assertAlmostEqual(srv.current_state()["position"], 30)
        srv.control("jump", 1)
        track = srv.search("écluse")["tracks"][0]
        srv.play({"type": "track", "id": track["id"], "album_id": track["album_id"]})
        self.assertEqual(srv.current_state()["track"]["id"], track["id"])
        for body in ({"type": "track", "id": track["id"]}, {"type": "album", "id": track["album_id"]},
                     {"type": "loved", "shuffle": True}, {"type": "flow"}, {"type": "flow_mood", "id": "chill"},
                     {"type": "artist_top", "id": srv.album(track["album_id"])["artist_id"]}):
            self.assertTrue(srv.play(body), body)
        self.assertTrue(srv.library()["albums"])
        self.assertTrue(srv.artist(srv.album(track["album_id"])["artist_id"])["top"])

    def test_mpris_shape(self):
        m = self.server.mpris.state()
        self.assertEqual(set(m), {"status", "position", "duration", "trackid", "title", "artist", "album", "art_file"})
        self.server.mpris.command("pause")
        self.assertEqual(self.server.mpris.state()["status"], "Paused")

    def test_plays_go_to_a_database_of_the_demo(self):
        with tempfile.TemporaryDirectory() as folder:
            srv = load_server({"REMOTE_DEMO": "1", "REMOTE_DATA_DIR": folder})
            self.assertEqual(os.listdir(folder), [])  # charger le module n'écrit rien
            with mock.patch.object(srv.watcher, "start") as start:
                srv.start_recording()
            start.assert_called_once_with()
            self.assertEqual(os.listdir(folder), ["demo.db"])
            srv.watcher.poll()
            self.assertEqual(srv.watcher.last.track["id"], srv.current_state()["track"]["id"])


class PartyOverHttpTest(unittest.TestCase):
    """Les routes de la soirée, sur un vrai serveur local ; rien d'autre ne tourne."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.srv = load_server({"REMOTE_DEMO": "1", "REMOTE_DATA_DIR": folder.name})
        self.srv.start_party()
        self.http = self.srv.ThreadingHTTPServer(("127.0.0.1", 0), self.srv.Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.journal = io.StringIO()
        redirect = contextlib.redirect_stderr(self.journal)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def open(self, method, path, body=None):
        connection = HTTPConnection(*self.http.server_address, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, None if body is None else json.dumps(body))
        return connection.getresponse()

    def post(self, action, body=None, status=200):
        answer = self.open("POST", f"/api/party/{action}", body or {})
        content = json.loads(answer.read())
        self.assertEqual(answer.status, status, content)
        return content

    def test_a_whole_party(self):
        code = self.post("start", {"playlist_id": "6001"})["code"]
        self.post("start", {"playlist_id": "6001"}, status=409)
        self.assertEqual(json.loads(self.open("GET", "/api/party").read())["code"], code)
        self.assertEqual(self.post("join", {"code": "non", "name": "Léa"}, status=403)["error"],
                         "Ce code n'est pas le bon")
        self.post("join", {"code": code, "name": "x" * 21}, status=400)
        token = self.post("join", {"code": code, "name": "Léa"})["token"]

        events = self.open("GET", f"/api/party/events?token={token}")
        self.assertEqual(events.getheader("Content-Type"), "text/event-stream")

        def event():
            data = events.readline().decode()
            self.assertEqual(events.readline(), b"\n")
            return json.loads(data.removeprefix("data: "))
        self.assertEqual(event()["queue"], [])
        entry = self.post("propose", {"token": token, "track_id": "7001"})["queue"][0]
        self.assertEqual((entry["track"]["title"], entry["by"], entry["voted"]), ("La Digue", "Léa", True))
        self.assertEqual(event()["queue"], [entry])
        self.post("vote", {"token": token, "id": entry["id"], "value": False})
        self.assertEqual(event()["queue"][0]["votes"], 0)

        self.srv.control("next")  # le bouton de la télécommande suit aussi la file commune
        self.assertEqual(self.srv.current_state()["track"]["id"], "7001")
        self.assertEqual(event()["current"]["by"], "Léa")
        self.post("propose", {"token": token, "track_id": "7001"}, status=409)
        self.post("propose", {"token": token, "track_id": "7003"})
        event()
        self.assertEqual(self.post("remove", {"id": event_id(self.srv)})["queue"], [])
        event()
        self.post("next")
        event()
        self.assertEqual(self.post("stop"), {"active": False})
        self.assertEqual(event(), {"active": False})
        self.assertEqual(events.read(), b"")  # le flux d'un invité finit avec la soirée

        self.post("propose", {"token": token, "track_id": "7003"}, status=403)
        self.assertEqual(self.open("GET", f"/api/party/events?token={token}").status, 403)
        self.assertEqual(self.journal.getvalue(), "")

    def test_the_invitation(self):
        self.assertFalse(self.srv.current_state()["party"])
        self.assertEqual(self.open("GET", "/api/party/invite").status, 409)
        code = self.post("start", {"playlist_id": "6001"})["code"]
        self.assertTrue(self.srv.current_state()["party"])
        with mock.patch.object(self.srv.socket, "gethostname", return_value="pi"):
            invite = json.loads(self.open("GET", "/api/party/invite").read())
        # Ouverte ici par 127.0.0.1, qui ne mènerait les invités nulle part.
        self.assertEqual((invite["code"], invite["url"]),
                         (code, f"http://pi.local:{self.http.server_port}/soiree"))
        self.assertTrue(invite["qr"].startswith("<svg "))

    def test_the_guests_page(self):
        page = self.open("GET", "/soiree?code=ABCDE")
        self.assertEqual((page.status, page.getheader("Content-Type")), (200, "text/html; charset=utf-8"))
        self.assertIn('id="join"', page.read().decode())

    def test_a_quiet_stream_gives_signs_of_life(self):
        """Sans eux, une page ne verrait pas que son Wi-Fi est coupé."""
        self.srv.PARTY_HEARTBEAT = 0.01
        events = self.open("GET", "/api/party/events")
        self.assertEqual(events.readline(), b'data: {"active": false}\n')
        events.readline()
        self.assertEqual(events.readline(), b": en attente\n")

    def test_wrong_requests(self):
        self.post("danse", status=400)
        self.assertEqual(self.open("POST", "/api/party/join", ["x"]).status, 400)
        self.post("start", {"playlist_id": 3.5}, status=400)
        self.post("next", status=409)


def event_id(server):
    return server.soiree.view()["queue"][0]["id"]


class RealServerTest(unittest.TestCase):
    def setUp(self):
        stubs = {"dbus": types.ModuleType("dbus"), "websocket": types.ModuleType("websocket"), "sound": demo_sound}
        self.server = load_server({}, stubs)

    def test_without_the_variable_the_real_player_is_used(self):
        self.assertIsInstance(self.server.chromium, self.server.Chromium)
        self.assertIsInstance(self.server.mpris, self.server.Mpris)
        self.assertEqual(self.server.search.__module__, "server_under_test")
        with mock.patch.object(self.server, "playback_state", return_value={"mode": "off"}):
            self.assertNotIn("demo", self.server.current_state())

    def test_without_chromium_the_watcher_only_logs(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("refusé")), \
                contextlib.redirect_stderr(io.StringIO()) as journal:
            self.server.watcher.poll()
        self.assertIsNone(self.server.watcher.last)
        self.assertIn("DevTools", journal.getvalue())

    def test_only_1_turns_the_demo_on(self):
        stubs = {"dbus": types.ModuleType("dbus"), "websocket": types.ModuleType("websocket"), "sound": demo_sound}
        self.assertFalse(load_server({"REMOTE_DEMO": "0"}, stubs).DEMO)

    def test_calls_are_written_as_javascript(self):
        ws = mock.Mock()
        ws.recv.return_value = json.dumps({"id": 1, "result": {"result": {"value": True}}})
        self.server.chromium.ws = ws
        self.assertIs(self.server.chromium.call("playIn", "album", 'a"b', None, False), True)
        sent = json.loads(ws.send.call_args[0][0])["params"]["expression"]
        self.assertIn('await window.__remote.playIn("album", "a\\"b", null, false); })()', sent)

    def test_the_demo_answers_every_call_of_the_page_script(self):
        methods = self.server.PAGE_JS.partition("\n  return {\n")[2]
        names = re.findall(r"(?m)^    (?:async )?(\w+)\(.*\) \{$", methods)
        self.assertCountEqual(names, demo_player.DemoPlayer.CALLS)


if __name__ == "__main__":
    unittest.main()
