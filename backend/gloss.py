import re
from dataclasses import dataclass

from . import settings

POS_RE = re.compile(
    r"^\s*(n|v|vt|vi|adj|adv|prep|pron|conj|num|art|int|aux|abbr)\.",
    re.IGNORECASE,
)
TAG_RE = re.compile(r"\[[^\]]*\]\s*")
CJK_RE = re.compile(r"[\u3400-\u9fff]")
SPLIT_RE = re.compile(r"[、，,；;]")


@dataclass
class Glossary:
    phonetic: str
    short_def: str
    full_def: str
    pos_type: int
    source_label: str = ""
    number: int = -1


def detect_pos_type(text: str) -> int:
    match = POS_RE.match(text or "")
    if not match:
        return settings.POS_TYPE_OTHER
    return settings.POS_TYPE_BY_PREFIX.get(match.group(1).lower(), settings.POS_TYPE_OTHER)


def clean_line(line: str) -> str:
    value = TAG_RE.sub("", (line or "").strip())
    value = value.replace("（", "(").replace("）", ")")
    return value.rstrip("。．.")


def strip_pos_prefix(line: str) -> str:
    return POS_RE.sub("", line, count=1).strip()


def _segments(line: str) -> list:
    body = strip_pos_prefix(clean_line(line))
    parts = [part.strip() for part in SPLIT_RE.split(body)]
    return [part for part in parts if part]


def _short_zh(lines: list) -> str:
    candidates = []
    first = []
    for line in lines:
        segments = _segments(line)
        if not segments:
            continue
        if not first:
            first = segments
        candidates.extend(segments)
    chosen = first[0] if first else ""
    if len(chosen) > 10 and candidates:
        chosen = min(candidates, key=len)
    return chosen


def _short_en(lines: list) -> str:
    first = _segments(lines[0]) if lines else []
    candidate = min(first, key=len) if first else ""
    if not candidate:
        return ""
    words = candidate.split()
    if len(words) > 5:
        candidate = " ".join(words[:5])
    return candidate


def build_glossary(result: dict, gloss_lang: str) -> Glossary:
    definition = result.get("definition") or ""
    lines = [line for line in definition.splitlines() if line.strip()]
    phonetic = (result.get("phonetic") or "").strip()
    source_label = (result.get("dictionary_name") or "").strip()
    pos_type = settings.POS_TYPE_OTHER
    for line in lines:
        if POS_RE.match(line):
            pos_type = detect_pos_type(line)
            break

    if gloss_lang == "zh":
        zh_lines = [clean_line(line) for line in lines if CJK_RE.search(line)]
        if not zh_lines:
            zh_lines = [clean_line(line) for line in lines]
        short_def = _short_zh(zh_lines)
        full_def = "\n".join(zh_lines)
    else:
        en_lines = [clean_line(line) for line in lines]
        short_def = _short_en(en_lines)
        full_def = "\n".join(en_lines)

    if not short_def:
        short_def = full_def[:10] if full_def else ""
    return Glossary(
        phonetic=phonetic,
        short_def=short_def,
        full_def=full_def,
        pos_type=pos_type,
        source_label=source_label,
    )
