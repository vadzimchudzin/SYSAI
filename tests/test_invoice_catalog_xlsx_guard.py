"""Check the catalog upload's streaming ZIP/XML limits with small fixtures."""
from io import BytesIO
from xml.parsers.expat import ExpatError
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from app.net import invoices


NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'


def archive(entries):
    out = BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED) as book:
        for name, xml in entries:
            book.writestr(name, xml)
    return out.getvalue()


def worksheet(contents):
    return f'<worksheet xmlns="{NS}">{contents}</worksheet>'


@pytest.mark.parametrize('contents,match', [
    ('<row r="50001"/>', 'too many rows'),
    ('<dimension ref="A1:AW2"/>', 'dimensions exceed'),
    ('<c r="A50001"/>', 'dimensions exceed'),
    ('<row>' + '<c/>' * 49 + '</row>', 'too many columns'),
    ('<c r="A01"/>', 'Invalid catalog coordinates'),
    ('<a>' * 64 + '</a>' * 64, 'XML exceeds'),
])
def test_dimensions_and_depth_are_bounded(contents, match):
    with pytest.raises(ValueError, match=match):
        invoices._bounded_xlsx(archive([('xl/worksheets/sheet1.xml', worksheet(contents))]))


def test_xml_is_checked_across_chunks_and_files(monkeypatch):
    valid_xml = '<foo>' + ' ' * 70_000 + '<a/></foo>'
    book = archive([('a.xml', valid_xml), ('b.xml', '<b/>')])
    invoices._bounded_xlsx(book)
    monkeypatch.setattr(invoices, 'MAX_XML_ELEMENTS', 2)
    with pytest.raises(ValueError, match='XML exceeds'):
        invoices._bounded_xlsx(book)
    malformed = valid_xml.replace('</foo>', '</bar>')
    with pytest.raises(ExpatError):
        invoices._bounded_xlsx(archive([('a.xml', malformed)]))


def test_rejects_doctype_even_when_not_used():
    xml = '<!DOCTYPE foo SYSTEM "file:///example"><foo/>'
    with pytest.raises(ValueError, match='DTD'):
        invoices._bounded_xlsx(archive([('foo.xml', xml)]))


def test_archive_limits_and_plain_files_only(monkeypatch):
    with pytest.raises(ValueError, match='plain catalog'):
        invoices._bounded_xlsx(archive([('vbaProject.bin', b'non-XML')]))
    with pytest.raises(ValueError, match='archive exceeds'):
        invoices._bounded_xlsx(archive([(f'{i}.xml', '<a/>') for i in range(129)]))
    monkeypatch.setattr(invoices, 'MAX_EXPANDED', 10)
    with pytest.raises(ValueError, match='archive exceeds'):
        invoices._bounded_xlsx(archive([('foo.xml', '<foo>1234</foo>')]))
