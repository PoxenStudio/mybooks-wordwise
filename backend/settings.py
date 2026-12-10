import base64
import re
from urllib.parse import urlparse

TOOL_ID = "wordwise"

DEFAULT_DICT_BASE = "https://mybooks.top/dict"

# 默认 Token 以 Base64 存放，避免明文出现在公开仓库；可在工具设置里覆盖
_DEFAULT_TOKEN_B64 = "c2stOE9laHJzUmgyLXFCVlJxaFlQT1Y4a3VCaWxuSnlleE1QZkJrMllVNnp6UQ=="


def default_token() -> str:
    return base64.b64decode(_DEFAULT_TOKEN_B64).decode("utf-8")


DEFAULT_CONFIG = {
    "difficulty": 5,
    "gloss_lang": "zh",
    "target": "kindle",
    "dict_mode": "default",
    "dict_base": DEFAULT_DICT_BASE,
    "dict_token": default_token(),
    "import_to_library": True,
}

DICT_MODES = ("default", "custom")

DIFFICULTY_MIN = 1
DIFFICULTY_MAX = 5

GLOSS_LANGS = ("zh", "en")
GLOSS_TO_DICT_LANG = {"zh": "zh-Hans", "en": "en"}

TARGETS = ("kindle", "epub")
FORMAT_TARGETS = {"AZW3": "kindle", "EPUB": "epub"}

KLLD_BY_GLOSS = {
    "zh": "kll.en.zh.mybooks.klld",
    "en": "kll.en.en.mybooks.klld",
}

SIDECAR_DIR = "sdr"
MISSES_DB = "misses.db"
TASKS_DIR = "tasks"

KINDLE_DICT_NAME = "kll.en.zh.klld"
KINDLE_DICT_NAME_EN = "kll.en.en.klld"

# 常见词性前缀到 Kindle pos_types.id 的映射；写 klld 时使用
POS_TYPE_BY_PREFIX = {
    "n": 0,
    "noun": 0,
    "v": 1,
    "verb": 1,
    "adj": 2,
    "adjective": 2,
    "adv": 3,
    "adverb": 3,
    "prep": 8,
    "preposition": 8,
    "pron": 9,
    "pronoun": 9,
}
POS_TYPE_OTHER = 7

POS_TYPES = [
    (0, "noun"),
    (1, "verb"),
    (2, "adjective"),
    (3, "adverb"),
    (4, "article"),
    (5, "number"),
    (6, "conjunction"),
    (7, "other"),
    (8, "preposition"),
    (9, "pronoun"),
    (10, "particle"),
    (11, "punctuation"),
]


def normalize_base_url(value: str) -> str:
    url = (value or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("invalid dict base url")
    if parsed.query or parsed.fragment:
        raise ValueError("dict base url must not contain query or fragment")
    return url


def is_valid_base_url(value: str) -> bool:
    try:
        normalize_base_url(value)
        return True
    except ValueError:
        return False


def mask_token(token: str) -> str:
    token = token or ""
    if not token:
        return ""
    if len(token) <= 4:
        return "****"
    return "****" + token[-4:]


def normalize_config(raw: dict) -> dict:
    config = dict(DEFAULT_CONFIG)
    if not isinstance(raw, dict):
        return config
    try:
        difficulty = int(raw.get("difficulty", config["difficulty"]))
    except (TypeError, ValueError):
        difficulty = config["difficulty"]
    config["difficulty"] = min(DIFFICULTY_MAX, max(DIFFICULTY_MIN, difficulty))
    gloss_lang = str(raw.get("gloss_lang", config["gloss_lang"]))
    config["gloss_lang"] = gloss_lang if gloss_lang in GLOSS_LANGS else "zh"
    target = str(raw.get("target", config["target"]))
    config["target"] = target if target in TARGETS else "kindle"
    dict_base = raw.get("dict_base") or config["dict_base"]
    config["dict_base"] = dict_base if is_valid_base_url(str(dict_base)) else DEFAULT_DICT_BASE
    token = raw.get("dict_token")
    config["dict_token"] = token.strip() if isinstance(token, str) and token.strip() else config["dict_token"]
    config["dict_mode"] = _dict_mode(raw)
    config["import_to_library"] = raw.get("import_to_library", True) is not False
    return config


def _dict_mode(raw: dict) -> str:
    mode = str(raw.get("dict_mode") or "")
    if mode in DICT_MODES:
        return mode
    base = raw.get("dict_base")
    if isinstance(base, str) and base.strip():
        try:
            if normalize_base_url(base) != DEFAULT_DICT_BASE:
                return "custom"
        except ValueError:
            pass
    token = raw.get("dict_token")
    if isinstance(token, str) and token.strip() and token.strip() != default_token():
        return "custom"
    return "default"


def resolve_dict(config: dict) -> tuple:
    if (config or {}).get("dict_mode") == "custom":
        return (
            config.get("dict_base") or DEFAULT_DICT_BASE,
            config.get("dict_token") or default_token(),
        )
    return DEFAULT_DICT_BASE, default_token()


def is_english_language(code: str) -> bool:
    value = (code or "").strip().lower()
    return value in ("en", "eng", "en-us", "en-gb", "en_us", "en_gb")


def safe_name(name: str) -> str:
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    base = re.sub(r"[\x00-\x1f]", "", base)
    return base
