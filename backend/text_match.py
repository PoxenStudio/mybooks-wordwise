import re
from dataclasses import dataclass
from html import unescape

WORD_RE = re.compile(r"[A-Za-z]+(?:['\u2019][A-Za-z]+)*")


@dataclass
class Token:
    start: int
    end: int
    word: str


@dataclass
class Hit:
    start: int
    end: int
    surface: str
    lemma: str
    difficulty: int


def normalize_word(word: str) -> str:
    return word.lower().replace("\u2019", "'")


def tokenize(text: str) -> list:
    return [Token(m.start(), m.end(), m.group(0)) for m in WORD_RE.finditer(text)]


def _candidate(tokens: list, start: int, count: int, text: str):
    first = tokens[start]
    last = tokens[start + count - 1]
    for index in range(start + 1, start + count):
        previous = tokens[index - 1]
        current = tokens[index]
        if text[previous.end:current.start] != " ":
            return None
    surface = text[first.start:last.end]
    return normalize_word(surface), surface


def match_text(text: str, index, max_difficulty: int) -> list:
    tokens = tokenize(text)
    if not tokens:
        return []
    limit = index.max_phrase_words
    hits = []
    position = 0
    while position < len(tokens):
        best = None
        max_count = min(limit, len(tokens) - position)
        for count in range(max_count, 0, -1):
            candidate = _candidate(tokens, position, count, text)
            if candidate is None:
                continue
            form, surface = candidate
            resolved = index.resolve(form)
            if resolved is None:
                continue
            lemma, difficulty, _pos = resolved
            if difficulty is None or difficulty > max_difficulty:
                continue
            first = tokens[position]
            last = tokens[position + count - 1]
            best = Hit(first.start, last.end, surface, lemma, int(difficulty))
            break
        if best is not None:
            hits.append(best)
            position += len(tokenize(best.surface))
        else:
            position += 1
    return hits


def match_text_segments(segments, index, max_difficulty: int) -> list:
    """segments: 可迭代的 (offset, text)，返回 (offset, [Hit]) 列表。"""
    results = []
    for offset, text in segments:
        plain = unescape(text)
        hits = match_text(plain, index, max_difficulty)
        results.append((offset, plain, hits))
    return results
