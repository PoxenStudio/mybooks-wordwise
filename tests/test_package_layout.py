import ast
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

REQUIRED_FILES = [
    "manifest.json",
    "icon.png",
    ".toolbuilder.json",
    "backend/__init__.py",
    "backend/tool.py",
    "backend/data/lemma_index.db",
    "frontend/index.html",
    "frontend/app.js",
    "frontend/app.css",
    "frontend/lib/i18n.js",
    "frontend/locales/manifest.json",
    "frontend/locales/zh.json",
    "frontend/locales/en.json",
    "frontend/locales/zh-TW.json",
    "scripts/build.py",
    "scripts/build_lemma_index.py",
]


class PackageLayoutTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "manifest.json"), "r", encoding="utf-8") as stream:
            self.manifest = json.load(stream)

    def test_required_files(self):
        for relative in REQUIRED_FILES:
            self.assertTrue(os.path.exists(os.path.join(ROOT, relative)), relative)

    def test_manifest_fields(self):
        for key in ("tool_id", "name", "description", "revision", "author",
                    "core_api_version", "entry_backend", "entry_frontend", "repo_url"):
            self.assertTrue(self.manifest.get(key), key)
        self.assertEqual(self.manifest["tool_id"], "wordwise")
        self.assertEqual(self.manifest["entry_backend"], "tool.WordwiseTool")
        self.assertEqual(self.manifest["entry_frontend"], "index.html")
        self.assertEqual(self.manifest["repo_url"], "https://github.com/PoxenStudio/mybooks-wordwise")

    def test_routes_and_handlers_exist(self):
        with open(os.path.join(ROOT, "backend", "tool.py"), "r", encoding="utf-8") as stream:
            tree = ast.parse(stream.read())
        classes = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
        self.assertIn("WordwiseTool", classes)
        routes = self.manifest["api_routes"]
        self.assertEqual(len({route["path"] for route in routes}), len(routes))
        for route in routes:
            handler = route["handler"].rsplit(".", 1)[-1]
            self.assertIn(handler, classes, route["path"])

    def test_locales_have_same_keys(self):
        catalogs = {}
        for locale in ("zh", "en", "zh-TW"):
            with open(os.path.join(ROOT, "frontend", "locales", locale + ".json"),
                      "r", encoding="utf-8") as stream:
                catalogs[locale] = json.load(stream)
        reference = set(catalogs["zh"])
        for locale, catalog in catalogs.items():
            self.assertEqual(reference, set(catalog), locale)
            self.assertTrue(all(isinstance(value, str) and value for value in catalog.values()))

    def test_frontend_uses_bridge_and_locales(self):
        with open(os.path.join(ROOT, "frontend", "index.html"), "r", encoding="utf-8") as stream:
            html = stream.read()
        self.assertIn("/static/toolbox-bridge.js", html)
        self.assertIn("lib/i18n.js", html)
        self.assertIn("app.js", html)
        with open(os.path.join(ROOT, "frontend", "app.js"), "r", encoding="utf-8") as stream:
            script = stream.read()
        for path in ("books?", "settings", "preview", "start", "progress?", "resume", "download?"):
            self.assertIn(path, script)


if __name__ == "__main__":
    unittest.main()
