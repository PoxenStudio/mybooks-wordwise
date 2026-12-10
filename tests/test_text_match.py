import os
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.lemma_index import LemmaIndex
from backend.text_match import match_text, tokenize


def build_index(directory):
    path = os.path.join(directory, "index.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE lemmas (lemma TEXT PRIMARY KEY, pos TEXT, difficulty INTEGER);
        CREATE TABLE forms (form TEXT, lemma TEXT, PRIMARY KEY (form, lemma));
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        """
    )
    lemmas = [
        ("from a to z", "phrase", 2),
        ("new york", "noun", 1),
        ("york", "noun", 3),
        ("apple", "noun", 3),
        ("deranged", "adjective", 4),
        ("don't", "verb", 3),
    ]
    conn.executemany("INSERT INTO lemmas VALUES (?, ?, ?)", lemmas)
    forms = [
        ("from a to z", "from a to z"),
        ("new york", "new york"),
        ("york", "york"),
        ("apple", "apple"),
        ("apples", "apple"),
        ("deranged", "deranged"),
        ("don't", "don't"),
    ]
    conn.executemany("INSERT INTO forms VALUES (?, ?)", forms)
    conn.executemany("INSERT INTO meta VALUES (?, ?)", [("max_phrase_words", "5")])
    conn.commit()
    conn.close()
    return LemmaIndex(path)


class TextMatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.index = build_index(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.index.close()
        cls.tmp.cleanup()

    def test_tokenize_handles_apostrophes(self):
        tokens = tokenize("Don\u2019t stop, it's fine.")
        self.assertEqual([token.word for token in tokens], ["Don\u2019t", "stop", "it's", "fine"])

    def test_single_word_and_inflection(self):
        hits = match_text("An apple, two apples.", self.index, 5)
        self.assertEqual([hit.lemma for hit in hits], ["apple", "apple"])

    def test_longest_phrase_wins(self):
        hits = match_text("new york is far", self.index, 5)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].lemma, "new york")
        self.assertEqual(hits[0].surface, "new york")

    def test_difficulty_filter(self):
        hits = match_text("apple deranged", self.index, 3)
        self.assertEqual([hit.lemma for hit in hits], ["apple"])

    def test_curly_apostrophe(self):
        hits = match_text("I don\u2019t know", self.index, 5)
        self.assertEqual([hit.lemma for hit in hits], ["don't"])

    def test_phrase_requires_single_space(self):
        hits = match_text("from  a  to  z", self.index, 5)
        self.assertEqual([hit.lemma for hit in hits if hit.lemma == "from a to z"], [])


if __name__ == "__main__":
    unittest.main()
