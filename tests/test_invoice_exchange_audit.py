"""Independent, synthetic and local-only checks for the external-processing package."""
import hashlib
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image

from app.invoice_service import create_app


INTEGRATION = Path(__file__).resolve().parents[1] / 'integrations' / '1c'


def catalog(path, code):
    workbook = Workbook()
    workbook.active.append(['Код', 'Наименование', 'Базовая ед. изм.'])
    workbook.active.append([code, 'Synthetic part', 'шт'])
    workbook.save(path)


@pytest.fixture
def workspace(tmp_path):
    workbook = tmp_path / 'catalog.xlsx'
    catalog(workbook, '000077')
    token = 'synthetic-audit-local-test-token'
    with TestClient(create_app(storage_dir=tmp_path / 'private', catalog_path=workbook, token=token)) as c:
        image = io.BytesIO()
        Image.new('RGB', (20, 20), 'white').save(image, format='PNG')
        upload = c.post('/api/invoices', headers={'Authorization': f'Bearer {token}', 'Content-Type': 'image/png'},
                        content=image.getvalue())
        assert upload.status_code == 201
        yield c, {'Authorization': f'Bearer {token}'}, upload.json()['id'], workbook


def sample():
    return json.loads((INTEGRATION / 'example.invoice.json').read_text(encoding='utf-8'))


def assert_schema(package):
    jsonschema = pytest.importorskip('jsonschema')
    schema = json.loads((INTEGRATION / 'invoice-exchange-v1.schema.json').read_text(encoding='utf-8'))
    validator = jsonschema.Draft202012Validator
    validator.check_schema(schema)
    validator(schema, format_checker=validator.FORMAT_CHECKER).validate(package)


def assert_identity(package):
    source, rev = package['source_document_id'], package['revision']
    expected = hashlib.sha256(f'sysai.invoice.exchange:v1:{source}:{rev}'.encode('ascii')).hexdigest()
    assert package['exchange_id'] == expected


def test_published_example_satisfies_schema_and_identity():
    package = sample()
    assert_schema(package)
    assert_identity(package)
    assert package['document_intent'] == 'unposted'


def fixture_draft():
    snapshot = sample()['draft']
    draft = {key: val for key, val in snapshot.items() if key not in {'schema_version', 'issues'}}
    # Confirm transport of a 24-digit integral/12-digit fractional amount without
    # also relying on target field precision or target arithmetic.
    draft.update(subtotal=None, vat=None, total='−123456789012345678901234,123456789012')
    draft['items'][0].update(quantity='1', unit_price=draft['total'], subtotal=None, vat_rate=None,
                             vat=None, total=draft['total'])
    return draft


def rpc(c, auth, document, revision):
    return c.post('/mcp', headers=auth, json={'jsonrpc': '2.0', 'id': 41, 'method': 'tools/call',
                   'params': {'name': 'draft_export', 'arguments': {'document_id': document, 'revision': revision,
                                                                  'format': 'exchange1c'}}})


def test_package_authorization_approval_exact_retries_and_catalog_staleness(workspace):
    c, auth, doc, workbook = workspace
    route = f'/api/invoices/{doc}'
    url = f'{route}/export?revision=2&format=exchange1c'
    assert c.get(url).status_code == rpc(c, {}, doc, 2).status_code == 401
    draft = fixture_draft()
    card = c.put(route, headers=auth, json={'draft': draft, 'revision': 1}).json()
    assert card['revision'] == 2 and not card['exchange1c_ready']
    assert c.get(url, headers=auth).status_code == 409
    assert rpc(c, auth, doc, 2).json()['result']['isError']
    approved = c.post(f'{route}/approve', headers=auth, json={'revision': 2, 'confirmed': True}).json()
    assert approved['exchange1c_ready']
    result = c.get(url, headers=auth)
    assert result.status_code == 200 and result.headers['X-Invoice-Export-Type'] == 'exchange1c-requires-setup'
    assert result.headers['Content-Disposition'] == f'attachment; filename="invoice-{doc}-r2-exchange1c.json"'
    assert result.content == c.get(url, headers=auth).content
    package = result.json()
    assert_identity(package)
    assert package['draft']['total'] == '-123456789012345678901234.123456789012'
    assert package['draft']['items'][0]['material_id'] == '000077'
    assert package['target_validation']['compatible_with_1c'] is False
    assert package['target_validation']['requires_material_type_verification'] is True
    from_rpc = json.loads(rpc(c, auth, doc, 2).json()['result']['content'][0]['text'])
    assert from_rpc['content'].encode('utf-8') == result.content
    catalog(workbook, 'NEW-ID')
    assert not c.get(route, headers=auth).json()['exchange1c_ready']
    assert c.get(url, headers=auth).status_code == 409
    assert rpc(c, auth, doc, 2).json()['result']['isError']
    assert_schema(package)


def test_unmatched_approved_lines_export_generically_but_not_into_package(workspace):
    c, auth, doc, _ = workspace
    route = f'/api/invoices/{doc}'
    draft = fixture_draft()
    draft['items'][0].pop('material_status')
    draft['items'][0].pop('material_id')
    assert c.put(route, headers=auth, json={'draft': draft, 'revision': 1}).status_code == 200
    card = c.post(f'{route}/approve', headers=auth, json={'revision': 2, 'confirmed': True}).json()
    assert card['review_status'] == 'approved' and not card['exchange1c_ready']
    generic = c.get(f'{route}/export?revision=2&format=json', headers=auth)
    assert generic.headers['X-Invoice-Export-Type'] == 'generic-not-1c'
    assert generic.json()['items'][0]['material_id'] is None
    assert c.get(f'{route}/export?revision=2&format=exchange1c', headers=auth).status_code == 422
    assert rpc(c, auth, doc, 2).json()['result']['isError']
    assert c.put(route, headers=auth, json={'draft': draft, 'revision': 2}).status_code == 200
    assert c.get(f'{route}/export?revision=2&format=exchange1c', headers=auth).status_code == 409
