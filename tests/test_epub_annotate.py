import os
import sqlite3
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.epub_annotate import EpubError, annotate_epub
from backend.gloss import Glossary
from backend.lemma_index import LemmaIndex

CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

OPF = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">test</dc:identifier>
    <dc:title>Test</dc:title>
    <dc:language>en</dc:language>
  </metadata>
  <manifest>
    <item id="ch1" href="chapters/ch1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
  </spine>
</package>
"""

CHAPTER = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>Chapter</title></head>
<body><p>Many appellations and deranged ideas.</p></body>
</html>
"""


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
    conn.executemany("INSERT INTO lemmas VALUES (?, ?, ?)", [
        ("appellation", "noun", 3),
        ("deranged", "adjective", 4),
    ])
    conn.executemany("INSERT INTO forms VALUES (?, ?)", [
        ("appellation", "appellation"),
        ("appellations", "appellation"),
        ("deranged", "deranged"),
    ])
    conn.executemany("INSERT INTO meta VALUES (?, ?)", [("max_phrase_words", "5")])
    conn.commit()
    conn.close()
    return LemmaIndex(path)


class EpubAnnotateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.source = os.path.join(self.tmp.name, "book.epub")
        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            archive.writestr("META-INF/container.xml", CONTAINER)
            archive.writestr("OEBPS/content.opf", OPF)
            archive.writestr("OEBPS/chapters/ch1.xhtml", CHAPTER)
        self.index = build_index(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_annotation_output(self):
        glosses = {"appellation": Glossary("", "别名", "n. 别名", 0)}
        output = os.path.join(self.tmp.name, "out.epub")
        stats = annotate_epub(
            self.source, output, os.path.join(self.tmp.name, "extract"),
            self.index, glosses, "zh", 5,
        )
        self.assertEqual(stats, {"annotations": 1, "lemmas": 1})
        self.assertEqual(glosses["appellation"].number, 0)

        with zipfile.ZipFile(output) as archive:
            names = archive.namelist()
            self.assertEqual(names[0], "mimetype")
            self.assertEqual(archive.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
            self.assertIn("OEBPS/word_wise.xhtml", names)
            chapter = archive.read("OEBPS/chapters/ch1.xhtml").decode("utf-8")
            self.assertIn("wordwise", chapter)
            self.assertIn("<ruby", chapter)
            self.assertIn("../word_wise.xhtml#ww0", chapter)
            self.assertNotIn("deranged", chapter.split("wordwise")[0])
            footnotes = archive.read("OEBPS/word_wise.xhtml").decode("utf-8")
            self.assertIn('id="ww0"', footnotes)
            self.assertIn("appellation", footnotes)
            opf = archive.read("OEBPS/content.opf").decode("utf-8")
            self.assertIn("word_wise.xhtml", opf)
            self.assertIn('idref="word_wise.xhtml"', opf)

    def test_no_gloss_raises(self):
        output = os.path.join(self.tmp.name, "out.epub")
        with self.assertRaises(EpubError) as ctx:
            annotate_epub(
                self.source, output, os.path.join(self.tmp.name, "extract"),
                self.index, {}, "zh", 5,
            )
        self.assertEqual(ctx.exception.code, "book.no_match")


if __name__ == "__main__":
    unittest.main()
