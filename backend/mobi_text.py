import random
import re
import string
from dataclasses import dataclass
from html import escape, unescape

BODY_RE = re.compile(rb"<body.{3,}?</body>", re.DOTALL)
TEXT_RE = re.compile(rb">[^<]{2,}<")
NOISE_RE = re.compile(r"\ufeff|\u2060")
ASIN_RE = re.compile(r"B[0-9A-Z]{9}")
ENGLISH_LOCALE = (9).to_bytes(2, "big")


class BookTextError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class MobiBook:
    html: bytes
    codec: str
    acr: str
    revision: str
    asin: str


def random_asin() -> str:
    return "BB" + "".join(random.choices(string.ascii_uppercase + string.digits, k=8))


def is_valid_asin(asin: str) -> bool:
    return bool(asin and ASIN_RE.fullmatch(asin))


def get_mobi_revision(stream) -> str:
    stream.seek(78)
    stream.seek(int.from_bytes(stream.read(4), "big") + 32)
    return stream.read(4).hex()


def extract_mobi(book_path: str) -> bytes:
    from calibre.ebooks.mobi.reader.mobi6 import MobiReader
    from calibre.ebooks.mobi.reader.mobi8 import Mobi8Reader

    with open(book_path, "rb") as stream:
        reader = MobiReader(stream)
        if reader.kf8_type == "joint":
            raise BookTextError("format.unsupported", "joint MOBI is not supported")
        try:
            reader.check_for_drm()
        except Exception as err:
            raise BookTextError("book.drm", str(err)) from err
        reader.extract_text()
        html = reader.mobi_html
        if reader.kf8_type == "standalone":
            reader8 = Mobi8Reader(reader, reader.log)
            reader8.kf8_sections = reader.sections
            reader8.read_indices()
            reader8.build_parts()
            html = b"".join(reader8.parts)
        return html


def prepare_azw3(book_path: str, title: str, authors: list) -> MobiBook:
    from calibre.ebooks.metadata.book.base import Metadata
    from calibre.ebooks.metadata.mobi import MetadataUpdater

    with open(book_path, "r+b") as stream:
        acr = stream.read(32).rstrip(b"\x00").decode("utf-8", errors="replace")
        revision = get_mobi_revision(stream)
        stream.seek(0)
        updater = MetadataUpdater(stream)
        codec = updater.codec or "utf-8"
        asin_bytes = updater.original_exth_records.get(113) or updater.original_exth_records.get(504)
        book_asin = asin_bytes.decode(codec) if asin_bytes is not None else ""
        asin = book_asin if is_valid_asin(book_asin) else random_asin()
        locale = updater.record0[0x5C:0x60]
        update_lang = locale[2:] != ENGLISH_LOCALE
        if asin != book_asin or update_lang:
            metadata = Metadata(title or "", authors or ["Unknown"])
            metadata.set_identifier("mobi-asin", asin)
            metadata.language = "eng"
            if update_lang:
                updater.record0[0x5C:0x60] = (9).to_bytes(4, "big")
            updater.update(metadata, asin=asin)

    return MobiBook(
        html=extract_mobi(book_path),
        codec=codec,
        acr=acr,
        revision=revision,
        asin=asin,
    )


def iter_segments(html: bytes, codec: str):
    for body in BODY_RE.finditer(html):
        for match in TEXT_RE.finditer(body.group(0)):
            raw = match.group(0)[1:-1].decode(codec, errors="replace")
            raw = NOISE_RE.sub(" ", raw)
            yield body.start() + match.start() + 1, raw, unescape(raw)


def index_in_escaped_text(token: str, escaped_text: str, start_offset: int):
    if token not in escaped_text[start_offset:]:
        token = escape(token, False).encode("ascii", "xmlcharrefreplace").decode()
    if token not in escaped_text[start_offset:]:
        return None
    token_start = escaped_text.index(token, start_offset)
    return token_start, token_start + len(token)


def locate_hit(segment_start: int, escaped_text: str, hit, codec: str):
    result = index_in_escaped_text(hit.surface, escaped_text, hit.start)
    if result is None:
        return None
    token_start, token_end = result
    start = segment_start + len(escaped_text[:token_start].encode(codec))
    if " " in hit.surface:
        end = start + len(escaped_text[token_start:token_end].encode(codec))
    else:
        end = None
    return start, end
