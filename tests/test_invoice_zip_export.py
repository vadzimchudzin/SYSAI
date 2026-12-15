"""Test a ZIP's actual members with synthetic, explicitly reviewed invoices."""
from base64 import b64decode
from io import BytesIO
import json
from zipfile import ZipFile

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from PIL import Image
import pytest

from app import invoice_service


@pytest.fixture
def workspace(tmp_path):
    token = 'synthetic-token-for-zip-download-tests'
    catalog_file = tmp_path / 'catalog.xlsx'
    catalog = Workbook()
    catalog.active.append(['Код', 'Наименование', 'Базовая ед. изм.'])
    catalog.active.append(['00078', 'Фитинг', 'шт'])
    catalog.save(catalog_file)
    photo = BytesIO()
    Image.new('RGB', (20, 12), 'white').save(photo, format='PNG')
    app = invoice_service.create_app(storage_dir=tmp_path / 'private', catalog_path=catalog_file, token=token)
    c = TestClient(app, headers={'Authorization': f'Bearer {token}'})

    def invoice(number, *, approved=True, match=True):
        payload = c.post('/api/invoices', content=photo.getvalue(), headers={'Content-Type':'image/png'}).raise_for_status().json()
        doc = payload['id']
        path = f'/api/invoices/{doc}'
        draft = {'number': number, 'date': '2026-02-12', 'supplier': 'Тестовый', 'currency': 'BYN', 'total': '10',
                 'gross_mass': '1,25', 'gross_mass_unit': 'кг',
                 'items': [{'name': 'Фитинг', 'quantity': '1', 'unit_price': '10', 'total': '10',
                            **({'material_id': '00078', 'material_status': 'confirmed'} if match else {})}]}
        c.put(path, json={'revision': 1, 'draft': draft}).raise_for_status()
        if approved:
            c.post(path + '/approve', json={'revision': 2, 'confirmed': True}).raise_for_status()
        return doc

    return c, invoice


@pytest.mark.parametrize('fmt', ['csv', 'xlsx', 'exchange1c'])
def test_six_invoices_make_one_zip_in_selected_format_and_skip_unapproved(workspace, fmt):
    c, invoice = workspace
    ids = [invoice(f'000{i}') for i in range(6)]
    unapproved = invoice('pending', approved=False)
    missing = 'f' * 32
    payload = {'document_ids': [*ids, unapproved, missing], 'format': fmt}
    response = c.post('/api/invoices/exports', json=payload).raise_for_status()
    assert response.headers['cache-control'] == 'no-store'
    data = response.json()
    assert data['exported'] == [{'id': doc, 'revision': 2} for doc in ids]
    assert data['skipped'] == [{'id': unapproved, 'reason': 'needs_review'}, {'id': missing, 'reason': 'not_available'}]
    with ZipFile(BytesIO(b64decode(data['archive_base64']))) as archive:
        filenames = [f'invoice-{doc}-r2-exchange1c.json' if fmt == 'exchange1c' else f'invoice-{doc}-generic.{fmt}' for doc in ids]
        assert archive.namelist() == filenames
        for doc, filename in zip(ids, filenames):
            # ZIP uses the exact same approved export representation as single invoice downloads.
            item = archive.read(filename)
            individual = c.get(f'/api/invoices/{doc}/export', params={'revision': 2, 'format': fmt}).raise_for_status()
            if fmt == 'xlsx':
                workbook = load_workbook(BytesIO(item)).active
                other = load_workbook(BytesIO(individual.content)).active
                assert list(workbook.values) == list(other.values)
            else:
                assert item == individual.content
            if fmt == 'exchange1c':
                package = json.loads(item)
                assert package['draft']['items'][0]['material_id'] == '00078'
                assert package['target_validation']['requires_configuration_mapping'] is True
    assert c.get(f'/api/invoices/{unapproved}').json()['approved_revision'] is None


def test_1c_omits_unmatched_approved_document_and_does_not_send_empty_zip(workspace):
    c, invoice = workspace
    valid = invoice('done')
    unmatched = invoice('unmatched', match=False)
    result = c.post('/api/invoices/exports', json={'document_ids': [unmatched, valid], 'format':'exchange1c'}).raise_for_status().json()
    assert result['skipped'] == [{'id': unmatched, 'reason': 'exchange_requirements'}]
    with ZipFile(BytesIO(b64decode(result['archive_base64']))) as archive:
        assert archive.namelist() == [f'invoice-{valid}-r2-exchange1c.json']
    all_skipped = c.post('/api/invoices/exports', json={'document_ids': [unmatched], 'format':'exchange1c'}).raise_for_status().json()
    assert all_skipped == {'exported': [], 'archive_base64': None, 'skipped': result['skipped']}
    assert c.get(f'/api/invoices/{unmatched}').json()['approved_revision'] == 2


def test_zip_requires_authorization_and_rejects_invalid_ids_formats_and_oversize(workspace, monkeypatch):
    c, invoice = workspace
    doc = invoice('approved')
    route = '/api/invoices/exports'
    good = {'document_ids':[doc], 'format':'csv'}
    assert TestClient(c.app).post(route, json=good).status_code == 401
    for payload in ({**good, 'document_ids': [doc, doc]}, {**good, 'document_ids': ['../outside']},
                    {**good, 'format':'json'}, {**good, 'extra':True}, {**good, 'document_ids': []},
                    {**good, 'document_ids': [f'{i:032x}' for i in range(49)]}):
        assert c.post(route, json=payload).status_code == 422
    monkeypatch.setattr(invoice_service, 'MAX_EXPORT_ARCHIVE_BYTES', 10)
    assert c.post(route, json=good).status_code == 413


def test_zip_uses_current_review_after_an_edit(workspace):
    c, invoice = workspace
    doc = invoice('one')
    path = f'/api/invoices/{doc}'
    revised = c.get(path).json()['draft']
    revised['number'] = 'corrected'
    c.put(path, json={'revision': 2, 'draft': revised}).raise_for_status()
    params = {'document_ids':[doc], 'format':'csv'}
    assert c.post('/api/invoices/exports', json=params).json()['skipped'] == [{'id': doc, 'reason':'needs_review'}]
    c.post(path + '/approve', json={'revision': 3, 'confirmed': True}).raise_for_status()
    result = c.post('/api/invoices/exports', json=params).json()
    assert result['exported'] == [{'id': doc, 'revision':3}]
    with ZipFile(BytesIO(b64decode(result['archive_base64']))) as archive:
        assert b'corrected' in archive.read(f'invoice-{doc}-generic.csv')
