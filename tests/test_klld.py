import os
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.gloss import Glossary
from backend.klld import KlldStore, MissStore


class KlldTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "kll.en.zh.mybooks.klld")
        self.store = KlldStore(self.path, "zh", "ECDICT英汉词典")

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_and_reload(self):
        first = Glossary("'æpl", "苹果", "n. 苹果", 0)
        ids = self.store.append({"apple": first})
        self.assertEqual(ids["apple"], 1)
        second = Glossary("x", "称呼", "n. 称呼", 0)
        ids = self.store.append({"appellation": second})
        self.assertEqual(ids["appellation"], 2)
        self.assertEqual(self.store.count(), 2)

        loaded = self.store.load(["apple", "appellation"])
        self.assertEqual(loaded["apple"].short_def, "苹果")
        self.assertEqual(loaded["apple"].full_def, "n. 苹果")
        self.assertEqual(loaded["appellation"].short_def, "称呼")
        self.assertEqual(len(self.store.existing(["apple", "appellation"])), 2)

    def test_metadata_and_sources(self):
        self.store.append({"apple": Glossary("", "苹果", "n. 苹果", 0)})
        conn = sqlite3.connect(self.path)
        try:
            metadata = dict(conn.execute("SELECT key, value FROM metadata"))
            self.assertEqual(len(metadata), 9)
            self.assertEqual(metadata["definitionLanguage"], "zh")
            self.assertEqual(metadata["lemmaLanguage"], "en")
            source = conn.execute("SELECT label FROM sources WHERE id = 3").fetchone()[0]
            self.assertEqual(source, "ECDICT英汉词典")
            pos_types = conn.execute("SELECT count(*) FROM pos_types").fetchone()[0]
            self.assertEqual(pos_types, 12)
        finally:
            conn.close()

    def test_missing_store(self):
        misses = MissStore(os.path.join(self.tmp.name, "misses.db"))
        misses.add("zh", ["zzzz", "zzzz"])
        self.assertEqual(misses.load("zh", ["zzzz", "known"]), {"zzzz"})
        self.assertEqual(misses.load("en", ["zzzz"]), set())


if __name__ == "__main__":
    unittest.main()
