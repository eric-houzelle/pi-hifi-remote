"""Calcul de la ligne en cours (static/karaoke.js), exécuté par Node ; sans navigateur."""
import json
import os
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import demo_lyrics

NODE = shutil.which("node")
LINES = [{"at": 6, "text": "un"}, {"at": 12.5, "text": "deux"}, {"at": 19, "text": ""}, {"at": 24, "text": "trois"}]


@unittest.skipUnless(NODE, "Node est absent : le calcul des paroles n'est pas vérifié")
class KaraokeTest(unittest.TestCase):
    def js(self, body, **values):
        """Valeur rendue par ce corps de fonction, où `K` est le module et `v` les valeurs."""
        code = (f"const K = require({json.dumps(os.path.join(ROOT, 'static', 'karaoke.js'))});"
                f"const v = {json.dumps(values)};"
                f"process.stdout.write(JSON.stringify((() => {{ {body} }})()));")
        done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def line_at(self, *positions, lines=LINES):
        return self.js("return v.at.map(p => K.lineAt(v.lines, p));", at=positions, lines=lines)

    def test_current_line(self):
        self.assertEqual(self.line_at(0, 5.9, 6, 12.4, 12.5, 20, 24, 500), [-1, -1, 0, 0, 1, 2, 3, 3])
        self.assertEqual(self.line_at(3, lines=[]), [-1])

    def test_rounding_does_not_miss_the_line_just_reached(self):
        self.assertEqual(self.line_at(12.4999999), [1])

    def test_lines_sung_together_are_all_current(self):
        lines = [{"at": 1, "text": "a"}, {"at": 5, "text": "b"}, {"at": 5, "text": "c"}, {"at": 9, "text": "d"}]
        self.assertEqual(self.line_at(5, lines=lines), [2])
        self.assertEqual(self.js("return v.lines.map((_, i) => K.isCurrent(v.lines, i, 2));", lines=lines),
                         [False, True, True, False])
        self.assertEqual(self.js("return v.lines.map((_, i) => K.isCurrent(v.lines, i, -1));", lines=lines),
                         [False] * 4)

    def test_a_slightly_earlier_reading_keeps_the_line(self):
        follow = "return v.at.map(p => K.followLine(v.lines, p, v.shown));"
        self.assertEqual(self.js(follow, lines=LINES, at=[12.3, 12.2, 7, 19, 2], shown=1), [1, 0, 0, 2, -1])
        self.assertEqual(self.js(follow, lines=LINES, at=[12.3, 6], shown=None), [0, 0])
        self.assertEqual(self.js(follow, lines=LINES, at=[23.9], shown=-1), [2])

    def test_position_between_two_readings(self):
        where = "return v.now.map(n => K.positionAt(v.state, 1000, n));"
        state = {"position": 40, "duration": 60, "status": "Playing"}
        self.assertEqual(self.js(where, state=state, now=[1000, 2500, 99000]), [40, 41.5, 60])
        self.assertEqual(self.js(where, state={**state, "demo": {"speed": 4}}, now=[2500]), [46])
        self.assertEqual(self.js(where, state={**state, "duration": 0}, now=[99000]), [138])
        self.assertEqual(self.js(where, state={**state, "status": "Paused"}, now=[9000]), [40])
        self.assertEqual(self.js(where, state=None, now=[9000]), [0])

    def test_when_the_position_was_read(self):
        """Lue `age` secondes avant l'envoi de la réponse ; le reste est du trajet, compté pour moitié."""
        self.assertEqual(self.js("return K.readAt(1000, 1500, 0.4);"), 1050)
        self.assertEqual(self.js("return K.readAt(1000, 1200, undefined);"), 1100)
        self.assertEqual(self.js("return K.readAt(1000, 1200, 9);"), 1000)

    def test_the_line_changes_within_300_ms(self):
        """Tout un morceau, avec un réseau irrégulier : lecture toutes les 1,5 s, vue mise à jour toutes les 0,1 s."""
        lines = demo_lyrics.DemoLyrics().find({"title": "Encre bleue"})["lines"]
        worst = self.js("""
            let shown = null, state = null, at = 0, worst = 0, started = 0;
            const reads = [];
            for (let i = 0, sent = 0; sent < 170000; i++, sent += 1500) {
              const up = 20 + i * 37 % 180, age = i * 53 % 400, down = 20 + i * 71 % 180;
              const real = (sent + up) / 1000;
              reads.push({sent, got: sent + up + age + down, age: age / 1000,
                          state: {position: real, duration: 176, status: 'Playing'}});
            }
            for (let now = 0; now < 170000; now += 10) {
              while (reads.length && reads[0].got <= now) {
                const r = reads.shift(); state = r.state; at = K.readAt(r.sent, r.got, r.age);
              }
              if (!state || now % 100) continue;
              const next = K.followLine(v.lines, K.positionAt(state, at, now), shown);
              if (shown !== null && next !== shown) {
                if (next !== shown + 1) return 'saut';
                worst = Math.max(worst, Math.abs(now / 1000 - v.lines[next].at));
              }
              shown = next;
            }
            return shown === v.lines.length - 1 ? worst : 'incomplet';""", lines=lines)
        self.assertIsInstance(worst, (int, float))
        self.assertLess(worst, 0.3)

    def test_touching_a_line_makes_it_current_whatever_the_offset(self):
        self.assertEqual(self.js("""return [-1.5, 0, 0.5].map(o => {
            const target = K.seekTarget(v.lines[1], o); return [target, K.lineAt(v.lines, target + o)]; });""",
                                 lines=LINES), [[14, 1], [12.5, 1], [12, 1]])
        self.assertEqual(self.js("return K.seekTarget({at: 0.2}, 1);"), 0)

    def test_track_key(self):
        key = "return K.trackKey(v.track);"
        self.assertEqual(self.js(key, track={"id": "42", "title": "A", "artist": "B"}), "42")
        self.assertEqual(self.js(key, track={"title": "A", "artist": "B"}), "A|B")
        self.assertEqual(self.js(key, track=None), "")

    def test_offset_is_kept_per_track(self):
        self.assertEqual(self.js("""
            const kept = {}, storage = {getItem: k => k in kept ? kept[k] : null,
              setItem: (k, x) => { kept[k] = String(x); }, removeItem: k => { delete kept[k]; }};
            K.saveOffset(storage, '1', -1.5); K.saveOffset(storage, '2', 0.5); K.saveOffset(storage, '2', 0);
            const read = ['1', '2', '3'].map(k => K.loadOffset(storage, k));
            kept[Object.keys(kept)[0]] = 'abc';
            return [read, Object.keys(kept).length, K.loadOffset(storage, '1')];"""), [[-1.5, 0, 0], 1, 0])

    def test_storage_may_be_refused(self):
        self.assertEqual(self.js("""
            const no = () => { throw new Error('refusé'); }, storage = {getItem: no, setItem: no, removeItem: no};
            K.saveOffset(storage, '1', 1); K.saveOffset(null, '1', 1);
            return [K.loadOffset(storage, '1'), K.loadOffset(null, '1')];"""), [0, 0])

    def test_offset_label(self):
        self.assertEqual(self.js("return [0, 0.5, -1, 12.5].map(K.offsetLabel);"),
                         ["0 s", "+0,5 s", "−1 s", "+12,5 s"])


if __name__ == "__main__":
    unittest.main()
