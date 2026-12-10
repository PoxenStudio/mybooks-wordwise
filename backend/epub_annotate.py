import os
import re
import shutil
import zipfile
from dataclasses import dataclass
from html import escape, unescape
from urllib.parse import unquote

from . import text_match

XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
OPF_NS = "http://www.idpf.org/2007/opf"
NAMESPACES = {"opf": OPF_NS, "ops": EPUB_NS, "n": "urn:oasis:names:tc:opendocument:xmlns:container"}
NOISE_RE = re.compile(r"\xad|&shy;|&#xad;|&#173;|\ufeff|\u2060|&NoBreak;", re.IGNORECASE)
BODY_RE = re.compile(r"<body.{3,}?</body>", re.DOTALL)
TEXT_RE = re.compile(r">([^<]{2,})<")
STYLE = (
    "<style>body {line-height: 2;}"
    " ruby.wordwise * {text-decoration: none;}"
    " a.wordwise, ruby.wordwise a {text-decoration: none; color: inherit;}"
    "</style>"
)


class EpubError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class Occurrence:
    paragraph_start: int
    paragraph_end: int
    word_start: int
    word_end: int
    word: str
    lemma: str


def _read_opf(extract_dir: str):
    from lxml import etree

    container = os.path.join(extract_dir, "META-INF", "container.xml")
    if not os.path.isfile(container):
        raise EpubError("format.unsupported", "container.xml not found")
    root = etree.parse(container)
    node = root.find(".//n:rootfile", NAMESPACES)
    if node is None:
        raise EpubError("format.unsupported", "rootfile not found")
    href = node.get("full-path")
    opf_path = os.path.join(extract_dir, href)
    if not os.path.isfile(opf_path):
        raise EpubError("format.unsupported", "opf not found")
    return etree.parse(opf_path), opf_path


def _spine_files(opf_root, opf_path: str, extract_dir: str) -> list:
    result = []
    for itemref in opf_root.iterfind("opf:spine/opf:itemref", NAMESPACES):
        idref = itemref.get("idref")
        item = opf_root.find(f'opf:manifest/opf:item[@id="{idref}"]', NAMESPACES)
        if item is None:
            continue
        href = item.get("href") or ""
        href = unquote(href.split("#", 1)[0])
        path = os.path.normpath(os.path.join(os.path.dirname(opf_path), href))
        if os.path.isfile(path):
            result.append(path)
    return result


def _segments(text: str):
    for body in BODY_RE.finditer(text):
        for match in TEXT_RE.finditer(body.group(0)):
            start = body.start() + match.start() + 1
            raw = match.group(1)
            yield start, raw, unescape(raw)


def _detect_encoding(raw: bytes) -> str:
    header = raw[:256].decode("ascii", errors="ignore")
    match = re.search(r"<\?xml[^>]*encoding=[\"']([^\"']+)[\"']", header, re.IGNORECASE)
    return match.group(1) if match else "utf-8"


def _scan_file(path: str, index, max_difficulty: int, hits_by_file: dict,
               lemma_ids: dict, valid: set) -> None:
    with open(path, "rb") as stream:
        raw = stream.read()
    encoding = _detect_encoding(raw)
    text = NOISE_RE.sub("", raw.decode(encoding, errors="replace"))
    occurrences = []
    for segment_start, raw_segment, plain in _segments(text):
        for hit in text_match.match_text(plain, index, max_difficulty):
            if hit.lemma not in valid:
                continue
            occurrences.append(
                Occurrence(
                    paragraph_start=segment_start,
                    paragraph_end=segment_start + len(raw_segment),
                    word_start=hit.start,
                    word_end=hit.end,
                    word=hit.surface,
                    lemma=hit.lemma,
                )
            )
            lemma_ids.setdefault(hit.lemma, len(lemma_ids))
    if occurrences:
        hits_by_file[path] = (text, encoding, occurrences)


def _build_tag(occurrence: Occurrence, gloss, gloss_lang: str, href: str) -> str:
    number = None
    short_def = gloss.short_def if gloss else ""
    if gloss is not None:
        number = gloss.number
    if number is None:
        return escape(occurrence.word)
    ratio = 3.0 if gloss_lang == "zh" else 2.5
    word = escape(occurrence.word)
    if not short_def or len(short_def) / max(1, len(occurrence.word)) > ratio:
        return f'<a class="wordwise" epub:type="noteref" href="{href}#ww{number}">{word}</a>'
    return (
        f'<ruby class="wordwise"><a epub:type="noteref" href="{href}#ww{number}">'
        f'{word}</a><rp>(</rp><rt>{escape(short_def)}</rt><rp>)</rp></ruby>'
    )


def _rewrite_file(path: str, text: str, occurrences: list, glosses: dict,
                  gloss_lang: str, href: str, encoding: str) -> None:
    paragraphs = {}
    for occurrence in occurrences:
        paragraphs.setdefault((occurrence.paragraph_start, occurrence.paragraph_end), []).append(occurrence)

    result = text
    for (start, end) in sorted(paragraphs, reverse=True):
        plain = unescape(text[start:end])
        pieces = []
        last = 0
        for occurrence in sorted(paragraphs[(start, end)], key=lambda item: item.word_start):
            pieces.append(escape(plain[last:occurrence.word_start]))
            pieces.append(_build_tag(occurrence, glosses.get(occurrence.lemma), gloss_lang, href))
            last = occurrence.word_end
        pieces.append(escape(plain[last:]))
        result = result[:start] + "".join(pieces) + result[end:]

    if EPUB_NS not in result:
        result = re.sub(r"<html\b", '<html xmlns:epub="%s"' % EPUB_NS, result, count=1)
    result = result.replace("</head>", STYLE + "</head>", 1)
    with open(path, "w", encoding=encoding, errors="replace") as stream:
        stream.write(result)


def _write_footnotes(path: str, glosses: dict, gloss_lang: str) -> None:
    body = [
        '<html xmlns="%s" xmlns:epub="%s" lang="%s" xml:lang="%s">' % (XHTML_NS, EPUB_NS, gloss_lang, gloss_lang),
        '<head><title>Word Wise</title><meta charset="utf-8"/></head><body>',
    ]
    for lemma, gloss in sorted(glosses.items(), key=lambda item: item[1].number):
        body.append(f'<aside id="ww{gloss.number}" epub:type="footnote">')
        heading = f"<p><b>{escape(lemma)}</b>"
        if gloss.phonetic:
            heading += f" <span>{escape(gloss.phonetic)}</span>"
        body.append(heading + "</p>")
        for line in (gloss.full_def or gloss.short_def).splitlines():
            if line.strip():
                body.append(f"<p>{escape(line.strip())}</p>")
        body.append("</aside>")
    body.append("</body></html>")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("".join(body))


def _update_opf(opf_root, opf_path: str, word_wise_path: str) -> None:
    from lxml import etree

    href = os.path.relpath(word_wise_path, os.path.dirname(opf_path)).replace(os.sep, "/")
    manifest = opf_root.find("opf:manifest", NAMESPACES)
    if manifest is not None:
        item = etree.SubElement(manifest, f"{{{OPF_NS}}}item")
        item.set("href", href)
        item.set("id", "word_wise.xhtml")
        item.set("media-type", "application/xhtml+xml")
    spine = opf_root.find("opf:spine", NAMESPACES)
    if spine is not None:
        itemref = etree.SubElement(spine, f"{{{OPF_NS}}}itemref")
        itemref.set("idref", "word_wise.xhtml")
    with open(opf_path, "wb") as stream:
        stream.write(etree.tostring(opf_root, encoding="utf-8", xml_declaration=True))


def _zip_dir(source_dir: str, destination: str) -> None:
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        mimetype = os.path.join(source_dir, "mimetype")
        if os.path.isfile(mimetype):
            archive.write(mimetype, "mimetype", compress_type=zipfile.ZIP_STORED)
        for root, _dirs, files in os.walk(source_dir):
            for name in files:
                full = os.path.join(root, name)
                arcname = os.path.relpath(full, source_dir).replace(os.sep, "/")
                if arcname == "mimetype":
                    continue
                archive.write(full, arcname)


def annotate_epub(source: str, destination: str, extract_dir: str, index, glosses: dict,
                  gloss_lang: str, max_difficulty: int) -> dict:
    if os.path.isdir(extract_dir):
        shutil.rmtree(extract_dir)
    os.makedirs(extract_dir)
    try:
        with zipfile.ZipFile(source) as archive:
            archive.extractall(extract_dir)
        opf_root, opf_path = _read_opf(extract_dir)
        files = _spine_files(opf_root, opf_path, extract_dir)
        if not files:
            raise EpubError("format.unsupported", "no spine files")

        lemma_ids = {}
        hits_by_file = {}
        valid = set(glosses)
        for path in files:
            _scan_file(path, index, max_difficulty, hits_by_file, lemma_ids, valid)
        if not hits_by_file:
            raise EpubError("book.no_match", "no matched words")

        for lemma, number in lemma_ids.items():
            glosses[lemma].number = number

        word_wise_path = os.path.join(os.path.dirname(opf_path), "word_wise.xhtml")
        _write_footnotes(word_wise_path, {lemma: glosses[lemma] for lemma in lemma_ids}, gloss_lang)
        for path, (text, encoding, occurrences) in hits_by_file.items():
            href = os.path.relpath(word_wise_path, os.path.dirname(path)).replace(os.sep, "/")
            _rewrite_file(path, text, occurrences, glosses, gloss_lang, href, encoding)
        _update_opf(opf_root, opf_path, word_wise_path)
        _zip_dir(extract_dir, destination)
        return {
            "annotations": sum(len(items[2]) for items in hits_by_file.values()),
            "lemmas": len(lemma_ids),
        }
    finally:
        shutil.rmtree(extract_dir, ignore_errors=True)
