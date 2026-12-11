import io
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.dict_client import DictClient, DictError


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = json.dumps(payload).encode("utf-8")
        self.status = status
        self.url = ""

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class DictClientTest(unittest.TestCase):
    def client(self):
        return DictClient("https://example.com/dict", "sk-test")

    def test_query_builds_expected_url(self):
        response = FakeResponse({"results": [{"word": "apple", "definition": "n. 苹果"}]})
        with mock.patch("backend.dict_client.urllib.request.urlopen", return_value=response) as opened:
            results = self.client().query("apple", "zh")
        url = opened.call_args[0][0].full_url
        self.assertIn("/api/v1/query", url)
        self.assertIn("word=apple", url)
        self.assertIn("from=en", url)
        self.assertIn("to=zh-Hans", url)
        self.assertIn("full_style=false", url)
        self.assertEqual(results[0]["word"], "apple")

    def test_token_invalid(self):
        error = urllib.error.HTTPError("https://x", 401, "unauthorized", None, io.BytesIO(b""))
        with mock.patch("backend.dict_client.urllib.request.urlopen", side_effect=error):
            with self.assertRaises(DictError) as ctx:
                self.client().query("apple", "zh")
        self.assertEqual(ctx.exception.code, "dict.token_invalid")

    def test_quota_exceeded(self):
        error = urllib.error.HTTPError("https://x", 429, "too many", None, io.BytesIO(b""))
        with mock.patch("backend.dict_client.urllib.request.urlopen", side_effect=error):
            with self.assertRaises(DictError) as ctx:
                self.client().query("apple", "zh")
        self.assertEqual(ctx.exception.code, "dict.quota_exceeded")

    def test_retries_server_error(self):
        error = urllib.error.HTTPError("https://x", 503, "unavailable", None, io.BytesIO(b""))
        response = FakeResponse({"results": []})
        with mock.patch("backend.dict_client.urllib.request.urlopen",
                        side_effect=[error, response]) as opened, \
                mock.patch("backend.dict_client.time.sleep") as slept:
            self.assertEqual(self.client().query("apple", "zh"), [])
        self.assertEqual(opened.call_count, 2)
        self.assertEqual(slept.call_args[0][0], 2)

    def test_retry_uses_increasing_delays(self):
        error = urllib.error.HTTPError("https://x", 503, "unavailable", None, io.BytesIO(b""))
        with mock.patch("backend.dict_client.urllib.request.urlopen", side_effect=error) as opened, \
                mock.patch("backend.dict_client.time.sleep") as slept:
            with self.assertRaises(DictError):
                self.client().query("apple", "zh")
        self.assertEqual(opened.call_count, 4)
        self.assertEqual([call.args[0] for call in slept.call_args_list], [2, 4, 8])

    def test_unavailable_after_retries(self):
        error = urllib.error.HTTPError("https://x", 503, "unavailable", None, io.BytesIO(b""))
        with mock.patch("backend.dict_client.urllib.request.urlopen", side_effect=error), \
                mock.patch("backend.dict_client.time.sleep"):
            with self.assertRaises(DictError) as ctx:
                self.client().query("apple", "zh")
        self.assertEqual(ctx.exception.code, "dict.unavailable")

    def test_dictionaries(self):
        payload = [
            {"id": 1, "lang_from": "en", "lang_to": "zh-Hans"},
            {"id": 2, "lang_from": "en", "lang_to": "fr"},
        ]
        with mock.patch("backend.dict_client.urllib.request.urlopen", return_value=FakeResponse(payload)):
            client = self.client()
            self.assertTrue(client.has_dictionary("zh"))
            self.assertFalse(client.has_dictionary("en"))

    def test_bad_base_url(self):
        with self.assertRaises(ValueError):
            DictClient("ftp://example.com", "x")


if __name__ == "__main__":
    unittest.main()
