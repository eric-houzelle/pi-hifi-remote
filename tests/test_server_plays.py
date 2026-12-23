"""L'historique des écoutes par l'API : requêtes données au Handler, sans port ouvert."""
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import plays
from test_server_demo import load_server


class FakeSocket:
    """Juste ce que BaseHTTPRequestHandler attend d'une connexion."""

    def __init__(self, request):
        self.request, self.sent = request, b""

    def makefile(self, *_args):
        return io.BytesIO(self.request)

    def sendall(self, data):
        self.sent += bytes(data)

    def setsockopt(self, *_args):
        pass


class PlaysApiTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = load_server({"REMOTE_DEMO": "1", "REMOTE_DATA_DIR": folder.name})
        self.path = os.path.join(folder.name, "demo.db")

    def request(self, method, path):
        sock = FakeSocket(f"{method} {path} HTTP/1.0\r\n\r\n".encode())
        self.server.Handler(sock, ("téléphone", 0), None)
        head, _, body = sock.sent.partition(b"\r\n\r\n")
        return int(head.split()[1]), json.loads(body)

    def record(self, count):
        store = plays.PlayStore(self.path)
        for i in range(count):
            track = {"id": str(100 + i), "title": f"Titre {i}", "duration": 200}
            store.save(plays.Play(track, 40, True, 0, started_at=1_700_000_000 + 200 * i, listened=40), 0)

    def ids(self, path):
        status, body = self.request("GET", path)
        self.assertEqual(status, 200, body)
        return [p["id"] for p in body["plays"]], body["more"]

    def test_no_play_yet(self):
        self.assertEqual(self.request("GET", "/api/plays"), (200, {"plays": [], "more": False}))

    def test_page_by_page(self):
        self.record(60)
        self.assertEqual(self.ids("/api/plays"), (list(range(60, 10, -1)), True))
        self.assertEqual(self.ids("/api/plays?before=11&limit=50"), (list(range(10, 0, -1)), False))
        self.assertEqual(self.ids("/api/plays?before=11&limit=3"), ([10, 9, 8], True))

    def test_the_size_of_a_page_is_bounded(self):
        self.record(plays.MAX_PAGE + 1)
        for limit, expected in (("0", 1), ("999999", plays.MAX_PAGE)):
            ids, more = self.ids(f"/api/plays?limit={limit}")
            self.assertEqual((len(ids), more), (expected, True))

    def test_remove(self):
        self.record(3)
        self.assertEqual(self.request("DELETE", "/api/plays/2"), (200, True))
        self.assertEqual(self.ids("/api/plays"), ([3, 1], False))
        self.assertEqual(self.request("DELETE", "/api/plays/2")[0], 404)

    def test_an_outdated_list_does_not_remove_the_play_that_took_the_id(self):
        self.record(1)
        old = self.request("GET", "/api/plays")[1]["plays"][0]
        self.assertEqual(self.request("DELETE", "/api/plays/1")[0], 200)
        track = {"id": "200", "title": "Suivant", "duration": 200}
        plays.PlayStore(self.path).save(plays.Play(track, 40, True, 0, started_at=1_700_009_000, listened=40), 0)
        new = self.request("GET", "/api/plays")[1]["plays"][0]
        self.assertEqual(new["id"], old["id"])
        self.assertEqual(self.request("DELETE", f"/api/plays/1?started_at={old['started_at']}")[0], 404)
        self.assertEqual(self.ids("/api/plays"), ([1], False))
        self.assertEqual(self.request("DELETE", f"/api/plays/1?started_at={new['started_at']}")[0], 200)

    def test_wrong_requests(self):
        self.record(1)
        for path in ("?before=hier", "?before=-1", "?limit=1.5", "?before=" + "9" * 30):
            self.assertEqual(self.request("GET", "/api/plays" + path)[0], 400, path)
        self.assertEqual(self.request("DELETE", "/api/plays/tout")[0], 400)
        self.assertEqual(self.request("DELETE", "/api/plays/")[0], 400)
        self.assertEqual(self.request("DELETE", "/api/library")[0], 404)
        self.assertEqual(self.ids("/api/plays"), ([1], False))

    def test_unreadable_database(self):
        with open(self.path, "wb") as f:
            f.write(b"pas une base" * 100)
        status, body = self.request("GET", "/api/plays")
        self.assertEqual(status, 502)
        self.assertIn("istorique", body["error"])


if __name__ == "__main__":
    unittest.main()
