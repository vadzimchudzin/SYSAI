import json

import pytest
from openpyxl import Workbook

from app.invoice_catalog import load_catalog, search_candidates


@pytest.fixture
def xlsx(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet.append(['Код', 'Артикул', 'Наименование', 'Полное наименование',
                  'Базовая ед. изм.', 'Класс ТМЦ', 'Место приобретения', 'Цена'])
    rows = [
        ('0007', 'A-07', 'Болт М8×30', 'Болт стальной М8×30', 'шт', 'Материалы', 'Склад', 1),
        (8, 'A-08', 'Болт М8х40', None, 'шт', 'Материалы'),
        ('0009', 'A-09', 'Болт М8×30', None, 'шт', None, None, 1),
        ('0009', 'A-09', 'Болт М8×30', None, 'шт', None, None, 2),
        ('0010', 'A-10', 'Болты', None, None),
        ('0011', '0007', 'Лист 2,5 мм', None, 'шт'),
        ('0012', None, 'Лист 3 мм', None, 'шт'),
        ('0013', None, 'Лист', None, 'шт'),
        ('0013', None, 'Лист', None, 'шт'),
        ('0014', None, 'Лист', None, 'шт'),
        ('0015', None, 'Лист', None, 'шт'),
        (None, None, 'Строка без кода', None, 'шт'),
    ]
    for row in rows:
        sheet.append(row)
    sheet['A3'].number_format = '0000'
    path = tmp_path / 'fixture.xlsx'
    book.save(path)
    return path


def test_import_preserves_codes_and_reports_anomalies(xlsx):
    catalog = load_catalog(xlsx)
    assert catalog.rows_read == 12
    assert len(catalog.records) == 10
    assert {(i.kind, i.code, i.source_rows) for i in catalog.issues} == {
        ('possible_group', '0010', (6,)), ('conflicting_code', '0009', (4, 5)),
        ('duplicate_code', '0013', (9, 10)), ('missing_code_or_name', '', (13,)),
    }
    assert search_candidates(catalog, '0010') == []
    assert search_candidates(catalog, '8') == []
    assert search_candidates(catalog, '0008')[0]['code'] == '0008'
    assert [hit['source_row'] for hit in search_candidates(catalog, '0009')] == [4, 5]


def test_identifier_priority_and_manual_material(xlsx):
    catalog = load_catalog(xlsx, material_confirmations={'0007': True, '0009': True, '0011': False})
    code, article = search_candidates(catalog, '0007')
    assert (code['code'], code['reasons'], code['confirmed_material']) == ('0007', ['exact_code'], True)
    assert (article['code'], article['reasons'], article['confirmed_material']) == ('0011', ['exact_article'], False)
    assert search_candidates(catalog, 'a-08')[0]['confirmed_material'] is None
    assert all(hit['confirmed_material'] is None for hit in search_candidates(catalog, '0009'))
    json.dumps([code, article], ensure_ascii=False)
    with pytest.raises(ValueError):
        load_catalog(xlsx, material_confirmations={'0007': 'true'})


def test_normalized_rank_dimensions_and_no_padding(xlsx):
    catalog = load_catalog(xlsx)
    hits = search_candidates(catalog, 'БОЛТ m8 x 30')
    assert {hit['code'] for hit in hits} == {'0007', '0009'}
    assert all('technical_dimension: thread 8×30' in hit['reasons'] for hit in hits)
    assert search_candidates(catalog, 'болт м8×45') == []
    assert search_candidates(catalog, 'болт стальной м8×30')[0]['code'] == '0007'
    assert search_candidates(catalog, 'лист 0.25 cm')[0]['code'] == '0011'
    assert search_candidates(catalog, '2.5 mm')[0]['code'] == '0011'
    assert len(search_candidates(catalog, 'лист', limit=100)) == 4
    assert len(search_candidates(catalog, 'лист', limit=1)) == 1
    assert search_candidates(catalog, 'лист', limit=0) == []
    assert search_candidates(catalog, 'несуществующий') == []
    assert search_candidates(catalog, '') == []


def test_invalid_workbook_headers(tmp_path):
    book = Workbook()
    book.active.append(['Артикул', 'Наименование'])
    path = tmp_path / 'invalid.xlsx'
    book.save(path)
    with pytest.raises(ValueError, match='Код'):
        load_catalog(path)
