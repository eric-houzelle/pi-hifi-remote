"""Mode soirée : lecteur de démonstration, horloges avancées à la main, fichier dans un dossier temporaire."""
import contextlib
import io
import json
import os
import random
import stat
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import demo_player
import party
from player_watch import Observation, PlayerWatcher

EPOCH = 1_700_000_000
BACKGROUND = "6001"  # 7005 (176 s), 7016 (334 s), 7002, 7019...
UNPLAYABLE = "7011"
A, B, C, D, E = "7001", "7003", "7006", "7009", "7010"


class PartyTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "sous", "party.json")
        self.now = 0.0
        self.player = demo_player.DemoPlayer(clock=lambda: self.now, rng=random.Random(1))
        self.failure = None      # erreur du lecteur, pour tous les morceaux ou ceux de `failing`
        self.failing = None
        self.launched = []
        self.journal = io.StringIO()
        redirect = contextlib.redirect_stderr(self.journal)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.start_server()

    def start_server(self):
        """Nouveau processus : rien n'est gardé de l'ancien, sauf le fichier."""
        self.party = party.Party(self.launch, self.player.track_info,
                                 lambda i: self.player.call("playlist", i),
                                 party.PartyStore(self.path), clock=lambda: self.now,
                                 wall=lambda: EPOCH + self.now)
        self.party.restore()
        self.watcher = PlayerWatcher(self.read, clock=lambda: self.now)
        self.watcher.follow(self.party.observe)

    def launch(self, track_id, playlist_id, after):
        if self.failure and (self.failing is None or track_id in self.failing):
            raise self.failure
        started = self.player.call("playParty", track_id, playlist_id, after)
        if started:
            self.launched.append(started["track"]["id"])
        return started

    def read(self):
        s = self.player.call("state")
        return dict(s, status="Playing" if s["playing"] else "Paused")

    def listen(self, seconds):
        """Observe pendant ce temps, au rythme que choisit l'observateur."""
        end = self.now + seconds
        self.watcher.poll()
        while self.now < end:
            self.now = min(self.now + self.watcher.delay(), end)
            self.watcher.poll()

    def finish(self):
        """Écoute la fin du morceau en cours, et les premiers instants du suivant."""
        s = self.player.call("state")
        self.listen(s["duration"] - s["position"] + 1)

    def begin(self, *names):
        """Démarre une soirée, la playlist de fond étant lancée, avec ces invités."""
        self.player.call("control", "pause")
        self.code = self.party.start(BACKGROUND)["code"]
        self.listen(4)
        return [self.party.join(self.code, name)["token"] for name in names]

    def playing(self):
        return self.player.call("state")["track"]["id"]

    def queue(self, token=None):
        return [e["track"]["id"] for e in self.party.view(token)["queue"]]

    def entry(self, track_id, token=None):
        return next(e for e in self.party.view(token)["queue"] if e["track"]["id"] == track_id)

    def vote(self, token, track_id, value=True):
        self.party.vote(token, self.entry(track_id)["id"], value)

    def refused(self, text, call, *args, error=party.PartyError):
        with self.assertRaisesRegex(error, text):
            call(*args)

    # -- Soirée et invités ----------------------------------------------------
    def test_one_party_at_a_time(self):
        self.refused("Aucune soirée", self.party.stop)
        self.begin()
        self.refused("déjà en cours", self.party.start, BACKGROUND)
        self.party.stop()
        self.assertEqual(self.party.host_view(), {"active": False})
        self.party.start("loved")

    def test_the_background_playlist_must_exist(self):
        for wrong in (None, "", "../x", "²"):
            self.refused("playlist", self.party.start, wrong, error=ValueError)
        self.assertFalse(self.party.active)

    def test_wrong_code(self):
        self.refused("Aucune soirée", self.party.join, "ABCDE", "Léa", error=party.AccessError)
        self.begin()
        for wrong in ("", "ABC", "É" * 5, "\ud800"):
            self.refused("Ce code", self.party.join, wrong, "Léa", error=party.AccessError)
        self.refused("il faut", self.party.join, None, "Léa", error=ValueError)
        self.assertEqual(self.party.view()["guests"], 0)

    def test_the_code_is_typed_on_a_phone(self):
        self.begin()
        self.assertTrue(self.party.join(f" {self.code.lower()} ", "Léa")["token"])

    def test_names(self):
        first, second = self.begin("Léa", "Léa")
        self.assertNotEqual(first, second)
        self.party.propose(first, A)
        self.assertTrue(self.entry(A, first)["mine"])
        self.assertFalse(self.entry(A, second)["mine"])
        self.assertEqual(self.party.join(self.code, "  Jean \n Paul\x00\ud83d ")["name"], "Jean Paul")
        self.assertEqual(self.party.join(self.code, "x" * 20)["name"], "x" * 20)
        self.refused("20 caractères", self.party.join, self.code, "x" * 21, error=ValueError)
        self.refused("prénom", self.party.join, self.code, " \x00", error=ValueError)

    def test_token_of_a_finished_party(self):
        lea, = self.begin("Léa")
        self.party.propose(lea, A)
        self.party.stop()
        self.refused("Aucune soirée", self.party.propose, lea, B, error=party.AccessError)
        self.begin()
        for call, *args in ((self.party.propose, lea, B), (self.party.vote, lea, 1, True),
                            (self.party.view, lea), (self.party.propose, None, B), (self.party.propose, [], B)):
            self.refused("pas dans cette soirée", call, *args, error=party.AccessError)
        self.assertEqual(self.queue(), [])

    # -- Propositions et votes --------------------------------------------------
    def test_three_pending_proposals_at_most(self):
        lea, tom = self.begin("Léa", "Tom")
        for track in (A, B, C):
            self.party.propose(lea, track)
        self.refused("3 propositions", self.party.propose, lea, D)
        self.party.propose(tom, D)
        self.party.propose(lea, D)  # un vote, pas une proposition de plus
        self.assertEqual(self.entry(D)["votes"], 2)
        self.finish()  # D passe
        self.refused("3 propositions", self.party.propose, lea, E)
        self.finish()  # A passe
        self.party.propose(lea, E)

    def test_proposing_a_pending_track_votes_for_it(self):
        lea, tom = self.begin("Léa", "Tom")
        self.party.propose(lea, A)
        self.party.propose(lea, A)
        self.assertEqual(self.entry(A)["votes"], 1)
        self.party.propose(tom, A)
        self.assertEqual(self.queue(), [A])
        self.assertEqual((self.entry(A)["votes"], self.entry(A)["by"]), (2, "Léa"))

    def test_ties_go_to_the_oldest(self):
        lea, tom = self.begin("Léa", "Tom")
        for token, track in ((lea, A), (tom, B), (lea, C)):
            self.party.propose(token, track)
        self.assertEqual(self.queue(), [A, B, C])
        self.vote(tom, C)
        self.assertEqual(self.queue(), [C, A, B])
        self.vote(lea, B)
        self.assertEqual(self.queue(), [B, C, A])  # B a rejoint C, plus récent

    def test_vote_withdrawn(self):
        lea, tom = self.begin("Léa", "Tom")
        self.party.propose(lea, A)
        self.party.propose(tom, B)
        self.vote(lea, B)
        self.vote(lea, B)
        self.assertEqual(self.entry(B)["votes"], 2)
        self.vote(lea, B, False)
        self.vote(lea, B, False)
        self.assertEqual(self.queue(), [A, B])
        self.assertFalse(self.entry(B, lea)["voted"])
        self.assertTrue(self.entry(B, tom)["voted"])
        self.refused("invalide", self.party.vote, lea, self.entry(B)["id"], "non", error=ValueError)
        self.refused("plus en attente", self.party.vote, lea, 999, True)

    def together(self, *calls):
        barrier, errors = threading.Barrier(len(calls)), []

        def run(call):
            barrier.wait(5)
            try:
                call()
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=run, args=(c,)) for c in calls]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(errors, [])

    def test_simultaneous_votes_all_count(self):
        tokens = self.begin(*(f"Invité {i}" for i in range(8)))
        self.party.propose(tokens[0], A)
        entry = self.entry(A)["id"]
        self.together(*(lambda t=t: self.party.vote(t, entry, True) for t in tokens * 2))
        self.assertEqual(self.entry(A)["votes"], 8)

    def test_simultaneous_proposals_of_one_track(self):
        lea, tom = self.begin("Léa", "Tom")
        both, find = threading.Barrier(2), self.party.lookup

        def lookup(track_id):
            both.wait(5)  # les deux ont vérifié la file avant que l'un des deux n'ajoute
            return find(track_id)
        self.party.lookup = lookup
        self.together(lambda: self.party.propose(lea, A), lambda: self.party.propose(tom, A))
        self.assertEqual(self.queue(), [A])
        self.assertEqual(self.entry(A)["votes"], 2)

    def test_a_track_played_less_than_an_hour_ago_is_refused(self):
        lea, = self.begin("Léa")
        self.party.propose(lea, A)
        self.finish()
        self.refused("en ce moment", self.party.propose, lea, A)
        self.finish()
        self.refused("déjà passé il y a 0 min.*dans 60 min", self.party.propose, lea, A)
        self.refused("déjà passé", self.party.propose, lea, "7005")  # la playlist de fond aussi
        self.now += 3590
        self.refused("dans 1 min", self.party.propose, lea, A)
        self.now += 10
        self.party.propose(lea, A)

    def test_tracks_heard_before_the_party_count(self):
        self.finish()
        lea, = self.begin("Léa")
        self.refused("déjà passé", self.party.propose, lea, "7005")

    def test_a_track_skipped_at_once_can_be_proposed(self):
        lea, = self.begin("Léa")
        self.party.skip()
        self.listen(2)
        self.party.propose(lea, "7005")

    # -- Enchaînement -----------------------------------------------------------
    def test_starting_does_not_cut_the_current_track(self):
        self.player.call("play", "track", A)
        self.listen(10)
        self.party.start(BACKGROUND)
        self.listen(20)
        self.assertEqual((self.playing(), self.launched), (A, []))
        self.finish()
        self.assertEqual(self.playing(), "7005")

    def test_the_best_one_plays_when_the_track_ends(self):
        lea, tom = self.begin("Léa", "Tom")
        self.party.propose(lea, A)
        self.party.propose(tom, B)
        self.vote(lea, B)
        self.listen(160)
        self.assertEqual(self.playing(), "7005")
        self.finish()
        self.assertEqual(self.playing(), B)
        self.assertLess(self.player.call("state")["position"], 1.1)  # lancé dès la fin
        view = self.party.view()
        self.assertEqual((view["current"]["track"]["id"], view["current"]["by"]), (B, "Tom"))
        self.assertEqual(self.queue(), [A])
        self.finish()
        self.assertEqual(self.playing(), A)
        self.finish()  # la playlist de fond reprend où elle en était
        self.assertEqual((self.playing(), self.party.view()["current"]["by"]), ("7016", None))
        self.assertEqual(self.launched, ["7005", B, A])

    def test_without_proposals_the_background_goes_on(self):
        self.begin()
        for expected in ("7016", "7002", "7019", "7008", "7017", "7021", "7004", "7005", "7016"):
            self.finish()
            self.assertEqual(self.playing(), expected)
            self.assertEqual(self.party.view()["current"]["track"]["id"], expected)
        self.assertLessEqual(len(self.launched), 2)  # le lecteur enchaîne seul

    def test_a_pause_is_not_an_end(self):
        lea, = self.begin("Léa")
        self.party.propose(lea, A)
        self.listen(20)
        self.player.call("control", "pause")
        self.listen(600)
        self.assertEqual((self.playing(), self.player.call("state")["playing"]), ("7005", False))
        self.player.call("control", "play")
        self.finish()
        self.assertEqual(self.playing(), A)

    def test_a_track_chosen_by_hand_is_not_cut(self):
        lea, = self.begin("Léa")
        self.party.propose(lea, A)
        self.player.call("playIn", "album", "9003", D)
        self.listen(60)
        self.assertEqual(self.playing(), D)
        self.finish()
        self.assertEqual(self.playing(), A)

    def test_a_pending_track_played_by_the_background_leaves_the_queue(self):
        lea, = self.begin("Léa")
        self.party.propose(lea, "7016")
        self.finish()
        self.assertEqual((self.playing(), self.queue()), ("7016", []))
        self.assertEqual(self.party.view()["current"]["by"], "Léa")
        self.assertEqual(self.launched, ["7005"])

    def test_the_end_of_a_track_missed_during_an_outage(self):
        lea, = self.begin("Léa")
        self.party.propose(lea, A)
        self.now += 176 + 30  # le suivant joue depuis 30 s : on le laisse
        self.listen(10)
        self.assertEqual(self.playing(), "7016")
        self.finish()
        self.assertEqual(self.playing(), A)

    def test_host_skips_and_removes(self):
        lea, tom = self.begin("Léa", "Tom")
        for track in (A, B):
            self.party.propose(lea, track)
        self.vote(tom, A)
        self.party.remove(self.entry(A)["id"])
        self.assertEqual(self.queue(), [B])
        self.refused("plus en attente", self.party.remove, 999)
        self.party.skip()
        self.assertEqual(self.playing(), B)
        self.listen(4)
        self.party.skip()
        self.listen(4)
        self.assertEqual((self.playing(), self.launched), ("7016", ["7005", B, "7016"]))

    def test_unplayable_track_is_removed_and_the_next_one_tried(self):
        lea, tom = self.begin("Léa", "Tom")
        self.party.propose(lea, UNPLAYABLE)
        self.party.propose(lea, A)
        self.vote(tom, UNPLAYABLE)
        self.finish()
        self.assertEqual((self.playing(), self.queue()), (A, []))
        self.finish()
        self.assertEqual(self.playing(), "7016")
        self.party.propose(lea, UNPLAYABLE)  # il n'est pas passé

    def test_only_unplayable_tracks(self):
        lea, = self.begin("Léa")
        self.party.propose(lea, UNPLAYABLE)
        self.finish()
        self.assertEqual((self.playing(), self.queue()), ("7016", []))

    def test_a_failure_that_may_not_come_from_the_track_keeps_it(self):
        lea, tom = self.begin("Léa", "Tom")
        self.party.propose(lea, A)
        self.party.propose(tom, B)
        self.failure, self.failing = RuntimeError("Failed to fetch"), [A]
        self.finish()
        self.assertEqual((self.playing(), self.queue()), (B, [A]))
        self.failure = None
        self.finish()
        self.assertEqual(self.playing(), A)

    def test_unreachable_player(self):
        lea, = self.begin("Léa")
        self.party.propose(lea, A)
        self.failure = OSError("Chromium absent")
        self.finish()
        self.listen(20)
        self.assertEqual((self.playing(), self.queue()), ("7016", [A]))
        self.assertEqual(self.journal.getvalue().count("Chromium absent"), 1)
        self.refused("absent", self.party.skip, error=OSError)
        self.failure = None
        self.listen(20)
        self.assertEqual(self.playing(), "7016")
        self.finish()
        self.assertEqual(self.playing(), A)

    def test_a_silent_player_is_started_again_as_soon_as_possible(self):
        self.player.call("play", "track", A)
        self.listen(4)
        self.party.start(BACKGROUND)
        self.failure = OSError("Chromium absent")
        self.finish()
        self.listen(20)
        self.assertFalse(self.player.call("state")["playing"])
        self.failure = None
        self.listen(2)
        self.assertEqual((self.playing(), self.player.call("state")["playing"]), ("7005", True))

    def test_a_lasting_failure_is_logged_once(self):
        self.player.call("play", "track", C)
        self.listen(4)
        self.party.start(BACKGROUND)
        lea = self.party.join(self.party.host_view()["code"], "Léa")["token"]
        for track in (A, B):
            self.party.propose(lea, track)
        self.failure = RuntimeError("Failed to fetch")
        self.finish()
        self.listen(60)  # rien ne joue : on réessaie à chaque lecture, sans remplir le journal
        self.assertEqual(self.queue(), [A, B])
        self.assertEqual(self.journal.getvalue().count("\n"), 3)  # les deux morceaux, puis la playlist
        self.failure = None
        self.listen(2)
        self.assertEqual(self.playing(), A)

    def test_a_player_that_plays_nothing_known(self):
        self.begin()
        self.failure = OSError("Chromium absent")
        self.now += 200
        self.party.observe(Observation(self.now, "Playing", 0, None))
        self.failure = None
        self.party.observe(Observation(self.now + 2, "Playing", 0, None))
        self.assertEqual(self.launched[-1], "7016")

    def test_the_music_goes_on_after_the_party(self):
        lea, = self.begin("Léa")
        self.party.propose(lea, A)
        self.party.stop()
        self.finish()
        self.assertEqual(self.playing(), "7016")

    # -- Redémarrage et journal ----------------------------------------------------
    def test_survives_a_restart(self):
        lea, tom = self.begin("Léa", "Tom")
        for track in (A, B, C):
            self.party.propose(lea, track)
        self.vote(tom, B)
        self.finish()
        before = self.party.view(tom), self.party.host_view()
        self.start_server()
        self.listen(4)
        self.assertEqual((self.party.view(tom), self.party.host_view()), before)
        self.refused("déjà passé", self.party.propose, tom, "7005")
        self.finish()
        self.assertEqual(self.playing(), A)
        self.party.stop()
        self.start_server()
        self.assertFalse(self.party.active)

    def test_the_file_is_private(self):
        self.begin("Léa")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["party.json"])

    def test_unreadable_file_is_set_aside(self):
        os.makedirs(os.path.dirname(self.path))
        for content in ("{abîmé", "[]", '{"version": 99}', '{"version": 1}'):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(content)
            self.start_server()
            self.assertFalse(self.party.active)
            with open(self.path + ".illisible", encoding="utf-8") as f:
                self.assertEqual(f.read(), content)
        self.begin()

    def test_the_party_goes_on_when_the_disk_fails(self):
        with open(os.path.dirname(self.path), "w"):
            pass  # un fichier à la place du dossier
        lea, = self.begin("Léa")
        self.party.propose(lea, A)
        self.assertEqual(self.queue(), [A])
        self.assertEqual(self.journal.getvalue().count("non enregistrée"), 1)

    def test_no_secret_in_the_log_nor_in_what_guests_see(self):
        lea, = self.begin("Léa")
        for track in (UNPLAYABLE, A):
            self.party.propose(lea, track)
        self.failure, self.failing = RuntimeError("raté"), [A]
        self.finish()
        self.failure = OSError("absent")
        self.failing = None
        self.finish()
        self.assertIn("refusé", self.journal.getvalue())
        shown = json.dumps([self.party.view(), self.party.view(lea)])
        for secret in (lea, self.code):
            self.assertNotIn(secret, self.journal.getvalue())
            self.assertNotIn(secret, shown)

    # -- Suivi en direct --------------------------------------------------------------
    def test_every_change_is_announced(self):
        lea, tom = self.begin("Léa", "Tom")
        _, version = self.party.next_view(lea, None, 0)
        self.assertEqual(self.party.next_view(lea, version, 0), (None, version))
        self.listen(10)  # le temps qui passe n'est pas un changement
        self.assertEqual(self.party.next_view(lea, version, 0), (None, version))
        self.party.propose(tom, A)
        steps = [lambda: self.vote(lea, A), lambda: self.vote(lea, A, False), self.finish,
                 lambda: self.party.propose(tom, B), lambda: self.party.remove(self.entry(B)["id"])]
        for step in steps:
            _, version = self.party.next_view(lea, version, 0)
            step()
            self.assertIsNotNone(self.party.next_view(lea, version, 0)[0])
        self.party.stop()
        self.begin()
        self.assertEqual(self.party.next_view(lea, version, 0)[0], {"active": False})

    def test_a_change_wakes_those_who_wait(self):
        lea, = self.begin("Léa")
        _, version = self.party.next_view(None, None, 0)
        self.together(lambda: self.assertEqual(len(self.party.next_view(None, version, 5)[0]["queue"]), 1),
                      lambda: self.party.propose(lea, A))


if __name__ == "__main__":
    unittest.main()
