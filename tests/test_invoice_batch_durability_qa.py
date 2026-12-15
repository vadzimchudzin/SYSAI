"""Hosted durable batch state using synthetic photos and a patched model transport."""
from base64 import b64decode
from collections import Counter
import json
import time

from fastapi.testclient import TestClient
import pytest

from test_invoice_batch_partition_qa import group, page, photo
from test_hosted_invoices import _agent, _department


@pytest.fixture
def hosted(tmp_path, net_on, monkeypatch):
    from app import config, settings_store
    from app.main import app
    from app.net import gateway, invoices

    monkeypatch.setattr(config, 'DATA_DIR', tmp_path)
    invoices._workspace.cache_clear()
    settings_store.set_many({'vision_model': 'qa/mock-only'})
    _, _, owner = _agent('durable-batch-owner', _department('QA durable owner', 'supply'))
    _, _, other = _agent('durable-batch-other', _department('QA durable foreign', 'supply'))
    photos = [photo('red'), photo('green', 90), photo('blue')]
    calls = Counter()
    behavior = {'uncertain': True, 'fail_second_once': False}

    def model(ctx, name, messages, **kwargs):
        assert name == 'qa/mock-only'
        images = [b64decode(x['image_url']['url'].split(',', 1)[1]) for x in messages[-1]['content']
                  if x['type'] == 'image_url']
        if len(images) == 3:
            assert images == [p[0] for p in photos]
            calls['classify'] += 1
            return json.dumps(dict(groups=[group(page(0, printed=1), page(1, 'appendix', 2),
                                                  confidence='low' if behavior['uncertain'] else 'high'),
                                           group(page(2), supplier='QA Beta')], duplicates=[], uncertain=[]))
        if len(images) == 2:
            assert images == [p[0] for p in photos[:2]]
            calls['first'] += 1
        else:
            assert images == [photos[2][0]]
            calls['second'] += 1
            if behavior['fail_second_once'] and calls['second'] <= 2:
                return '{truncated'
        item = dict(name='QA synthetic product', quantity='1', total='10')
        draft = dict(number='5149306', supplier='QA Alpha' if len(images) == 2 else 'QA Beta',
                     date='2026-01-03', currency='BYN', total='10')
        if len(images) == 2:
            return json.dumps(dict(draft=draft, pages=[dict(page=1, text='Header', items=[]),
                                                      dict(page=2, text='Appendix', items=[item])]))
        return json.dumps(dict(draft=dict(draft, items=[item]), text='Second invoice'))

    monkeypatch.setattr(gateway, 'private_invoice_vision', model)
    yield app, invoices, owner, other, photos, calls, behavior
    invoices._workspace.cache_clear()


def upload(c, base, owner, photos):
    response = c.post(base, headers=owner, files=[('pages', (f'qa-{i}.png', data, mime))
                                                 for i, (data, mime) in enumerate(photos)])
    assert response.status_code == 201, response.text
    return f'{base}/{response.json()["batch_id"]}'


def poll(c, path, owner, status):
    deadline = time.monotonic() + 6
    while True:
        current = c.get(path, headers=owner).raise_for_status().json()
        if current['status'] == status:
            return current
        if time.monotonic() >= deadline:
            pytest.fail(f'Expected {status!r}: {current!r}')
        time.sleep(.025)


CONSENT = {'recognize': True, 'allow_external': True}


def test_uncertain_batch_reopens_without_extraction_until_confirmed(hosted):
    app, invoices, owner, other, photos, calls, _ = hosted
    base = invoices.PREFIX + '/api/invoices/batches'
    with TestClient(app) as c:
        path = upload(c, base, owner, photos)
        assert c.get(path, headers=other).status_code == 404
        assert c.get(path + '/original/0', headers=other).status_code == 404
        assert c.get(path + '/original/0', headers=owner).content == photos[0][0]
        response = c.post(path + '/recognize', headers=owner, json=dict(CONSENT, allow_external=False))
        assert response.status_code >= 400
        assert not calls
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        before = poll(c, path, owner, 'needs_confirmation')
        assert calls == {'classify': 1}
    invoices._workspace.cache_clear()
    with TestClient(app) as c:
        assert poll(c, path, owner, 'needs_confirmation')["batch_id"] == before["batch_id"]
        assert c.post(path + '/confirm', headers=other, json={'groups': [[0, 1], [2]]}).status_code == 404
        assert c.post(path + '/confirm', headers=owner, json={'groups': [[0, 1], [1]]}).status_code >= 400
        assert calls == {'classify': 1}
        c.post(path + '/confirm', headers=owner, json={'groups': [[0, 1], [2]]}).raise_for_status()
        assert calls == {'classify': 1}
        assert c.post(path + '/recognize', headers=owner, json=dict(CONSENT, allow_external=False)).status_code == 422
        assert calls == {'classify': 1}
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        poll(c, path, owner, 'completed')
        assert calls == {'classify': 1, 'first': 1, 'second': 1}


def test_partial_batch_reopens_and_retries_only_unfinished_document(hosted):
    app, invoices, owner, _, photos, calls, behavior = hosted
    behavior.update(uncertain=False, fail_second_once=True)
    listing = invoices.PREFIX + '/api/invoices'
    with TestClient(app) as c:
        path = upload(c, listing + '/batches', owner, photos)
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        poll(c, path, owner, 'partial')
        cards = [c.get(listing + '/' + x['id'], headers=owner).raise_for_status().json()
                 for x in c.get(listing, headers=owner).raise_for_status().json()['invoices']]
        first = next(x for x in cards if x['ocr_status'] == 'draft_ready')
        assert calls == {'classify': 1, 'first': 1, 'second': 2}
    invoices._workspace.cache_clear()
    with TestClient(app) as c:
        poll(c, path, owner, 'partial')
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        poll(c, path, owner, 'completed')
        assert calls == {'classify': 1, 'first': 1, 'second': 3}
        cards = [c.get(listing + '/' + x['id'], headers=owner).raise_for_status().json()
                 for x in c.get(listing, headers=owner).raise_for_status().json()['invoices']]
        assert len(cards) == 2 and {x['ocr_status'] for x in cards} == {'draft_ready'}
        assert next(x for x in cards if x['id'] == first['id'])['revision'] == first['revision']
        assert all(x['approved_revision'] is None for x in cards)
        for card in cards:
            export = c.get(f'{listing}/{card["id"]}/export', headers=owner,
                           params={'revision': card['revision'], 'format': 'json'})
            assert export.status_code == 409
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        assert calls == {'classify': 1, 'first': 1, 'second': 3}


def test_upload_replay_is_idempotent_after_workspace_reopen(hosted):
    app, invoices, owner, other, photos, calls, _ = hosted
    base = invoices.PREFIX + '/api/invoices/batches'
    headers = dict(owner, **{'Idempotency-Key': 'qa-batch-replay'})
    with TestClient(app) as c:
        path = upload(c, base, headers, photos)
        assert c.get(base, headers=other).raise_for_status().json()['batches'] == []
    invoices._workspace.cache_clear()
    with TestClient(app) as c:
        assert upload(c, base, headers, photos) == path
        mismatch = c.post(base, headers=headers, files=[('pages', ('qa.png', *photos[0]))])
        assert mismatch.status_code == 409
        assert len(c.get(base, headers=owner).raise_for_status().json()['batches']) == 1
        assert not calls


def test_process_kill_during_second_invoice_recovers_completed_first(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    from textwrap import dedent

    script = dedent('''
        import sys, time
        from pathlib import Path
        from io import BytesIO
        from PIL import Image
        from fastapi.testclient import TestClient
        from app.invoice_service import create_app

        root, mode = Path(sys.argv[1]), sys.argv[2]
        def record(name):
            with (root / 'calls').open('a') as f:
                print(name, file=f)
        def classify(photos):
            record('classify')
            return {'groups': [{'page_indices': [0], 'requires_review': False}, {'page_indices': [1], 'requires_review': False}],
                    'duplicates': [], 'uncertain': [], 'requires_review': False}
        def recognize(data, mime, name):
            pixel = Image.open(BytesIO(data)).getpixel((0, 0))
            number = 'QA-FIRST' if pixel == (255, 0, 0) else 'QA-SECOND'
            record(number)
            if mode == 'start' and number == 'QA-SECOND':
                (root / 'blocked').touch()
                while True:
                    time.sleep(1)
            return {'engine': 'offline', 'draft': {'number': number, 'items': [{'name': 'QA product'}]}}
        client = TestClient(create_app(storage_dir=root / 'invoices', catalog_path=None, token='offline-only',
                                       ocr=recognize, classify_batch=classify),
                            headers={'Authorization': 'Bearer offline-only'})
        base = '/api/invoices/batches'
        if mode == 'start':
            files = []
            for color in ('red', 'blue'):
                out = BytesIO()
                Image.new('RGB', (20, 12), color).save(out, 'PNG')
                files.append(('pages', (color + '.png', out.getvalue(), 'image/png')))
            batch = client.post(base, files=files).raise_for_status().json()
            (root / 'batch').write_text(batch['batch_id'])
        path = base + '/' + (root / 'batch').read_text()
        if mode == 'resume':
            partial = client.get(path).raise_for_status().json()
            assert partial['status'] == 'partial', partial
            first_id = partial['groups'][0]['invoice_id']
            first_before = client.get('/api/invoices/' + first_id).raise_for_status().json()
            assert first_before['draft']['number'] == 'QA-FIRST'
        client.post(path + '/recognize', json={'recognize': True, 'allow_external': True}).raise_for_status()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            state = client.get(path).raise_for_status().json()
            if mode == 'resume' and state['status'] == 'completed':
                assert state['groups'][0]['invoice_id'] == first_id
                first_after = client.get('/api/invoices/' + first_id).raise_for_status().json()
                assert first_after['revision'] == first_before['revision']
                assert first_after['approved_revision'] is None
                break
            time.sleep(.05)
        else:
            raise AssertionError(state)
    ''')
    cmd = [sys.executable, '-c', script, str(tmp_path)]
    cwd = Path(__file__).resolve().parents[1]
    child = subprocess.Popen(cmd + ['start'], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 15
        while not (tmp_path / 'blocked').exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(.05)
        reached = (tmp_path / 'blocked').exists()
    finally:
        if child.poll() is None:
            child.kill()
        console = child.communicate(timeout=5)[0].decode(errors='replace')
    assert reached, console
    resumed = subprocess.run(cmd + ['resume'], cwd=cwd, capture_output=True, text=True, timeout=25)
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert (tmp_path / 'calls').read_text().splitlines() == ['classify', 'QA-FIRST', 'QA-SECOND', 'QA-SECOND']
