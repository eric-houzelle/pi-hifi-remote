"""QR code : comparé à ceux d'un autre générateur (node-qrcode), pour le même texte et le même masque."""
import hashlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import qr

SHORT = """\
#######..####.#######
#.....#...#.#.#.....#
#.###.#.###.#.#.###.#
#.###.#.#.#.#.#.###.#
#.###.#.#...#.#.###.#
#.....#.#..#..#.....#
#######.#.#.#.#######
........#............
#.#####....#..#####..
.##....##.###..#.#...
##....#.#...###.##.#.
#..###..#.###.#..####
.##...##..#.#...#.#..
........#.#.#.###..#.
#######..#.#.#.#.###.
#.....#.#........###.
#.###.#.##.#.....##.#
#.###.#.########..#..
#.###.#.##..#.#......
#.....#..#.####..##..
#######.#...#.....##."""

ADDRESS = """\
#######...##.##..#.#..#######
#.....#...#...###.#...#.....#
#.###.#.#..##.###.....#.###.#
#.###.#.##....##.##.#.#.###.#
#.###.#.#..#....#..#..#.###.#
#.....#.#...#..#..#...#.....#
#######.#.#.#.#.#.#.#.#######
........#.###.###.#..........
#.#####..####.##.####.#####..
.##....###.##...####..#.#...#
#..####.#.#..#.###.....##....
###..#...##.#...#..#.##.#..#.
#.#####...#.#.#..#.###.#.##..
.#.....##.#.....#..#..#.#.#.#
.####.########.####..##...#..
.....#.....##.#......#.#...#.
.###..##.###..##.#..##....#..
#..#...##..#....####.##.###.#
#...###..#..#.####....#..##..
#.#.#..##...#...#..#.##.#..#.
#.#...##.####.#.##..#####.###
........##.##....####...#####
#######...#.#.###.###.#.###..
#.....#.#.....###...#...#..##
#.###.#.##.....#.#..#########
#.###.#.#.#.##..#...##.#...##
#.###.#.####.#.######.#.##.#.
#.....#...##..###.#.##.##..#.
#######.##.#...#.#.......##.."""

# (longueur du texte, côté du QR code, empreinte SHA-256 de son dessin)
LONGER = [
    (14, 21, "16c2a9c62e8972d737ae649195820bc6ea346260993c0ce9e6008f54da974cd5"),
    (15, 25, "2d1edd5f11424434313949c51e58e44d9ff1fa895b14df3da5de87090bfe5312"),
    (62, 33, "64da46dc033250b2bcf8742c102cec6c9510c08bbe45f5e31f4b191d712a4efa"),
    (63, 37, "0e243f6da30346c353a1098e02ed3b22cb56f558969590f8f84962792a318b01"),
    (107, 45, "38910f345b76bd8ab41fdf1e9f73f0b4987269a8a3440b1928aec617b7141a2f"),
    (123, 49, "534418d40681fb9fb6e2d0564034f8f4164dc6985f9f67b224ff229f67b2f3a9"),
    (152, 49, "a0aa399b8e0a2ed559f0715889f49d6d27a02f467419fe3ec0905d4545d44720"),
    (180, 53, "caaeaacc5a906f87d0ca63c8aaa18f0224d82b164871c79a21b611212ae9e1a2"),
    (181, 57, "18ebce5a765431daed87ee22a8d64974f6d3cee557cb32027073fe91f4fb1c79"),
    (213, 57, "5a9992147f5018ad5ce0d0665a2c1bfd0faa9a19e5e7e331de32bea78509bb99"),
]


def drawing(text):
    return "\n".join("".join("#" if dark else "." for dark in row) for row in qr.matrix(text))


class QrTest(unittest.TestCase):
    maxDiff = None

    def test_known_examples(self):
        self.assertEqual(drawing("SOIREE-É"), SHORT)
        self.assertEqual(drawing("http://192.168.1.20:8090/soiree?code=ABCDE"), ADDRESS)

    def test_every_size(self):
        """Aux limites des tailles : l'alignement, les blocs et le numéro de version changent."""
        for length, side, digest in LONGER:
            with self.subTest(length=length):
                text = ("http://exemple.fr/" + "abcdefghij" * 30)[:length]
                self.assertEqual(len(qr.matrix(text)), side)
                self.assertEqual(hashlib.sha256(drawing(text).encode()).hexdigest(), digest)

    def test_too_long(self):
        with self.assertRaisesRegex(ValueError, "trop long"):
            qr.matrix("x" * 214)

    def test_svg(self):
        svg = qr.svg("SOIREE-É")
        # 21 modules et la marge blanche de 4 modules, sans laquelle un téléphone peut ne rien lire.
        self.assertIn('viewBox="0 0 29 29"', svg)
        self.assertIn('fill="#fff"', svg)
        self.assertEqual(svg.count("h1v1h-1z"), SHORT.count("#"))
        self.assertIn("M4 4h1v1h-1z", svg)


if __name__ == "__main__":
    unittest.main()
