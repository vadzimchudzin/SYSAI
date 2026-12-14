"""Batch correction integration; no external service is contacted."""
from copy import deepcopy
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import invoice_service as service
from test_invoice_batch_service import API, CONSENT, HEADERS, draft, manifest, photo, upload, wait


@pytest.mark.parametrize('outcome', ['applied', 'failed', 'no_improvement', 'clean', 'interrupted'])
def test_batch_recheck_keeps_original_unapproved_and_attempts_at_most_once(tmp_path, outcome):
    main, annex = photo('red'), photo('blue')
    root = tmp_path / 'workspace'
    original = {**draft('TN-1'), 'pages': [{'page': 1, 'text': 'main'}, {'page': 2, 'text': 'annex'}],
                'reviewed': False, 'item_source_pages': [2]}
    if outcome != 'clean':
        original['draft']['items'][0]['total'] = '9'
    checks = []
    changes = [{'row': 0, 'field': 'total', 'page': 2, 'printed': '1', 'previous': '9'}]

    def reread(pages, result):
        checks.append(1)
        assert pages == [(main, 'image/png'), (annex, 'image/png')]
        assert result is original
        card = json.loads(next(root.glob('*/card.json')).read_bytes())
        assert card['ocr_recheck']['status'] == 'attempting'
        assert card['ocr_original_suggestion']['items'][0]['total'] == '9'
        if outcome == 'failed':
            raise HTTPException(429, 'must not leak provider details')
        if outcome == 'interrupted':
            raise KeyboardInterrupt  # Simulate a worker dying after the durable attempt checkpoint.
        elif outcome == 'no_improvement':
            return result
        improved = deepcopy(result)
        improved['draft']['items'][0]['total'] = '1'
        return {**improved, 'recheck': {'changes': changes}, 'warnings': ['Rechecked against original.']}

    app = service.create_app(storage_dir=root, catalog_path=None, token=HEADERS['Authorization'].split()[1],
                             ocr=lambda *_: None, ocr_pages=lambda _: original, ocr_sends_external=True,
                             classify_batch=lambda _: manifest([[0, 1]]), recheck_pages=reread)
    with TestClient(app, headers=HEADERS) as client:
        path = upload(client, [main, annex])
        assert client.post(path + '/recognize', json={'recognize': True}).status_code == 422
        assert checks == []
        assert client.post(path + '/recognize', json=CONSENT).status_code == 202
        batch = wait(client, path)
        if outcome == 'interrupted':
            assert client.post(path + '/recognize', json=CONSENT).status_code == 202
            batch = wait(client, path)
        assert batch['status'] == 'completed'
        card_path = API + '/' + batch['groups'][0]['invoice_id']
        card = client.get(card_path).raise_for_status().json()
        assert card['approved_revision'] is None
        assert card['draft']['items'][0]['total'] == ('1' if outcome in ('applied', 'clean') else '9')
        if outcome == 'clean':
            assert 'ocr_recheck' not in card
        else:
            assert card['ocr_recheck']['status'] == outcome
            assert card['ocr_original_suggestion']['items'][0]['total'] == '9'
        if outcome == 'applied':
            assert card['ocr_recheck']['changes'] == changes
            assert card['ocr_warnings'] == ['Rechecked against original.']
        assert client.get(card_path + '/export', params={'revision': card['revision'], 'format': 'json'}).status_code == 409
        assert client.post(path + '/recognize', json=CONSENT).status_code == 200
        assert len(checks) == (0 if outcome == 'clean' else 1)


@pytest.mark.parametrize('halt', [None, 'membership', 'budget'])
@pytest.mark.parametrize('page_count', [1, 2])
def test_hosted_recheck_uses_originals_and_fresh_gateway_guards(tmp_path, net_on, monkeypatch, halt, page_count):
    import base64

    from app import accounts, config, settings_store
    from app.main import app
    from app.net import access, gateway, invoices
    from test_hosted_invoices import _agent, _department
    from test_invoice_batch_service import fake_provider_response, files, hosted_classification

    monkeypatch.setattr(config, 'DATA_DIR', tmp_path)
    settings_store.set_many({'vision_model': 'synthetic/vision'})
    dept = _department('Recheck owner', 'supply')
    user, agent, auth = _agent('qa-recheck-owner', dept)
    _, _, peer = _agent('qa-recheck-peer', dept)
    moved = _department('Recheck moved', 'supply')
    if halt == 'budget':
        access.set_agent_access(agent, overrides={'models': {'budget_day_usd': 0.50}})
    photos = [photo('red'), photo('blue')][:page_count]
    calls = []

    def provider(_, **kwargs):
        payload = kwargs['json']
        calls.append(payload)
        if len(calls) == 1:
            return fake_provider_response(hosted_classification([('TN-1', list(range(page_count)))]))
        if len(calls) == 2:
            header = draft('TN-1')['draft']
            items = header.pop('items')
            items[0]['total'] = '9'
            if halt == 'membership':
                accounts.set_department(user, moved)
            if page_count == 1:
                return fake_provider_response({'draft': {**header, 'items': items}, 'warnings': [], 'text': 'main'}, cost=1.00)
            return fake_provider_response({'draft': header, 'warnings': [], 'pages': [
                {'page': 1, 'text': 'main', 'items': []}, {'page': 2, 'text': 'annex', 'items': items},
            ]}, cost=1.00)
        assert not halt and len(calls) == 3
        assert payload['model'] == 'synthetic/vision'
        parts = payload['messages'][1]['content']
        assert [base64.b64decode(part['image_url']['url'].split(',', 1)[1]) for part in parts
                if part['type'] == 'image_url'] == photos
        assert any('validation_issues' in part['text'] for part in parts if part['type'] == 'text')
        return fake_provider_response({'changes': [{'row': 0, 'field': 'total', 'page': page_count, 'printed': '1'}]})

    monkeypatch.setattr(gateway.httpx, 'post', provider)
    base = invoices.PREFIX + API
    with TestClient(app) as client:
        saved = client.post(base + '/batches', headers=auth, files=files(*photos)).raise_for_status().json()
        path = base + '/batches/' + saved['batch_id']
        assert client.post(path + '/recognize', headers=auth, json=CONSENT).status_code == 202
        batch = wait(client, path, 'completed', headers=peer)
        card = client.get(base + '/' + batch['groups'][0]['invoice_id'], headers=peer).raise_for_status().json()
        assert card['ocr_original_suggestion']['items'][0]['total'] == '9'
        assert card['approved_revision'] is None
        assert card['ocr_recheck']['status'] == ('failed' if halt else 'applied')
        assert card['draft']['items'][0]['total'] == ('9' if halt else '1')
        assert len(calls) == (2 if halt else 3)
        if not halt:
            assert card['ocr_recheck']['changes'] == [
                {'row': 0, 'field': 'total', 'page': page_count, 'printed': '1', 'previous': '9'}]
