import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from . import settings


class DictError(Exception):
    def __init__(self, code: str, message: str, status: int = 0):
        super().__init__(message)
        self.code = code
        self.status = status


RETRY_DELAYS = (2, 4, 8)


class DictClient:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0):
        self.base_url = settings.normalize_base_url(base_url)
        self.token = (token or "").strip()
        self.timeout = timeout

    def _url(self, path: str, params: dict = None) -> str:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return url

    def _request(self, url: str) -> dict:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        last_error = None
        for attempt in range(len(RETRY_DELAYS) + 1):
            request = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = response.read()
                    return json.loads(raw.decode("utf-8") or "{}")
            except urllib.error.HTTPError as err:
                code = err.code
                if code in (401, 403):
                    raise DictError("dict.token_invalid", "token invalid", code) from err
                if code == 404:
                    raise DictError("dict.bad_address", "dict service not found", code) from err
                if code == 429:
                    raise DictError("dict.quota_exceeded", "quota exceeded", code) from err
                if code >= 500:
                    last_error = err
                else:
                    raise DictError("dict.unavailable", f"http {code}", code) from err
            except (urllib.error.URLError, socket.timeout, TimeoutError, ValueError) as err:
                last_error = err
            if attempt < len(RETRY_DELAYS):
                time.sleep(RETRY_DELAYS[attempt])
        raise DictError("dict.unavailable", str(last_error or "dict unavailable"))

    def list_dictionaries(self) -> list:
        data = self._request(self._url("/api/v1/dictionaries"))
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in ("results", "dictionaries", "items"):
                value = data.get(key)
                if isinstance(value, list):
                    return value
        return []

    def has_dictionary(self, gloss_lang: str) -> bool:
        target = settings.GLOSS_TO_DICT_LANG.get(gloss_lang)
        if not target:
            return False
        for item in self.list_dictionaries():
            if not isinstance(item, dict):
                continue
            if item.get("lang_from") == "en" and item.get("lang_to") == target:
                return True
        return False

    def query(self, word: str, gloss_lang: str) -> list:
        target = settings.GLOSS_TO_DICT_LANG.get(gloss_lang)
        if not target:
            return []
        data = self._request(
            self._url(
                "/api/v1/query",
                {"word": word, "from": "en", "to": target, "full_style": "false"},
            )
        )
        results = data.get("results") if isinstance(data, dict) else None
        return results if isinstance(results, list) else []
