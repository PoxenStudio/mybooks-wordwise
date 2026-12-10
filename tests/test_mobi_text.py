import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.mobi_text import iter_segments, locate_hit
from backend.text_match import Hit


class MobiTextTest(unittest.TestCase):
    def setUp(self):
        self.html = b"<html><body><p>An apple &amp; a pear.</p></body></html>"
        self.segments = list(iter_segments(self.html, "utf-8"))

    def test_extract_segment_text(self):
        self.assertEqual(len(self.segments), 1)
        _start, _escaped, plain = self.segments[0]
        self.assertEqual(plain, "An apple & a pear.")

    def test_locate_single_word(self):
        start, escaped, plain = self.segments[0]
        hit = Hit(3, 8, "apple", "apple", 3)
        located = locate_hit(start, escaped, hit, "utf-8")
        self.assertEqual(located[0], self.html.index(b"apple"))
        self.assertIsNone(located[1])

    def test_locate_phrase_sets_end(self):
        start, escaped, plain = self.segments[0]
        hit = Hit(11, 17, "a pear", "a pear", 2)
        located = locate_hit(start, escaped, hit, "utf-8")
        self.assertEqual(located[0], self.html.index(b"a pear"))
        self.assertEqual(located[1] - located[0], len(b"a pear"))

    def test_html_entity_fallback(self):
        html = b"<body><p>fish &amp; chips</p></body>"
        start, escaped, plain = list(iter_segments(html, "utf-8"))[0]
        self.assertEqual(plain, "fish & chips")
        hit = Hit(5, 6, "&", "&", 1)
        located = locate_hit(start, escaped, hit, "utf-8")
        self.assertEqual(located[0], html.index(b"&amp;"))


if __name__ == "__main__":
    unittest.main()
