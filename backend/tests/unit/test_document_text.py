"""Text of chat attachments the provider takes no file part for."""

import traceback
import zipfile

import pytest

from utils.media import document_text
from utils.media.document_text import CUT_NOTE, UnreadableDocumentError, read_document_text, share_question_text

MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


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
