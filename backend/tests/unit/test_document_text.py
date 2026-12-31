"""Text of chat attachments the provider takes no file part for."""

import traceback
import tracemalloc
import zipfile

import pytest

from utils.media import document_text
from utils.media.document_text import CUT_NOTE, UnreadableDocumentError, read_document_text, share_question_text

MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


WORD = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
DRAWING = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
ONE_SHEET = {
    'xl/workbook.xml': f'<workbook {MAIN} {REL}><sheets><sheet name="S" r:id="r1"/></sheets></workbook>',
    'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Id="r1" Target="worksheets/s.xml"/></Relationships>',
}


def _word_parts(body):
    return {'word/document.xml': f'<w:document {WORD}>{body}</w:document>'}


def _slide_parts(body):
    return {'ppt/slides/slide1.xml': f'<s {DRAWING}>{body}</s>'}


def _sheet_parts(rows, **other):
    parts = {**ONE_SHEET, 'xl/worksheets/s.xml': f'<worksheet {MAIN}><sheetData>{rows}</sheetData></worksheet>'}
    names = {'strings': ('xl/sharedStrings.xml', 'sst'), 'styles': ('xl/styles.xml', 'styleSheet')}
    for key, body in other.items():
        name, root = names[key]
        parts[name] = f'<{root} {MAIN}>{body}</{root}>'
    return parts


def _office(path, parts):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, xml in parts.items():
            archive.writestr(name, xml)
    return path


def _file(path, data):
    path.write_bytes(data)
    return path


@pytest.mark.parametrize(
    'data',
    [
        'Кодовое слово мандарин'.encode('utf-8'),
        'Кодовое слово мандарин'.encode('utf-8-sig'),
        'Кодовое слово мандарин'.encode('utf-16'),
        'Кодовое слово мандарин'.encode('cp1251'),
    ],
)
def test_text_in_common_encodings(tmp_path, data):
    assert read_document_text(_file(tmp_path / 'note.txt', data)) == 'Кодовое слово мандарин'


def test_long_text_is_cut_between_characters_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(document_text, 'MAX_TEXT_BYTES', 5)

    assert read_document_text(_file(tmp_path / 'long.txt', 'яяяя'.encode())) == 'яя' + CUT_NOTE


def test_word_paragraphs(tmp_path):
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:r><w:t>The code </w:t></w:r><w:r><w:t>word</w:t><w:tab/><w:t>is</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>tangerine</w:t><w:delText>lemon</w:delText></w:r></w:p></w:body></w:document>'
    )

    assert (
        read_document_text(_office(tmp_path / 'a.docx', {'word/document.xml': xml})) == 'The code word\tis\ntangerine'
    )


def test_slides_in_order(tmp_path):
    def slide(text):
        return f'<s xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:t>{text}</a:t></a:p></s>'

    parts = {f'ppt/slides/slide{n}.xml': slide(f'page {n}') for n in (10, 2)}

    assert read_document_text(_office(tmp_path / 'a.pptx', parts)) == 'Slide 1\npage 2\nSlide 2\npage 10'


def test_sheet_keeps_columns_and_shows_dates_as_dates(tmp_path):
    parts = {
        'xl/workbook.xml': f'<workbook {MAIN} {REL}><sheets><sheet name="Plan" r:id="r1"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>',
        'xl/sharedStrings.xml': f'<sst {MAIN}><si><r><t>tange</t></r><r><t>rine</t></r></si></sst>',
        'xl/styles.xml': f'<styleSheet {MAIN}><numFmts><numFmt numFmtId="170" formatCode="dd/mm/yy"/>'
        '<numFmt numFmtId="171" formatCode="0.0 &quot;days&quot;"/></numFmts>'
        '<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="170"/><xf numFmtId="171"/></cellXfs></styleSheet>',
        'xl/worksheets/sheet1.xml': f'<worksheet {MAIN}><sheetData>'
        '<row><c r="A1" t="s"><v>0</v></c><c r="D1" t="b"><v>1</v></c></row>'
        '<row><c r="A2" s="1"><v>46381</v></c><c r="B2" s="2"><v>46381.5</v></c><c r="C2" s="3"><v>46381</v></c></row>'
        '</sheetData></worksheet>',
    }

    assert read_document_text(_office(tmp_path / 'a.xlsx', parts)) == (
        'Sheet Plan\ntangerine\t\t\tTRUE\n2026-12-25\t2026-12-25 12:00:00\t46381'
    )


def test_unreadable_files(tmp_path, monkeypatch):
    bomb = _office(tmp_path / 'bomb.docx', {'word/document.xml': '<a>' + ' ' * 2000 + '</a>'})
    dtd = _office(tmp_path / 'dtd.docx', {'word/document.xml': '<!DOCTYPE a><a/>'})
    monkeypatch.setattr(document_text, 'MAX_OFFICE_XML_BYTES', 1000)

    for path in (
        bomb,
        dtd,
        _file(tmp_path / 'old.doc', b'\xd0\xcf\x11\xe0\x00\x00'),
        _file(tmp_path / 'e.txt', b' \n'),
    ):
        with pytest.raises(UnreadableDocumentError):
            read_document_text(path)


def test_the_documents_of_one_question_share_one_total():
    long = 'я' * 200_000  # 400,000 bytes
    texts = {'long-1': long, 'short': 'the code word is tangerine', 'long-2': long, 'long-3': long}

    shared = share_question_text(texts)

    sizes = {key: len(text.removesuffix(CUT_NOTE).encode()) for key, text in shared.items()}
    assert sum(sizes.values()) <= document_text.MAX_QUESTION_TEXT_BYTES
    assert shared['short'] == texts['short']
    # What the short one leaves over goes to the long ones, and each is told it was cut.
    assert all(shared[key].endswith(CUT_NOTE) and sizes[key] > 199_000 for key in ('long-1', 'long-2', 'long-3'))
    assert list(shared) == list(texts)


def test_documents_within_the_total_are_left_whole():
    texts = {'a': 'x' * 300_000, 'b': 'y' * 300_000}

    assert share_question_text(texts) == texts


def test_a_broken_sheet_does_not_put_its_cells_in_the_error(tmp_path):
    book = f'<workbook {MAIN} {REL}><sheets><sheet name="S" r:id="r1"/></sheets></workbook>'
    path = _office(
        tmp_path / 'broken.xlsx',
        {
            'xl/workbook.xml': book,
            'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Id="r1" Target="worksheets/s.xml"/></Relationships>',
            'xl/worksheets/s.xml': f'<worksheet {MAIN}><row><c r="A1" t="s"><v>tangerine</v></c></row></worksheet>',
        },
    )

    with pytest.raises(UnreadableDocumentError) as error:
        read_document_text(path)

    assert 'tangerine' not in ''.join(traceback.format_exception(error.value))


def _peak_memory(path):
    """Peak bytes while reading, the XML parser's own included, and the text or None for the plain reply."""
    tracemalloc.start()
    try:
        try:
            text = read_document_text(path)
        except UnreadableDocumentError:
            text = None
        return tracemalloc.get_traced_memory()[1], text
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize(
    'name, parts, expected',
    [
        ('a.docx', _word_parts, None),
        ('a.pptx', _slide_parts, 'Slide 1' + CUT_NOTE),
        ('a.xlsx', _sheet_parts, 'Sheet S' + CUT_NOTE),
        ('strings.xlsx', lambda body: _sheet_parts('', strings=body), 'Sheet S' + CUT_NOTE),
        ('styles.xlsx', lambda body: _sheet_parts('', styles=body), 'Sheet S' + CUT_NOTE),
    ],
    ids=['word', 'slides', 'sheet', 'shared strings', 'styles'],
)
def test_a_large_office_file_is_read_in_bounded_memory(tmp_path, monkeypatch, name, parts, expected):
    size = document_text.MAX_OFFICE_XML_BYTES if name == 'a.docx' else 2_000_000
    monkeypatch.setattr(document_text, 'MAX_OFFICE_ELEMENTS', 20_000)  # tracing makes a full-length run slow
    peak, text = _peak_memory(_office(tmp_path / name, parts('<b/>' * (size // 4 - 1_000))))

    assert text == expected
    assert peak < 5_000_000


@pytest.mark.parametrize('encoding', ['utf-8', 'utf-16'])
@pytest.mark.parametrize(
    'name, parts',
    [
        ('a.docx', _word_parts('<w:p><w:t>tangerine</w:t></w:p>')),
        ('a.pptx', _slide_parts('<a:p><a:t>tangerine</a:t></a:p>')),
        ('a.xlsx', _sheet_parts('<row><c><v>1</v></c></row>', strings='', styles='')),
    ],
)
def test_a_dtd_is_refused_in_every_part_and_encoding(tmp_path, name, parts, encoding):
    encoded = {
        part: f'<?xml version="1.0" encoding="{encoding}"?>{xml}'.encode(encoding) for part, xml in parts.items()
    }
    assert read_document_text(_office(tmp_path / name, encoded))

    for part, xml in parts.items():
        with_dtd = f'<?xml version="1.0" encoding="{encoding}"?><!DOCTYPE a [<!ENTITY e "x">]>{xml}'.encode(encoding)
        with pytest.raises(UnreadableDocumentError):
            read_document_text(_office(tmp_path / name, {**encoded, part: with_dtd}))


@pytest.mark.parametrize(
    'limit, value, body',
    [
        ('MAX_OFFICE_XML_BYTES', 100_000, ' ' * 200_000),
        ('MAX_OFFICE_ELEMENTS', 10, '<b/>' * 20),
        ('MAX_XML_DEPTH', 10, '<b>' * 20 + '</b>' * 20),
        ('MAX_XML_NAME_CHARS', 1_000, ''.join(f'<b{n}/>' for n in range(50))),
        ('MAX_XML_NAME_CHARS', 1_000, '<b ' + ' '.join(f'a{n}=""' for n in range(50)) + '/>'),
        ('MAX_XML_NAME_CHARS', 1_000, '<b ' + ' '.join(f'xmlns:a{n}="u"' for n in range(50)) + '/>'),
        ('MAX_XML_TOKEN_BYTES', 60_000, f'<b a="{"x" * 300_000}"/>'),
        ('MAX_XML_TOKEN_BYTES', 60_000, f'<!--{"x" * 300_000}-->'),
    ],
    ids=['size', 'elements', 'depth', 'tag names', 'attribute names', 'prefixes', 'long attribute', 'long comment'],
)
def test_past_a_limit_the_text_read_so_far_is_kept(tmp_path, monkeypatch, limit, value, body):
    first, last = '<w:p><w:t>tangerine</w:t></w:p>', '<w:p><w:t>lemon</w:t></w:p>'
    whole = _office(tmp_path / 'a.docx', _word_parts(first + body + last))
    without_text = _office(tmp_path / 'b.docx', _word_parts(body + last))
    assert read_document_text(whole) == 'tangerine\nlemon'
    monkeypatch.setattr(document_text, limit, value)

    assert read_document_text(whole) == 'tangerine' + CUT_NOTE
    with pytest.raises(UnreadableDocumentError):
        read_document_text(without_text)


def test_too_many_slides(tmp_path, monkeypatch):
    slide = _slide_parts('<a:p><a:t>page</a:t></a:p>')['ppt/slides/slide1.xml']
    path = _office(tmp_path / 'a.pptx', {f'ppt/slides/slide{n}.xml': slide for n in range(1, 5)})
    monkeypatch.setattr(document_text, 'MAX_OFFICE_PARTS', 2)

    assert read_document_text(path) == 'Slide 1\npage\nSlide 2\npage\nSlide 3' + CUT_NOTE


def test_too_many_zip_entries(tmp_path, monkeypatch):
    path = _office(tmp_path / 'a.docx', {**_word_parts('<w:p><w:t>x</w:t></w:p>'), **{f'{n}': '' for n in range(300)}})
    assert read_document_text(path) == 'x'
    monkeypatch.setattr(document_text, 'MAX_ZIP_READ_BYTES', 5_000)

    with pytest.raises(UnreadableDocumentError):
        read_document_text(path)


@pytest.mark.parametrize('limit, value', [('MAX_SHARED_STRINGS', 2), ('MAX_SHARED_STRINGS_BYTES', 10)])
def test_a_sheet_is_read_up_to_the_first_string_that_was_left_out(tmp_path, monkeypatch, limit, value):
    strings = ''.join(f'<si><t>{text}</t></si>' for text in ('apple', 'pear', 'tangerine'))
    rows = ''.join(f'<row><c t="s"><v>{n}</v></c><c><v>7</v></c></row>' for n in (1, 0, 2, 1))
    path = _office(tmp_path / 'a.xlsx', _sheet_parts(rows, strings=strings))
    assert read_document_text(path) == 'Sheet S\npear\t7\napple\t7\ntangerine\t7\npear\t7'
    monkeypatch.setattr(document_text, limit, value)

    assert read_document_text(path) == 'Sheet S\npear\t7\napple\t7\n' + CUT_NOTE


def test_too_many_rows_in_the_lookup_parts(tmp_path, monkeypatch):
    parts = _sheet_parts('<row><c><v>5</v></c></row>', styles='<cellXfs>' + '<xf numFmtId="0"/>' * 20 + '</cellXfs>')
    parts['xl/workbook.xml'] = parts['xl/workbook.xml'].replace(
        '</sheets>', '<sheet name="T" r:id="r1"/>' * 20 + '</sheets>'
    )
    parts['xl/_rels/workbook.xml.rels'] = parts['xl/_rels/workbook.xml.rels'].replace(
        '</Relationships>', ''.join(f'<Relationship Id="x{n}"/>' for n in range(20)) + '</Relationships>'
    )
    path = _office(tmp_path / 'a.xlsx', parts)
    monkeypatch.setattr(document_text, 'MAX_SHEETS', 2)
    monkeypatch.setattr(document_text, 'MAX_STYLES', 2)

    assert read_document_text(path) == 'Sheet S\n5\nSheet T\n5' + CUT_NOTE


@pytest.mark.parametrize('column', ['XFD', '一一一'])
def test_a_cell_far_to_the_right_stays_within_the_text_limit(tmp_path, column):
    rows = f'<row><c r="A1"><v>5</v></c><c r="{column}1"><v>7</v></c></row>' * 50
    peak, text = _peak_memory(_office(tmp_path / 'a.xlsx', _sheet_parts(rows)))

    assert text.startswith('Sheet S\n5\t')
    assert len(text) <= document_text.MAX_TEXT_BYTES + len(CUT_NOTE)
    assert peak < 5_000_000


def test_one_long_string_used_by_many_cells_stays_within_the_text_limit(tmp_path):
    rows = '<row>' + '<c t="s"><v>0</v></c>' * 200 + '</row>'
    path = _office(tmp_path / 'a.xlsx', _sheet_parts(rows, strings=f'<si><t>{"x" * 200_000}</t></si>'))
    peak, text = _peak_memory(path)

    assert len(text) == document_text.MAX_TEXT_BYTES + len(CUT_NOTE)
    assert peak < 5_000_000


def test_a_very_long_paragraph_is_cut(tmp_path):
    long = 'я' * document_text.MAX_TEXT_BYTES
    peak, text = _peak_memory(_office(tmp_path / 'a.docx', _word_parts(f'<w:p><w:t>{long}</w:t></w:p>')))

    assert text == 'я' * (document_text.MAX_TEXT_BYTES // 2) + CUT_NOTE
    assert peak < 5_000_000


def test_a_text_box_is_part_of_its_paragraph_and_a_line_of_its_own(tmp_path):
    box = '<w:p><w:r><w:t>inside</w:t></w:r></w:p>'
    body = f'<w:p><w:r><w:t>before </w:t>{box}<w:t> after</w:t></w:r></w:p><w:p><w:t>next</w:t></w:p>'

    assert read_document_text(_office(tmp_path / 'a.docx', _word_parts(body))) == 'before inside after\ninside\nnext'


def test_a_zip_with_a_damaged_offset_is_unreadable(tmp_path):
    path = _office(tmp_path / 'a.docx', _word_parts('<w:p><w:t>x</w:t></w:p>'))
    data = bytearray(path.read_bytes())
    start = data.rindex(b'PK\x05\x06') + 16
    data[start : start + 4] = (int.from_bytes(data[start : start + 4], 'little') + 5_000).to_bytes(4, 'little')

    with pytest.raises(UnreadableDocumentError):
        read_document_text(_file(tmp_path / 'damaged.docx', bytes(data)))
