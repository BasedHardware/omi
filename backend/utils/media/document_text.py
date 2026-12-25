"""Plain text of a chat attachment, for documents the model provider takes no file part for.

Chat Completions accepts only PDF file parts, and a file stored with the provider cannot be
downloaded again, so the text is read once, at upload.
"""

import codecs
import io
import re
import struct
import zipfile
import zlib
from array import array
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from xml.parsers import expat

from charset_normalizer import from_bytes

# One attachment's share of the model context, and well under Firestore's 1 MiB row limit once encrypted.
MAX_TEXT_BYTES = 300_000
# All documents of one question together. The model refuses input over 922,000 tokens (measured on
# gpt-6-luna, 2026-12-25) and a token covers at least one byte, so this much text always fits and
# leaves over 300,000 tokens for the question, PDFs and images.
MAX_QUESTION_TEXT_BYTES = 600_000
# Bounded memory and time for one Office file. Past any of these, the text read so far is kept as a cut text.
MAX_OFFICE_XML_BYTES = 20_000_000
MAX_OFFICE_ELEMENTS = 1_000_000
MAX_OFFICE_PARTS = 2_000
MAX_XML_DEPTH = 20_000
MAX_XML_NAME_CHARS = 1_000_000
MAX_XML_TOKEN_BYTES = 1_000_000
MAX_SHARED_STRINGS = 200_000
MAX_SHARED_STRINGS_BYTES = 8_000_000
MAX_SHEETS = 10_000
MAX_STYLES = 70_000  # Excel itself allows fewer
MAX_ZIP_READ_BYTES = 1_000_000  # the list of entries is one read
CUT_NOTE = '\n[The rest of this file was left out because it is too long.]'

_WORD = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_DRAWING = 'http://schemas.openxmlformats.org/drawingml/2006/main}'
_SHEET = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_REL_ID = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
_BUILTIN_DATE_FORMATS = {*range(14, 23), *range(45, 48)}
_BROKEN_OFFICE_FILE = (
    zipfile.BadZipFile,
    zlib.error,
    expat.ExpatError,
    struct.error,
    EOFError,
    LookupError,
    ValueError,
    OverflowError,
    RuntimeError,  # a password-protected part
)


# Old Office and OpenDocument formats the upload accepts but this module has no reader for.
_NO_READER = frozenset('.doc .dot .odt .pot .ppa .pps .ppt .pwz .wiz .xla .xlb .xlc .xlm .xls .xlt .xlw'.split())


class UnreadableDocumentError(ValueError):
    """The file holds no text this module can read."""


def unreadable_reply(name: str) -> str:
    """What to tell the user about a document that gave no text."""
    if Path(name).suffix.lower() in _NO_READER:
        return "I can't read this type of file yet. Try a PDF or a plain text file."
    return "I couldn't find any text in this file. Try sending it as a PDF or a photo."


def read_document_text(path: Path) -> str:
    office = {'.docx': _read_word, '.pptx': _read_slides, '.xlsx': _read_workbook}.get(path.suffix.lower())
    if office:
        try:
            with _ZipSource(path) as source, zipfile.ZipFile(source) as archive:
                text = _office_text(office, archive)
        except _BROKEN_OFFICE_FILE:
            # Not chained: a parser error can quote a cell, and a traceback would log it.
            raise UnreadableDocumentError('not a readable Office file') from None
    else:
        text = _plain_text(path)
    if not text.strip():
        raise UnreadableDocumentError('no text in the file')
    return text


def share_question_text(texts: Dict[str, str]) -> Dict[str, str]:
    """Cut the documents of one question to a shared total; short ones leave their share to long ones."""
    encoded = {key: text.encode('utf-8', 'ignore') for key, text in texts.items()}
    shared = dict(texts)
    left = MAX_QUESTION_TEXT_BYTES
    for position, key in enumerate(sorted(encoded, key=lambda key: len(encoded[key]))):
        share = left // (len(encoded) - position)
        if len(encoded[key]) > share:
            shared[key] = encoded[key][:share].decode('utf-8', 'ignore') + CUT_NOTE
        left -= min(len(encoded[key]), share)
    return shared


def _plain_text(path: Path) -> str:
    with path.open('rb') as file:
        raw = file.read(MAX_TEXT_BYTES + 1)
    cut = len(raw) > MAX_TEXT_BYTES
    raw = raw[:MAX_TEXT_BYTES]
    encoding = 'utf-16' if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else 'utf-8-sig'
    try:
        # A cut can split the last character; only a whole file must end on one.
        text = codecs.getincrementaldecoder(encoding)().decode(raw, final=not cut)
    except UnicodeDecodeError:
        guess = None if b'\x00' in raw else from_bytes(raw).best()
        if guess is None:
            raise UnreadableDocumentError('not a text file') from None
        text = str(guess)
    if '\x00' in text:
        raise UnreadableDocumentError('not a text file')
    return text + CUT_NOTE if cut else text


class _Stop(Exception):
    """Enough was read: the text is full, or the file reached a limit."""


class _ZipSource(io.FileIO):
    """The uploaded file, for zipfile: one read stays small, and a damaged offset counts as a damaged zip."""

    def seek(self, offset: int, whence: int = 0) -> int:
        try:
            return super().seek(offset, whence)
        except OSError:
            raise zipfile.BadZipFile('an offset outside the file') from None

    def read(self, size: Optional[int] = -1) -> bytes:
        wanted = MAX_ZIP_READ_BYTES + 1 if size is None or size < 0 else min(size, MAX_ZIP_READ_BYTES + 1)
        data = super().read(wanted) or b''
        if len(data) > MAX_ZIP_READ_BYTES:
            raise ValueError('too many entries')
        return data


class _Text:
    """The text read so far, never more than MAX_TEXT_BYTES."""

    def __init__(self) -> None:
        self._data = bytearray()
        self._lines = 0

    @property
    def left(self) -> int:
        return MAX_TEXT_BYTES - len(self._data)

    def write(self, data: bytes) -> None:
        full = len(data) > self.left
        self._data += data[: self.left]
        if full:
            raise _Stop

    def line(self, data: bytes = b'') -> None:
        if self._lines:
            self.write(b'\n')
        self._lines += 1
        self.write(data)

    def value(self) -> str:
        return self._data.decode('utf-8', 'ignore')


class _Value:
    """The text of one element, kept up to a size."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._data = bytearray()

    def add(self, text: str) -> None:
        self._data += text.encode('utf-8', 'ignore')[: self._limit - len(self._data)]

    def take(self) -> bytes:
        data = bytes(self._data)
        self._data.clear()
        return data


def _office_text(office: Callable[['_Parts', _Text], None], archive: zipfile.ZipFile) -> str:
    text = _Text()
    parts = _Parts(archive)
    try:
        office(parts, text)
    except _Stop:
        parts.cut = True
    # A text of labels alone, such as sheet names, still tells the model what the file is.
    return text.value() + CUT_NOTE if parts.cut and text.value().strip() else text.value()


class _Handler:
    """Receives one part as a stream. Element and attribute names are 'namespace}name'."""

    def start(self, tag: str, attributes: Dict[str, str], parent: str) -> None:
        pass

    def text(self, data: str) -> None:
        pass

    def end(self, tag: str) -> None:
        pass


class _Parts:
    """The XML parts of an Office file, read as streams that share one budget and keep no tree."""

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self.cut = False
        self._archive = archive
        self._bytes = MAX_OFFICE_XML_BYTES
        self._elements = MAX_OFFICE_ELEMENTS
        self._parts = MAX_OFFICE_PARTS

    def names(self, pattern: str) -> List[str]:
        """Matching parts in numeric order (slide2 before slide10)."""
        found = [name for name in self._archive.namelist() if re.fullmatch(pattern, name)]
        return sorted(found, key=lambda name: int(re.sub(r'\D', '', name)))

    def has(self, name: str) -> bool:
        return name in self._archive.NameToInfo

    def read(self, name: str, handler: _Handler) -> None:
        """Stream one part into the handler; raises _Stop at a limit."""
        self._parts -= 1
        if self._parts < 0:
            raise _Stop
        entry = self._archive.getinfo(name)
        if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError('unexpected compression')  # Office writes no other
        open_tags: List[str] = []
        names: Dict[str, str] = {}
        parser = expat.ParserCreate(namespace_separator='}', intern=names)
        parser.buffer_text = True
        names_seen = 0
        names_left = MAX_XML_NAME_CHARS
        moved = False

        def count_names(*new: Optional[str]) -> None:
            nonlocal names_seen, names_left
            if len(names) > names_seen:
                names_seen = len(names)
                names_left -= sum(len(name or '') + 50 for name in new)
                if names_left < 0:
                    raise _Stop

        def start(tag: str, attributes: Dict[str, str]) -> None:
            nonlocal moved
            moved = True
            self._elements -= 1
            if self._elements < 0 or len(open_tags) >= MAX_XML_DEPTH:
                raise _Stop
            count_names(tag, *attributes)
            handler.start(tag, attributes, open_tags[-1] if open_tags else '')
            open_tags.append(tag)

        def end(tag: str) -> None:
            nonlocal moved
            moved = True
            open_tags.pop()
            handler.end(tag)

        def text(data: str) -> None:
            nonlocal moved
            moved = True
            handler.text(data)

        def refuse_dtd(*_: object) -> None:
            raise ValueError('unexpected DTD')

        parser.StartElementHandler = start
        parser.EndElementHandler = end
        parser.CharacterDataHandler = text
        parser.StartDoctypeDeclHandler = refuse_dtd
        parser.StartNamespaceDeclHandler = count_names

        waiting = 0
        with self._archive.open(entry) as stream:
            while chunk := stream.read(65_536):
                self._bytes -= len(chunk)
                if self._bytes < 0:
                    raise _Stop
                moved = False
                parser.Parse(chunk, False)
                waiting = 0 if moved else waiting + len(chunk)
                if waiting > MAX_XML_TOKEN_BYTES:
                    raise _Stop
            parser.Parse(b'', True)

    def read_table(self, name: str, handler: _Handler) -> bool:
        """Stream a part the text is looked up in. At a limit, keep what was read of it and return False."""
        try:
            self.read(name, handler)
        except _Stop:
            self.cut = True
            return False
        return True


class _Paragraphs(_Handler):
    """One line per paragraph. A paragraph inside another one is part of its line and then a line of its own."""

    def __init__(self, text: _Text, namespace: str, breaks: Dict[str, bytes]) -> None:
        self._text = text
        self._paragraph = namespace + 'p'
        self._run = namespace + 't'
        self._breaks = breaks
        self._in_run = False
        self._data = bytearray()
        # Where each paragraph of the outermost open one starts and ends in its data.
        self._starts = array('q')
        self._ends = array('q')
        self._open: List[int] = []

    def start(self, tag: str, attributes: Dict[str, str], parent: str) -> None:
        self._in_run = tag == self._run
        if tag == self._paragraph:
            self._open.append(len(self._starts))
            self._starts.append(len(self._data))
            self._ends.append(-1)
            self._stop_when_full()
        elif self._open and tag in self._breaks:
            self._data += self._breaks[tag]
            self._stop_when_full()

    def text(self, data: str) -> None:
        if self._in_run and self._open:
            self._data += data.encode('utf-8', 'ignore')
            self._stop_when_full()

    def end(self, tag: str) -> None:
        self._in_run = False
        if tag == self._paragraph:
            self._ends[self._open.pop()] = len(self._data)
            if not self._open:
                self.flush()

    def _stop_when_full(self) -> None:
        if len(self._data) + len(self._starts) > self._text.left:
            self.flush()
            raise _Stop

    def flush(self) -> None:
        """Write the open paragraphs, finished or not."""
        for start, end in zip(self._starts, self._ends):
            self._text.line(bytes(self._data[start : end if end >= 0 else None]))
        self._data.clear()
        del self._starts[:], self._ends[:]


def _read_paragraphs(parts: _Parts, name: str, handler: _Paragraphs) -> None:
    try:
        parts.read(name, handler)
    except _Stop:
        handler.flush()
        raise


def _read_word(parts: _Parts, text: _Text) -> None:
    breaks = {_WORD + 'tab': b'\t', _WORD + 'br': b'\n'}
    _read_paragraphs(parts, 'word/document.xml', _Paragraphs(text, _WORD, breaks))


def _read_slides(parts: _Parts, text: _Text) -> None:
    for number, name in enumerate(parts.names(r'ppt/slides/slide\d+\.xml'), 1):
        text.line(f'Slide {number}'.encode())
        _read_paragraphs(parts, name, _Paragraphs(text, _DRAWING, {}))


class _SharedStrings(_Handler):
    def __init__(self) -> None:
        self.strings: List[bytes] = []
        self._left = MAX_SHARED_STRINGS_BYTES
        self._value = _Value(MAX_TEXT_BYTES + 1)
        self._in_run = False

    def start(self, tag: str, attributes: Dict[str, str], parent: str) -> None:
        self._in_run = tag == _SHEET + 't'

    def text(self, data: str) -> None:
        if self._in_run:
            self._value.add(data)

    def end(self, tag: str) -> None:
        self._in_run = False
        if tag == _SHEET + 'si':
            value = self._value.take()
            self._left -= len(value)
            if self._left < 0 or len(self.strings) >= MAX_SHARED_STRINGS:
                raise _Stop
            self.strings.append(value)


class _Workbook(_Handler):
    def __init__(self) -> None:
        self.epoch = datetime(1899, 12, 30)
        self.sheets: List[Tuple[bytes, bytes]] = []

    def start(self, tag: str, attributes: Dict[str, str], parent: str) -> None:
        if tag == _SHEET + 'workbookPr' and attributes.get('date1904') in ('1', 'true'):
            self.epoch = datetime(1904, 1, 1)
        elif tag == _SHEET + 'sheet':
            if len(self.sheets) >= MAX_SHEETS:
                raise _Stop
            self.sheets.append((_kept(attributes, 'name'), _kept(attributes, _REL_ID)))


class _Relationships(_Handler):
    def __init__(self) -> None:
        self.targets: Dict[bytes, bytes] = {}

    def start(self, tag: str, attributes: Dict[str, str], parent: str) -> None:
        if parent:
            if len(self.targets) >= MAX_SHEETS:
                raise _Stop
            self.targets[_kept(attributes, 'Id')] = _kept(attributes, 'Target')


class _Styles(_Handler):
    """For each cell style, whether it shows a number as a date."""

    def __init__(self) -> None:
        self._custom: Dict[bytes, bool] = {}
        self._numbers: List[bytes] = []

    def start(self, tag: str, attributes: Dict[str, str], parent: str) -> None:
        if len(self._custom) + len(self._numbers) >= MAX_STYLES:
            raise _Stop
        if tag == _SHEET + 'numFmt':
            code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', '', attributes.get('formatCode', '')[:1024])
            self._custom[_kept(attributes, 'numFmtId')] = bool(re.search(r'[dmyh]', code, re.IGNORECASE))
        elif parent == _SHEET + 'cellXfs':
            self._numbers.append(_kept(attributes, 'numFmtId', '0'))

    def dates(self) -> List[bool]:
        return [self._custom.get(number, int(number) in _BUILTIN_DATE_FORMATS) for number in self._numbers]


class _Sheet(_Handler):
    def __init__(self, text: _Text, strings: List[bytes], strings_cut: bool, dates: List[bool], epoch: datetime):
        self._text = text
        self._strings = strings
        self._strings_cut = strings_cut
        self._dates = dates
        self._epoch = epoch
        self._columns = 0
        self._cell: Dict[str, str] = {}
        self._kind: Optional[str] = None
        self._source = ''  # the element that holds the value of the open cell
        self._in_source = False
        self._value = _Value(MAX_TEXT_BYTES + 1)

    def start(self, tag: str, attributes: Dict[str, str], parent: str) -> None:
        self._in_source = bool(self._source) and tag == self._source
        if tag == _SHEET + 'row':
            self._text.line()
            self._columns = 0
        elif tag == _SHEET + 'c':
            self._cell = attributes
            self._kind = attributes.get('t')
            self._source = _SHEET + ('t' if self._kind == 'inlineStr' else 'v')

    def text(self, data: str) -> None:
        if self._in_source:
            self._value.add(data)

    def end(self, tag: str) -> None:
        self._in_source = False
        if tag == _SHEET + 'c':
            # Empty cells are left out of the file; keep later values in their own column.
            column = max(_column(self._cell.get('r', '')), self._columns)
            self._text.write(b'\t' * (column - max(self._columns - 1, 0)))
            self._columns = column + 1
            self._text.write(self._cell_text(self._value.take()))
            self._source = ''

    def _cell_text(self, value: bytes) -> bytes:
        if self._kind == 'inlineStr':
            return value
        if self._kind == 's' and value:
            index = int(value)
            if self._strings_cut and index >= len(self._strings):
                raise _Stop
            return self._strings[index]
        if self._kind == 'b':
            return b'TRUE' if value == b'1' else b'FALSE'
        style = int(self._cell.get('s', '0'))
        if value and self._kind in (None, 'n') and style < len(self._dates) and self._dates[style]:
            moment = self._epoch + timedelta(seconds=round(float(value) * 86400))
            shown = moment.strftime('%H:%M:%S') if float(value) < 1 else moment.isoformat(sep=' ')
            return shown.replace(' 00:00:00', '').encode()
        return value


def _read_workbook(parts: _Parts, text: _Text) -> None:
    shared, styles, book, rels = _SharedStrings(), _Styles(), _Workbook(), _Relationships()
    parts.read_table('xl/workbook.xml', book)
    parts.read_table('xl/_rels/workbook.xml.rels', rels)
    if parts.has('xl/styles.xml'):
        parts.read_table('xl/styles.xml', styles)
    dates = styles.dates()
    has_strings = parts.has('xl/sharedStrings.xml')
    strings_cut = has_strings and not parts.read_table('xl/sharedStrings.xml', shared)
    for sheet_name, relation in book.sheets:
        target = rels.targets[relation].decode()
        name = target.lstrip('/') if target.startswith('/') else 'xl/' + target
        if '/worksheets/' not in name:
            continue  # a chart sheet has no cells
        text.line(b'Sheet ' + sheet_name)
        parts.read(name, _Sheet(text, shared.strings, strings_cut, dates, book.epoch))


def _kept(attributes: Dict[str, str], name: str, missing: str = '') -> bytes:
    """An attribute to look things up by."""
    return attributes.get(name, missing)[:1024].encode('utf-8', 'ignore')


def _column(reference: str) -> int:
    """Zero-based column of a cell reference such as AB12; 0 when there is none."""
    letters = re.match(r'[A-Z]{1,3}', reference)
    index = 0
    for letter in letters.group() if letters else '':
        index = index * 26 + ord(letter) - 64
    return max(index - 1, 0)
