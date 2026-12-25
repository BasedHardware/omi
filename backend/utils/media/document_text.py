"""Plain text of a chat attachment, for documents the model provider takes no file part for.

Chat Completions accepts only PDF file parts, and a file stored with the provider cannot be
downloaded again, so the text is read once, at upload.
"""

import codecs
import re
import zipfile
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Iterator, List, Optional
from xml.etree import ElementTree

from charset_normalizer import from_bytes

# One attachment's share of the model context, and well under Firestore's 1 MiB row limit once encrypted.
MAX_TEXT_BYTES = 300_000
# All documents of one question together. The model refuses input over 922,000 tokens (measured on
# gpt-6-luna, 2026-12-25) and a token covers at least one byte, so this much text always fits and
# leaves over 300,000 tokens for the question, PDFs and images.
MAX_QUESTION_TEXT_BYTES = 600_000
MAX_OFFICE_XML_BYTES = 20_000_000
CUT_NOTE = '\n[The rest of this file was left out because it is too long.]'

_WORD = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_DRAWING = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
_SHEET = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_REL_ID = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
_BUILTIN_DATE_FORMATS = {*range(14, 23), *range(45, 48)}
_BROKEN_OFFICE_FILE = (
    zipfile.BadZipFile,
    zlib.error,
    ElementTree.ParseError,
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
    office = {'.docx': _word_lines, '.pptx': _slide_lines, '.xlsx': _sheet_lines}.get(path.suffix.lower())
    if office:
        try:
            with zipfile.ZipFile(path) as archive:
                text = _join(office(_Parts(archive)))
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


def _join(lines: Iterator[str]) -> str:
    kept: List[str] = []
    left = MAX_TEXT_BYTES
    for line in lines:
        data = line.encode('utf-8', 'ignore')
        kept.append(data[:left].decode('utf-8', 'ignore'))
        left -= len(data) + 1
        if left < 0:
            return '\n'.join(kept) + CUT_NOTE
    return '\n'.join(kept)


class _Parts:
    """The XML parts of an Office file, bounded in total unpacked size."""

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self._archive = archive
        self._left = MAX_OFFICE_XML_BYTES

    def names(self, pattern: str) -> List[str]:
        """Matching parts in numeric order (slide2 before slide10)."""
        found = [name for name in self._archive.namelist() if re.fullmatch(pattern, name)]
        return sorted(found, key=lambda name: int(re.sub(r'\D', '', name)))

    def xml(self, name: str) -> ElementTree.Element:
        self._left -= self._archive.getinfo(name).file_size
        if self._left < 0:
            raise ValueError('Office file too large')
        data = self._archive.read(name)
        if b'<!DOCTYPE' in data:
            raise ValueError('unexpected DTD')
        return ElementTree.fromstring(data)

    def optional_xml(self, name: str) -> Optional[ElementTree.Element]:
        return self.xml(name) if name in self._archive.namelist() else None


def _word_lines(parts: _Parts) -> Iterator[str]:
    breaks = {_WORD + 'tab': '\t', _WORD + 'br': '\n'}
    for paragraph in parts.xml('word/document.xml').iter(_WORD + 'p'):
        yield ''.join(
            (node.text or '') if node.tag == _WORD + 't' else breaks.get(node.tag, '') for node in paragraph.iter()
        )


def _slide_lines(parts: _Parts) -> Iterator[str]:
    for number, name in enumerate(parts.names(r'ppt/slides/slide\d+\.xml'), 1):
        yield f'Slide {number}'
        for paragraph in parts.xml(name).iter(_DRAWING + 'p'):
            yield ''.join(node.text or '' for node in paragraph.iter(_DRAWING + 't'))


def _sheet_lines(parts: _Parts) -> Iterator[str]:
    strings_xml = parts.optional_xml('xl/sharedStrings.xml')
    strings = [_run_text(item) for item in strings_xml] if strings_xml is not None else []
    book = parts.xml('xl/workbook.xml')
    epoch = datetime(1899, 12, 30)
    properties = book.find(_SHEET + 'workbookPr')
    if properties is not None and properties.get('date1904') in ('1', 'true'):
        epoch = datetime(1904, 1, 1)
    dates = _date_styles(parts.optional_xml('xl/styles.xml'))
    targets = {rel.get('Id'): rel.get('Target', '') for rel in parts.xml('xl/_rels/workbook.xml.rels')}
    for sheet in book.iter(_SHEET + 'sheet'):
        target = targets[sheet.get(_REL_ID)]
        name = target.lstrip('/') if target.startswith('/') else 'xl/' + target
        if '/worksheets/' not in name:
            continue  # a chart sheet has no cells
        yield f"Sheet {sheet.get('name')}"
        for row in parts.xml(name).iter(_SHEET + 'row'):
            cells: List[str] = []
            for cell in row.iter(_SHEET + 'c'):
                # Empty cells are left out of the file; keep later values in their own column.
                column = _column(cell.get('r', ''))
                cells.extend([''] * (column - len(cells)))
                cells.append(_cell_text(cell, strings, dates, epoch))
            yield '\t'.join(cells)


def _run_text(item: ElementTree.Element) -> str:
    return ''.join(node.text or '' for node in item.iter(_SHEET + 't'))


def _column(reference: str) -> int:
    """Zero-based column of a cell reference such as AB12; 0 when there is none."""
    index = 0
    for letter in reference.rstrip('0123456789')[:3]:
        index = index * 26 + ord(letter) - 64
    return max(index - 1, 0)


def _date_styles(styles: Optional[ElementTree.Element]) -> List[bool]:
    """For each cell style, whether it shows a number as a date."""
    if styles is None:
        return []
    custom = {}
    for number_format in styles.iter(_SHEET + 'numFmt'):
        code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', '', number_format.get('formatCode', ''))
        custom[number_format.get('numFmtId')] = bool(re.search(r'[dmyh]', code, re.IGNORECASE))
    formats = styles.find(_SHEET + 'cellXfs')
    ids = [xf.get('numFmtId', '0') for xf in formats] if formats is not None else []
    return [custom.get(number, int(number) in _BUILTIN_DATE_FORMATS) for number in ids]


def _cell_text(cell: ElementTree.Element, strings: List[str], dates: List[bool], epoch: datetime) -> str:
    kind = cell.get('t')
    if kind == 'inlineStr':
        return _run_text(cell)
    value = cell.findtext(_SHEET + 'v') or ''
    if kind == 's' and value:
        return strings[int(value)]
    if kind == 'b':
        return 'TRUE' if value == '1' else 'FALSE'
    style = int(cell.get('s', '0'))
    if value and kind in (None, 'n') and style < len(dates) and dates[style]:
        moment = epoch + timedelta(seconds=round(float(value) * 86400))
        return moment.strftime('%H:%M:%S') if float(value) < 1 else moment.isoformat(sep=' ').replace(' 00:00:00', '')
    return value
