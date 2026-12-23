"""L'adresse et le QR code donnés aux invités."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import party_invite
import qr


class InviteTest(unittest.TestCase):
    def test_the_address_the_host_uses(self):
        for host in ("192.168.1.20:8090", "hifi.local", "[fd00::1]:8090"):
            self.assertEqual(party_invite.page_url(host, 8090, "pi"), f"http://{host}/soiree")

    def test_an_address_only_the_pi_understands_is_replaced(self):
        for host in ("localhost:8090", "127.0.0.1:8090", "[::1]:8090", "LOCALHOST:8090", "0.0.0.0:8090", "[::]:8090"):
            self.assertEqual(party_invite.page_url(host, 8090, "pi"), "http://pi.local:8090/soiree")
        self.assertEqual(party_invite.page_url("localhost", 8090, "pi.maison"), "http://pi.maison/soiree")

    def test_without_a_usable_host_header(self):
        for host in (None, "", "[::1", "a/b", "a b", "x:y", "moi@pi"):
            self.assertEqual(party_invite.page_url(host, 8090, "pi"), "http://pi.local:8090/soiree")

    def test_the_qr_code_opens_the_page_with_the_code(self):
        invite = party_invite.invite("192.168.1.20:8090", 8090, "ABCDE")
        self.assertEqual(invite, {"code": "ABCDE", "url": "http://192.168.1.20:8090/soiree",
                                  "qr": qr.svg("http://192.168.1.20:8090/soiree?code=ABCDE")})


if __name__ == "__main__":
    unittest.main()
