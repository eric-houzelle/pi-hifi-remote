"""Lecture du format LRC, sur des paroles inventées."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import lrc


def pairs(text):
    return [(line["at"], line["text"]) for line in lrc.parse(text)]


class LrcTest(unittest.TestCase):
    def test_times_are_in_seconds(self):
        self.assertEqual(pairs("[00:12.30]Le seau déborde\n[01:02.345] La lampe dort \n[100:00]Fin"),
                         [(12.3, "Le seau déborde"), (62.345, "La lampe dort"), (6000, "Fin")])

    def test_other_ways_of_writing_a_time(self):
        self.assertEqual(pairs("[0:01.5]a\r\n[00:02:50]b\r\n[00:03,25]c"), [(1.5, "a"), (2.5, "b"), (3.25, "c")])

    def test_several_times_on_a_line_are_sorted_with_the_others(self):
        self.assertEqual(pairs("[00:10.00][00:30.00] [00:50.00]Refrain\n[00:20.00]Couplet"),
                         [(10, "Refrain"), (20, "Couplet"), (30, "Refrain"), (50, "Refrain")])

    def test_offset_applies_to_every_line_wherever_it_is(self):
        # Une valeur positive avance les paroles.
        self.assertEqual(pairs("[00:10.00]a\n[offset:+500]\n[00:20.00]b"), [(9.5, "a"), (19.5, "b")])
        self.assertEqual(pairs("[Offset: -250]\n[00:10.00]a"), [(10.25, "a")])
        self.assertEqual(pairs("[offset:5000]\n[00:01.00]a"), [(0, "a")])
        self.assertEqual(pairs("[offset:bientôt]\n[00:01.00]a"), [(1, "a")])

    def test_a_timed_empty_line_is_a_silence_and_a_blank_one_is_nothing(self):
        self.assertEqual(pairs("[00:01.00]a\n\n   \n[00:05.00]\n[00:09.00]b"), [(1, "a"), (5, ""), (9, "b")])

    def test_tags_and_malformed_lines_are_ignored(self):
        self.assertEqual(pairs("\ufeff[ti:Le Seau]\n[ar:Personne]\nsans temps\n[00:75.00]a\n[xx:10.00]b\n[00:10.00\n"
                               "[00:-1.00]c\n[]\n[00:01.00][00:99.00]d\n[00:02.00][Refrain] e"),
                         [(1, "d"), (2, "[Refrain] e")])

    def test_word_times_are_removed(self):
        self.assertEqual(pairs("[00:01.00] <00:01.00> Le <00:01.50> seau"), [(1, "Le seau")])

    def test_nothing_to_read(self):
        self.assertEqual(lrc.parse(""), [])


if __name__ == "__main__":
    unittest.main()
