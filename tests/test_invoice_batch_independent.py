"""Independent black-box API contracts. Synthetic images; no remote OCR or production data."""
from collections import Counter
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app import invoice_service as service

API = '/api/invoices'
AUTH = {'Authorization': 'Bearer qa-synthetic-only'}
CONSENT = {'recognize': True, 'allow_external': True}


def image(color, fmt='PNG'):
    stream = BytesIO()
    Image.new('RGB', (32, 24), color).save(stream, format=fmt)
    return stream.getvalue()


def proposal(number):
    return {'engine': 'qa-stub', 'draft': {'number': number, 'supplier': 'Synthetic QA',
            'date': '2026-01-03', 'currency': 'BYN', 'total': '10',
            'items': [{'name': 'QA Widget', 'quantity': '1', 'unit_price': '10', 'total': '10'}]}}


def workspace(tmp_path, ocr):
    return TestClient(service.create_app(storage_dir=tmp_path / 'invoices', catalog_path=None,
                                       token='qa-synthetic-only', ocr=ocr, ocr_sends_external=True), headers=AUTH)


def upload(client, photo):
    res = client.post(API, content=photo, headers={'Content-Type': 'image/png'})
    assert res.status_code == 201, res.text
    return API + '/' + res.json()['id']


def parts(*photos):
    return [('pages', (f'qa-{i}.{ext}', data, mime)) for i, (data, mime, ext) in enumerate(photos)]


def png(color):
    return image(color), 'image/png', 'png'


def test_decline_partial_failure_retry_saved_id_and_reopen(tmp_path):
    ok, flaky, later = [image(c) for c in ('green', 'red', 'blue')]
    hits = Counter()

    def mock_ocr(data, mime, filename):
        hits[data] += 1
        if data == flaky and hits[data] == 1:
            raise RuntimeError('synthetic-provider-message-must-not-leak')
        return proposal({ok: 'QA-OK', flaky: 'QA-RETRY', later: 'QA-LATER'}[data])

    with workspace(tmp_path, mock_ocr) as c:
        paths = [upload(c, p) for p in (ok, flaky, later)]
        for path in paths:
            assert c.post(path + '/recognize', json={'recognize': True, 'allow_external': False}).status_code == 422
            assert c.get(path).json()['revision'] == 1
        assert not hits
        outcomes = [c.post(p + '/recognize', json=CONSENT).raise_for_status().json() for p in paths]
        assert [o['ocr_status'] for o in outcomes] == ['draft_ready', 'failed', 'draft_ready']
        assert 'synthetic-provider-message' not in str(outcomes[1])
        assert outcomes[1]['revision'] == 1

    with workspace(tmp_path, mock_ocr) as c:
        assert c.get(paths[1]).json()['ocr_status'] == 'failed'
        retried = c.post(paths[1] + '/recognize', json=CONSENT).raise_for_status().json()
        assert retried['id'] == outcomes[1]['id'] and retried['draft']['number'] == 'QA-RETRY'
        assert c.get(paths[1] + '/original').content == flaky
        assert {r['id'] for r in c.get(API).json()['invoices']} == {p.rsplit('/', 1)[1] for p in paths}
        for path, expected in zip(paths, ('QA-OK', 'QA-RETRY', 'QA-LATER')):
            assert c.get(path).json()['draft']['number'] == expected
    assert hits == {ok: 1, flaky: 2, later: 1}


def test_multipage_original_order_bytes_and_restart(tmp_path):
    pages = (png('gold'), (image('purple', 'JPEG'), 'image/jpeg', 'jpg'), png('orange'))
    with workspace(tmp_path, None) as c:
        res = c.post(API + '/pages', files=parts(*pages))
        assert res.status_code == 201, res.text
        path = API + '/' + res.json()['id']
    with workspace(tmp_path, None) as c:
        assert [r['id'] for r in c.get(API).json()['invoices']] == [res.json()['id']]
        assert c.get(path + '/original').content == pages[0][0]
        for i, (data, mime, _) in enumerate(pages, 1):
            page = c.get(f'{path}/original/{i}')
            assert page.status_code == 200 and page.content == data
            assert page.headers['content-type'] == mime
        assert c.get(path + '/original/0').status_code == 404
        assert c.get(path + '/original/4').status_code == 404


@pytest.mark.parametrize('kind', ['count', 'individual', 'aggregate', 'pixels'])
def test_limit_denial_leaves_no_partial_card(tmp_path, kind):
    small = png('yellow')
    if kind == 'count':
        pages, expected = [small] * (service.MAX_PAGES + 1), 413
    elif kind == 'individual':
        pages, expected = [small, (b'x' * (service.MAX_PHOTO + 1), 'image/png', 'png')], 413
    elif kind == 'aggregate':
        blob = (b'x' * service.MAX_PHOTO, 'image/png', 'png')
        pages, expected = [blob] * (service.MAX_PAGE_BYTES // service.MAX_PHOTO + 1), 413
    else:
        buf = BytesIO()
        with Image.new('1', (5000, service.MAX_PIXELS // 5000 + 1)) as large:
            large.save(buf, format='PNG')
        pages, expected = [small, (buf.getvalue(), 'image/png', 'png')], 413
    with workspace(tmp_path, None) as c:
        res = c.post(API + '/pages', files=parts(*pages))
        assert res.status_code == expected, res.text
        assert c.get(API).raise_for_status().json() == {'invoices': []}
        assert c.post(API + '/pages', files=parts(small, png('black'))).status_code == 201


def test_ocr_requires_approval_and_edit_stales_it_across_restart(tmp_path):
    mock = lambda *_: proposal('QA-APPROVAL')
    with workspace(tmp_path, mock) as c:
        path = upload(c, image('coral'))
        draft = c.post(path + '/recognize', json=CONSENT).raise_for_status().json()
        revision = draft['revision']
        def export(rev):
            return c.get(path + '/export', params={'revision': rev, 'format': 'json'})
        assert export(revision).status_code == 409
        approved = c.post(path + '/approve', json={'revision': revision, 'confirmed': True})
        assert approved.status_code == 200, approved.text
        assert export(revision).status_code == 200
        changed = {**draft['draft'], 'number': 'QA-EDITED'}
        saved = c.put(path, json={'revision': revision, 'draft': changed}).raise_for_status().json()
        assert saved['revision'] > revision
        assert export(revision).status_code == 409
        assert export(saved['revision']).status_code == 409
    with workspace(tmp_path, mock) as c:
        reopened = c.get(path).raise_for_status().json()
        assert reopened['draft']['number'] == 'QA-EDITED' and reopened['approved_revision'] is None
        assert export(reopened['revision']).status_code == 409


def test_hosted_pages_and_originals_stay_in_the_owning_department(tmp_path, net_on, monkeypatch):
    from app import config
    from app.main import app
    from app.net import invoices
    from test_hosted_invoices import _department, _agent

    monkeypatch.setattr(config, 'DATA_DIR', tmp_path)
    supply = _department('QA Batch A', 'supply')
    other = _department('QA Batch B', 'supply')
    plc = _department('QA Batch PLC', 'plc')
    _, _, owner = _agent('qa-batch-owner', supply)
    _, _, peer = _agent('qa-batch-peer', supply)
    _, _, foreign = _agent('qa-batch-foreign', other)
    _, _, denied = _agent('qa-batch-plc', plc)
    listing = invoices.PREFIX + API
    url = listing + '/pages'
    photos = (png('cyan'), png('magenta'))
    with TestClient(app) as c:
        assert c.post(url, files=parts(*photos)).status_code == 401
        assert c.post(url, files=parts(*photos), headers=denied).status_code == 403
        assert c.post(url, files=parts(*photos), headers={**owner, 'Origin': 'https://qa-cross-origin.test'}).status_code == 403
        created = c.post(url, files=parts(*photos), headers=owner)
        assert created.status_code == 201, created.text
        path = listing + '/' + created.json()['id']
        assert c.get(listing, headers=foreign).json() == {'invoices': []}
        assert c.get(path + '/original/2', headers=peer).content == photos[1][0]
        assert c.get(path + '/original/2', headers=foreign).status_code == 404
        assert c.get(path + '/original/2', headers=denied).status_code == 403
        assert c.get(path + '/original/2').status_code == 401


def test_hosted_multipage_model_gets_all_originals_once_and_partial_reply_can_retry(tmp_path, net_on, monkeypatch):
    from base64 import b64decode
    import json
    from app import config, settings_store
    from app.main import app
    from app.net import gateway, invoices
    from test_hosted_invoices import _department, _agent

    monkeypatch.setattr(config, 'DATA_DIR', tmp_path)
    settings_store.set_many({'vision_model': 'qa/synthetic-vision'})
    _, _, owner = _agent('qa-group-ocr-owner', _department('QA Group OCR A', 'supply'))
    _, _, foreign = _agent('qa-group-ocr-foreign', _department('QA Group OCR B', 'supply'))
    photos = (png('navy'), (image('ivory', 'JPEG'), 'image/jpeg', 'jpg'))
    calls = []

    def scripted_provider(ctx, model, messages, **kwargs):
        assert model == 'qa/synthetic-vision'
        originals = [part['image_url']['url'].split(',', 1) for part in messages[-1]['content']
                     if part['type'] == 'image_url']
        calls.append([(prefix, b64decode(encoded, validate=True)) for prefix, encoded in originals])
        draft = proposal('QA-COMBINED')['draft']
        lines = draft.pop('items')
        observations = [{'page': 1, 'text': 'Synthetic header', 'items': []}]
        if len(calls) > 1:
            observations.append({'page': 2, 'text': 'Synthetic line items', 'items': lines})
        return json.dumps({'pages': observations, 'draft': draft})

    monkeypatch.setattr(gateway, 'private_invoice_vision', scripted_provider)
    listing = invoices.PREFIX + API
    with TestClient(app) as c:
        card = c.post(listing + '/pages', files=parts(*photos), headers=owner).raise_for_status().json()
        path = listing + '/' + card['id']
        route = path + '/recognize'
        assert c.post(route, headers=foreign, json=CONSENT).status_code == 404
        assert c.post(route, headers=owner, json={'recognize': True, 'allow_external': False}).status_code == 422
        assert not calls
        first = c.post(route, headers=owner, json=CONSENT).raise_for_status().json()
        assert first['ocr_status'] == 'failed' and first['revision'] == 1
        assert len(calls) == 1
        final = c.post(route, headers=owner, json=CONSENT).raise_for_status().json()
        assert final['ocr_status'] == 'draft_ready' and final['draft']['number'] == 'QA-COMBINED'
        assert final['id'] == card['id'] and final['approved_revision'] is None
        assert [row['name'] for row in final['draft']['items']] == ['QA Widget']
        assert calls == [[(f'data:{mime};base64', data) for data, mime, _ in photos]] * 2
        assert [item['id'] for item in c.get(listing, headers=owner).json()['invoices']] == [card['id']]
    invoices._workspace.cache_clear()
    with TestClient(app) as c:
        assert c.get(path, headers=owner).json()['draft']['number'] == 'QA-COMBINED'
        for i, (data, _, _) in enumerate(photos, 1):
            assert c.get(f'{path}/original/{i}', headers=owner).content == data
