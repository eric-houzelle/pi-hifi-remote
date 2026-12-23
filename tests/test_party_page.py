"""La page des invités et l'écran de l'hôte : ce qui se vérifie sans navigateur."""
import os
import re
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def static(name):
    with open(os.path.join(ROOT, "static", name), encoding="utf-8") as f:
        return f.read()


class PartyPageTest(unittest.TestCase):
    def test_guests_get_nothing_but_the_party(self):
        page = static("soiree.html") + static("party.js")
        calls = set(re.findall(r"/api/[\w/]+", page))
        self.assertEqual(calls, {"/api/party/join", "/api/party/propose", "/api/party/vote",
                                 "/api/party/events", "/api/search"})
        self.assertEqual(re.findall(r"<a\b|index\.html|manifest", page), [])

    def test_names_and_titles_are_never_read_as_html(self):
        for name in ("soiree.html", "party.js", "party-host.js"):
            code = re.sub(r"/\*.*?\*/", "", static(name), flags=re.S)
            self.assertNotRegex(code, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|setHtml", name)
        # Le seul HTML que l'écran de l'hôte donne à la télécommande est fixe.
        self.assertEqual(re.findall(r"fillSheet\((.*)\)", static("party-host.js")),
                         ["page, '<div id=\"party-host\"></div>', 'Soirée'"])

    @unittest.skipUnless(shutil.which("node"), "sans Node.js, la reconnexion n'est pas vérifiée")
    def test_the_page_reconnects_by_itself(self):
        self.play("party_follow.js", "party.js")

    @unittest.skipUnless(shutil.which("node"), "sans Node.js, l'identité de l'invité n'est pas vérifiée")
    def test_the_phone_remembers_the_guest(self):
        self.play("party_guest.js", "soiree.html")

    def play(self, script, page):
        run = subprocess.run(["node", os.path.join(ROOT, "tests", script), os.path.join(ROOT, "static", page)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual((run.returncode, run.stdout), (0, "ok\n"), run.stderr)


if __name__ == "__main__":
    unittest.main()
