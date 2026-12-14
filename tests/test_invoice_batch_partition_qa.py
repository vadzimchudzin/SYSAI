"""Offline QA of the public partitioner through its model transport seam."""
import json
from io import BytesIO

import pytest
from PIL import Image

from app.invoice_batch import classify_invoice_batch


def photo(color, rotation=0):
    stream = BytesIO()
    Image.new('RGB', (31, 19), color).rotate(rotation, expand=True).save(stream, 'PNG')
    return stream.getvalue(), 'image/png'


def page(i, role='main', printed=None, first=None):
    return dict(page_index=i, role=role, printed_page=printed,
                first_item_number=first, evidence='Synthetic printed page evidence')


def group(*pages, supplier='QA Alpha', date='2026-01-03', confidence='high'):
    return dict(identity=dict(document_type='ТТН', document_number='5149306',
                              supplier=supplier, date=date), confidence=confidence, pages=[dict(p, observed_identity=p.get("observed_identity", dict(document_type="ТТН", document_number="5149306", supplier=supplier, date=date))) for p in pages])


def classify(photos, groups, *, duplicates=(), uncertain=(), inspect=lambda _: None):
    def chat(model, messages, **kwargs):
        assert model == 'mock-only'
        inspect(messages[-1]['content'])
        return json.dumps(dict(groups=groups, duplicates=list(duplicates), uncertain=list(uncertain)))
    return classify_invoice_batch(photos, chat=chat, model='mock-only')


def test_rotated_unordered_appendices_exact_duplicate_and_same_number_other_supplier():
    appendix = photo('red', 90)
    photos = [photo('blue', 270), appendix, photo('white'), photo('green'), appendix]
    def check_wire(parts):
        assert sum(p['type'] == 'image_url' for p in parts) == 4
        assert not any('page_index=4' in p.get('text', '') for p in parts)
    result = classify(photos, [group(page(0, 'appendix', 3, 18), page(1, 'appendix', 2, 1),
                                      page(3, printed=1)), group(page(2), supplier='QA Beta')], inspect=check_wire)
    assert [g['page_indices'] for g in result['groups']] == [[3, 1, 0], [2]]
    assert result['duplicates'] == [{'page_index': 4, 'duplicate_of': 1}]
    assert not result['requires_review']


@pytest.mark.parametrize('index', [False, -1, 10**12, '0', 0.0])
def test_invalid_model_index_fails_closed(index):
    with pytest.raises(ValueError):
        classify([photo('red')], [group(page(index))])


def test_missing_and_repeated_indices_fail_closed():
    photos = [photo('red'), photo('blue')]
    with pytest.raises(ValueError):
        classify(photos, [group(page(0))])
    with pytest.raises(ValueError):
        classify(photos, [group(page(0), page(0, 'appendix'))],
                 uncertain=[dict(page_index=1, reason='Unreadable')])


def test_duplicate_cannot_point_to_an_uncertain_page():
    with pytest.raises(ValueError):
        classify([photo('red'), photo('blue')], [],
                 duplicates=[dict(page_index=1, duplicate_of=0, evidence='Looks alike')],
                 uncertain=[dict(page_index=0, reason='Unreadable')])


@pytest.mark.parametrize('pages', [
    [page(0, 'appendix', 2), page(1, 'appendix', 3)],
    [page(0, printed=1), page(1, 'appendix', 3)],
    [page(0, printed=1), page(1, 'appendix', 4)],
])
def test_missing_printed_page_requires_review(pages):
    result = classify([photo('red'), photo('blue')], [group(*pages)])
    assert result['requires_review'] and result['groups'][0]['requires_review']


def test_known_missing_printed_page_is_not_hidden_by_unnumbered_appendix():
    result = classify([photo('red'), photo('blue'), photo('green')],
                      [group(page(0, printed=1), page(1, 'appendix', 5, 1),
                             page(2, 'appendix', None, 18))])
    assert result['requires_review']


def test_appendix_conflicting_document_number_requires_review():
    conflict = dict(page(1, 'appendix', 2), observed_identity=dict(document_type='ТТН',
                    document_number='5149307', supplier='QA Alpha', date='2026-01-03'))
    result = classify([photo('red'), photo('blue')], [group(page(0, printed=1), conflict)])
    assert result['requires_review']


def test_same_number_different_dates_stays_independent():
    result = classify([photo('red'), photo('blue')], [group(page(0)), group(page(1), date='2026-01-04')])
    assert len(result['groups']) == 2 and not result['requires_review']


def test_extraction_24_rows_no_summary_double_count():
    from decimal import Decimal
    from app.invoice_vision import recognize_pages

    def row(name, total):
        return dict(name=name, quantity='1', total=total)

    def reply(model, messages, **kwargs):
        assert sum(p['type'] == 'image_url' for p in messages[-1]['content']) == 3
        first = [row(f'QA-A{i:02d}', '7000.00') for i in range(1, 17)] + [row('QA-A17', '12538.91')]
        last = [row(f'QA-B{i:02d}', '3500.00') for i in range(1, 7)] + [row('QA-B07', '3907.79')]
        return json.dumps(dict(draft=dict(number='5149306', supplier='QA Alpha', date='2026-01-03',
                                         total='149446.70', currency='BYN'), warnings=[], pages=[
            dict(page=1, text='QA main', items=[row('Товары согласно приложению', '149446.70')]),
            dict(page=2, text='QA appendix 1', items=first + [row('Итого по странице', '124538.91')]),
            dict(page=3, text='QA appendix 2', items=last + [row('Итого', '24907.79')]),
        ]))

    result = recognize_pages([photo('green'), photo('red', 90), photo('blue', 270)],
                             chat=reply, model='mock-only')
    assert result['item_source_pages'] == [2] * 17 + [3] * 7
    items = result['draft']['items']
    assert len(items) == 24
    assert sum(Decimal(r['total']) for r in items[:17]) == Decimal('124538.91')
    assert sum(Decimal(r['total']) for r in items[17:]) == Decimal('24907.79')
    assert sum(Decimal(r['total']) for r in items) == Decimal(result['draft']['total']) == Decimal('149446.70')
    assert result['reviewed'] is False
