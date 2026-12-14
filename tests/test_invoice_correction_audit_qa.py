"""Hosted invoice correction contract using an offline provider transport."""
from base64 import b64decode

import httpx
import pytest
from fastapi.testclient import TestClient

from test_hosted_invoices import _agent, _department
from test_invoice_batch_service import fake_provider_response, hosted_classification
from test_invoice_batch_durability_qa import CONSENT, poll, upload
from test_invoice_batch_partition_qa import photo


@pytest.mark.parametrize('mode', ['clean', 'correct', 'provider_error', 'transport_error', 'worse', 'new_error', 'budget', 'membership'])
def test_hosted_correction_audit_and_provider_call_boundary(tmp_path, net_on, monkeypatch, mode):
    from app import accounts, config, settings_store
    from app.main import app
    from app.net import access, gateway, invoices

    monkeypatch.setattr(config, 'DATA_DIR', tmp_path)
    settings_store.set_many({'vision_model': 'synthetic/vision'})
    tenant = _department('QA correction original', 'supply')
    other = _department('QA correction moved', 'supply')
    user, agent, owner = _agent('qa-correction-owner', tenant)
    _, _, peer = _agent('qa-correction-peer', tenant)
    if mode == 'budget':
        access.set_agent_access(agent, overrides={'models': {'budget_day_usd': 0.50}})
    calls = []
    photos = [photo('green'), photo('blue')]
    initial_digit = '11' if mode != 'clean' else '12'

    def provider(_, **kwargs):
        calls.append(kwargs['json'])
        image_parts = [p for p in calls[-1]['messages'][-1]['content'] if p['type'] == 'image_url']
        assert [b64decode(p['image_url']['url'].split(',', 1)[1]) for p in image_parts] == [p[0] for p in photos]
        if len(calls) == 1:
            return fake_provider_response(hosted_classification([('QA-100', [0, 1])]))
        if len(calls) == 2:
            if mode == 'membership':
                accounts.set_department(user, other)
            draft = dict(number='QA-100', supplier='Synthetic Supplier', date='2026-01-31', currency='BYN',
                         subtotal='30', vat='6', total='36')
            items = [dict(name='QA A', quantity='1', unit_price='10', subtotal='10', vat_rate='20',
                          vat='2', total=initial_digit),
                     dict(name='QA B', quantity='2', unit_price='10', subtotal='20', vat_rate='20',
                          vat='4', total='24')]
            return fake_provider_response(dict(draft=draft, warnings=[], pages=[
                dict(page=1, text='QA main', items=[]), dict(page=2, text='QA appendix', items=items)]),
                cost=1.00 if mode == 'budget' else 0)
        assert len(calls) == 3 and mode in {'correct', 'provider_error', 'transport_error', 'worse', 'new_error'}
        if mode == 'transport_error':
            raise httpx.ReadTimeout('synthetic transport error')
        if mode == 'provider_error':
            return fake_provider_response('not a correction object')
        changes = [dict(row=0, field='total', page=2, printed='12')]
        if mode == 'worse':
            changes.append(dict(row=1, field='unit_price', page=2, printed='8'))
        if mode == 'new_error':
            changes.append(dict(row=0, field='unit_price', page=2, printed='8'))
        return fake_provider_response(dict(changes=changes))

    monkeypatch.setattr(gateway.httpx, 'post', provider)
    listing = invoices.PREFIX + '/api/invoices'
    with TestClient(app) as c:
        path = upload(c, listing + '/batches', owner, photos)
        denied = c.post(path + '/recognize', headers=owner, json=dict(CONSENT, allow_external=False))
        assert denied.status_code == 422 and not calls
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        batch = poll(c, path, peer, 'completed')
        draft_path = listing + '/' + batch['groups'][0]['invoice_id']
        card = c.get(draft_path, headers=peer).raise_for_status().json()
        expected_calls = 2 if mode in {'clean', 'budget', 'membership'} else 3
        assert len(calls) == expected_calls
        assert card['draft']['items'][0]['total'] == ('12' if mode in {'correct', 'clean'} else '11')
        assert card['draft']['items'][1]['unit_price'] == '10'
        assert card['approved_revision'] is None
        assert c.get(draft_path + '/export', headers=peer,
                     params=dict(revision=card['revision'], format='json')).status_code == 409
        if mode == 'correct':
            assert card['ocr_recheck']['status'] == 'applied'
            assert card['ocr_recheck']['changes'][0]['previous'] == '11'
            assert card['ocr_original_suggestion']['items'][0]['total'] == '11'
        if mode == 'clean':
            assert not card.get('ocr_recheck')
        elif mode != 'correct':
            assert card['ocr_original_suggestion']['items'][0]['total'] == '11'
            assert card['ocr_recheck']['status'] in {'failed', 'no_improvement'}
            assert card['draft']['items'][0]['unit_price'] == '10'
        c.post(path + '/recognize', headers=peer, json=CONSENT).raise_for_status()
        assert len(calls) == expected_calls
