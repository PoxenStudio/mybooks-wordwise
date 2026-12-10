import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.gloss import build_glossary, detect_pos_type


class GlossTest(unittest.TestCase):
    def test_chinese_short_and_full(self):
        result = {
            "definition": (
                "n. fruit with red or yellow or green skin and sweet to tart crisp whitish flesh\n"
                "n. native Eurasian tree widely cultivated in many varieties\n"
                "n. 苹果, 家伙\n[医] 苹果"
            ),
            "phonetic": "'æpl",
            "dictionary_name": "ECDICT英汉词典",
        }
        gloss = build_glossary(result, "zh")
        self.assertEqual(gloss.phonetic, "'æpl")
        self.assertEqual(gloss.short_def, "苹果")
        self.assertIn("苹果", gloss.full_def)
        self.assertNotIn("[医]", gloss.full_def)
        self.assertEqual(gloss.pos_type, 0)
        self.assertEqual(gloss.source_label, "ECDICT英汉词典")

    def test_chinese_prefers_shortest_when_long(self):
        result = {
            "definition": "n. 这是一个非常长的中文释义超过十个字\nn. 短义",
            "phonetic": "",
            "dictionary_name": "x",
        }
        self.assertEqual(build_glossary(result, "zh").short_def, "短义")

    def test_english_short_limited_to_five_words(self):
        result = {
            "definition": "v. to move quickly on foot, to go faster than walking; run",
            "phonetic": "",
            "dictionary_name": "x",
        }
        gloss = build_glossary(result, "en")
        self.assertLessEqual(len(gloss.short_def.split()), 5)
        self.assertEqual(gloss.pos_type, 1)

    def test_pos_type_detection(self):
        self.assertEqual(detect_pos_type("adj. fine"), 2)
        self.assertEqual(detect_pos_type("adv. quickly"), 3)
        self.assertEqual(detect_pos_type("prep. above"), 8)
        self.assertEqual(detect_pos_type("pron. they"), 9)
        self.assertEqual(detect_pos_type("unknown"), 7)

    def test_empty_definition(self):
        gloss = build_glossary({"definition": "", "phonetic": ""}, "zh")
        self.assertEqual(gloss.short_def, "")
        self.assertEqual(gloss.full_def, "")


if __name__ == "__main__":
    unittest.main()
