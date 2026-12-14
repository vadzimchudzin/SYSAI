"""Independent hosted invoice redeploy contracts; no external model requests.

Use the ordinary disposable test DB, not any production database. The two
container roots are siblings; no handoff or copying of files is allowed.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient
import pytest

from test_hosted_invoices import BASE, _agent, _catalog, _department
from test_invoice_batch_durability_qa import CONSENT, hosted as vision_hosted, poll, upload
from test_invoice_batch_partition_qa import photo


INVOICES = BASE + '/api/invoices'
BATCHES = INVOICES + '/batches'


@pytest.fixture
def replace_container(tmp_path, monkeypatch):
    from app import config
    from app.net import invoices

    monkeypatch.delenv('SUPPLY_INVOICE_VOLUME', raising=False)
    monkeypatch.setenv('SUPPLY_INVOICE_STORAGE', 'database')
    issued = []

    def replace():
        root = tmp_path / f'container-{len(issued)}'
        root.mkdir()
        assert not list(root.iterdir())
        issued.append(root)
        monkeypatch.setattr(config, 'DATA_DIR', root)
        invoices._workspace.cache_clear()
        return root

    yield replace
    invoices._workspace.cache_clear()


def read(c, url, headers):
    response = c.get(url, headers=headers)
    assert response.status_code == 200, f'{url}: {response.status_code} {response.text}'
    return response.json()


def draft(number):
    return {'number': number, 'supplier': 'Synthetic supplier', 'date': '2026-01-03', 'currency': 'BYN',
            'total': '10', 'items': [{'name': 'Фитинг', 'quantity': '1', 'unit_price': '10', 'total': '10',
                                      'material_id': 'QA-FIT', 'material_status': 'confirmed'}]}


def test_approved_card_and_original_survive_new_empty_container(replace_container, net_on):
    from app.main import app

    dept = _department('DB redeploy supply', 'supply')
    _, _, owner = _agent('db-redeploy-owner', dept)
    _, _, peer = _agent('db-redeploy-peer', dept)
    _, _, foreign = _agent('db-redeploy-foreign', _department('DB redeploy foreign', 'supply'))
    original, mime = photo('purple')
    replace_container()
    with TestClient(app) as c:
        c.put(BASE + '/api/catalog', headers={**owner, 'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'},
              content=_catalog('QA-FIT')).raise_for_status()
        created = c.post(INVOICES, headers={**owner, 'Content-Type': mime}, content=original).raise_for_status().json()
        path = f'{INVOICES}/{created["id"]}'
        saved = c.put(path, headers=owner, json={'revision': created['revision'], 'draft': draft('DB-ORIGINAL')}).raise_for_status().json()
        approved = c.post(path + '/approve', headers=owner,
                          json={'revision': saved['revision'], 'confirmed': True}).raise_for_status().json()
        assert approved['exchange1c_ready']
    replace_container()
    with TestClient(app) as c:
        restored = read(c, path, peer)
        assert restored['draft'] == approved['draft']
        assert read(c, BASE + "/api/catalog?query=QA-FIT", peer)["candidates"][0]["code"] == "QA-FIT"
        assert restored['revision'] == approved['revision'] == restored['approved_revision']
        assert read(c, INVOICES, peer)['invoices'][0]['id'] == created['id']
        received = c.get(path + '/original', headers=peer).raise_for_status()
        assert received.content == original and received.headers['content-type'] == mime
        exported = read(c, path + f'/export?revision={saved["revision"]}&format=exchange1c', peer)
        assert exported['source_document_id'] == created['id']
        assert read(c, INVOICES, foreign)['invoices'] == []
        assert c.get(path, headers=foreign).status_code == 404
        assert c.get(path + '/original', headers=foreign).status_code == 404
        assert c.put(path, headers=foreign, json={'revision': saved['revision'], 'draft': draft('FOREIGN')}).status_code == 404
        assert read(c, path, owner)['draft'] == approved['draft']


def test_batch_upload_idempotency_is_durable_and_tenant_scoped(vision_hosted, replace_container):
    app, _, owner, foreign, photos, calls, _ = vision_hosted
    replay = {'Idempotency-Key': 'qa-db-batch-replay'}
    owner, foreign = {**owner, **replay}, {**foreign, **replay}
    replace_container()
    with TestClient(app) as c:
        path = upload(c, BATCHES, owner, photos)
        snapshot = read(c, path, owner)
    replace_container()
    with TestClient(app) as c:
        assert read(c, path, owner) == snapshot
        assert upload(c, BATCHES, owner, photos) == path
        assert c.post(BATCHES, headers=owner, files=[('pages', ('changed.png', *photos[1]))]).status_code == 409
        assert read(c, BATCHES, foreign)['batches'] == []
        assert c.get(path, headers=foreign).status_code == 404
        assert c.get(path + '/original/0', headers=foreign).status_code == 404
        assert c.get(path + '/original/0', headers=owner).raise_for_status().content == photos[0][0]
        # Keys/IDs may be deterministic inside each tenant, but identical keys
        # must never conflict or return another tenant's bytes.
        foreign_photos = [photo('yellow')]
        foreign_path = upload(c, BATCHES, foreign, foreign_photos)
        assert c.get(foreign_path + '/original/0', headers=foreign).raise_for_status().content == foreign_photos[0][0]
        assert c.get(path + '/original/0', headers=owner).raise_for_status().content == photos[0][0]
        assert len(read(c, BATCHES, owner)['batches']) == 1
        assert not calls


def test_partial_batch_retries_only_unfinished_invoice_after_redeploy(vision_hosted, replace_container):
    app, _, owner, _, photos, calls, behavior = vision_hosted
    behavior.update(uncertain=False, fail_second_once=True)
    replace_container()
    with TestClient(app) as c:
        path = upload(c, BATCHES, owner, photos)
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        partial = poll(c, path, owner, 'partial')
        first, second = (group['invoice_id'] for group in partial['groups'])
        first_path = f'{INVOICES}/{first}'
        first_card = read(c, first_path, owner)
        assert calls == {'classify': 1, 'first': 1, 'second': 1}
    replace_container()
    with TestClient(app) as c:
        assert read(c, path, owner) == partial
        assert c.get(first_path + '/original', headers=owner).raise_for_status().content == photos[0][0]
        assert read(c, first_path, owner)['draft'] == first_card['draft']
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        completed = poll(c, path, owner, 'completed')
        assert [group['invoice_id'] for group in completed['groups']] == [first, second]
        assert calls == {'classify': 1, 'first': 1, 'second': 2}
    replace_container()
    with TestClient(app) as c:
        assert read(c, path, owner) == completed
        assert {entry['id'] for entry in read(c, INVOICES, owner)['invoices']} == {first, second}
        assert read(c, first_path, owner)['revision'] == first_card['revision']
        second_path = f'{INVOICES}/{second}'
        assert read(c, second_path, owner)['draft']['supplier'] == 'QA Beta'
        assert c.get(second_path + '/original', headers=owner).raise_for_status().content == photos[2][0]
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        assert calls == {'classify': 1, 'first': 1, 'second': 2}


def test_same_revision_concurrent_updates_have_one_winner_after_redeploy(replace_container, net_on):
    from app.main import app

    dept = _department('DB revision race supply', 'supply')
    _, _, owner = _agent('db-revision-owner', dept)
    _, _, peer = _agent('db-revision-peer', dept)
    replace_container()
    with TestClient(app) as c:
        data, mime = photo('orange')
        created = c.post(INVOICES, headers={**owner, 'Content-Type': mime}, content=data).raise_for_status().json()
    replace_container()
    path = f'{INVOICES}/{created["id"]}'
    start = Barrier(2, timeout=5)

    def update(headers, number):
        payload = {'revision': created['revision'], 'draft': {**draft(number), 'items': []}}
        start.wait()
        return number, c.put(path, headers=headers, json=payload)

    with TestClient(app) as c, ThreadPoolExecutor(max_workers=2) as executor:
        requests = [executor.submit(update, auth, number) for auth, number in ((owner, 'WIN-A'), (peer, 'WIN-B'))]
        results = [request.result(timeout=10) for request in requests]
    assert sorted(r.status_code for _, r in results) == [200, 409], [(r.status_code, r.text) for _, r in results]
    winner = next(number for number, r in results if r.status_code == 200)
    replace_container()
    with TestClient(app) as c:
        restored = read(c, path, peer)
        assert restored['revision'] == created['revision'] + 1
        assert restored['draft']['number'] == winner


def test_batch_confirmation_waits_across_redeploy(vision_hosted, replace_container):
    app, _, owner, foreign, photos, calls, _ = vision_hosted
    replace_container()
    with TestClient(app) as c:
        path = upload(c, BATCHES, owner, photos)
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        pending = poll(c, path, owner, 'needs_confirmation')
    assert calls == {'classify': 1}
    replace_container()
    with TestClient(app) as c:
        assert read(c, path, owner) == pending
        assert c.post(path + '/confirm', headers=foreign, json={'groups': [[0, 1], [2]]}).status_code == 404
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        assert calls == {'classify': 1}
        c.post(path + '/confirm', headers=owner, json={'groups': [[0, 1], [2]]}).raise_for_status()
    replace_container()
    with TestClient(app) as c:
        assert calls == {'classify': 1}
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        completed = poll(c, path, owner, 'completed')
        assert [group['page_indices'] for group in completed['groups']] == [[0, 1], [2]]
        assert calls == {'classify': 1, 'first': 1, 'second': 1}


def test_killed_worker_preserves_finished_card_and_reuses_interrupted_identity(
    replace_container, tmp_path, net_on, monkeypatch
):
    """Kill an actual worker after its first card, not a thread or cache entry."""
    import json
    import os
    from pathlib import Path
    import subprocess
    import sys
    from textwrap import dedent
    import time

    dept = _department('DB worker crash supply', 'supply')
    _, _, owner = _agent('db-crash-owner', dept)
    from app import settings_store
    from app.main import app
    from app.net import gateway

    observer_calls = []

    def no_observer_vision(*args, **kwargs):
        observer_calls.append('unexpected recognition')
        raise AssertionError(observer_calls[-1])

    monkeypatch.setattr(gateway, 'private_invoice_vision', no_observer_vision)

    settings_store.set_many({'vision_model': 'qa/mock-only'})
    old_root = replace_container()
    replace_container()
    coordination = tmp_path / 'coordination'
    coordination.mkdir()
    child_code = dedent('''
        import json, sys, time
        from base64 import b64decode
        from io import BytesIO
        from pathlib import Path
        from PIL import Image
        from fastapi.testclient import TestClient
        from app.main import app
        from app.net import gateway, invoices

        mode, markers = sys.argv[1], Path(sys.argv[2])
        auth = json.load(sys.stdin)
        if mode == 'resume':
            from app import invoice_storage
            db_now_ms = invoice_storage._now_ms
            # Simulate the first request after the production lease expires.
            invoice_storage._now_ms = lambda conn: db_now_ms(conn) + 2 * invoice_storage.LEASE_MS
        base = invoices.PREFIX + '/api/invoices'

        def note(line):
            with (markers / 'calls').open('a') as f:
                print(line, file=f)

        def fake_vision(ctx, model, messages, **kwargs):
            assert model == 'qa/mock-only'
            photos = [b64decode(x['image_url']['url'].split(',', 1)[1]) for x in messages[-1]['content']
                      if x['type'] == 'image_url']
            if len(photos) == 2:
                note('classify')
                groups = []
                for i in range(2):
                    identity = dict(document_type='ТТН', document_number=str(101 + i),
                                    supplier='QA supplier ' + str(i), date='2026-01-03')
                    page = dict(page_index=i, role='main', printed_page=1, first_item_number=None, evidence='Synthetic',
                                observed_identity=identity)
                    groups.append(dict(identity=identity, pages=[page], confidence='high'))
                return json.dumps(dict(groups=groups, duplicates=[], uncertain=[]))
            assert len(photos) == 1
            rgb = Image.open(BytesIO(photos[0])).convert('RGB').getpixel((0, 0))
            number = '101' if rgb == (255, 0, 0) else '102'
            note(number)
            if number == '102' and mode == 'start':
                (markers / 'blocked').touch()
                while True:
                    time.sleep(10)
            draft = dict(number=number, supplier='QA supplier', date='2026-01-03', currency='BYN',
                         total='10', items=[dict(name='Synthetic product', quantity='1', total='10')])
            return json.dumps(dict(draft=draft, text='Synthetic OCR'))

        gateway.private_invoice_vision = fake_vision
        consent = {'recognize': True, 'allow_external': True}
        with TestClient(app, headers=auth) as c:
            if mode == 'start':
                files = []
                for color in ('red', 'blue'):
                    buffer = BytesIO()
                    Image.new('RGB', (20, 12), color).save(buffer, 'PNG')
                    files.append(('pages', (color + '.png', buffer.getvalue(), 'image/png')))
                uploaded = c.post(base + '/batches', files=files).raise_for_status().json()
                path = base + '/batches/' + uploaded['batch_id']
                (markers / 'path').write_text(path)
                c.post(path + '/recognize', json=consent).raise_for_status()
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    state = c.get(path).raise_for_status().json()
                    if (markers / 'blocked').exists():
                        assert state['status'] == 'running', state
                        assert [g['status'] for g in state['groups']] == ['completed', 'running'], state
                        first = c.get(base + '/' + state['groups'][0]['invoice_id']).raise_for_status().json()
                        assert first['draft']['number'] == '101', first
                        before = dict(ids=[g['invoice_id'] for g in state['groups']], first=first)
                        (markers / 'before').write_text(json.dumps(before))
                        (markers / 'ready-to-kill').touch()
                        while True:
                            time.sleep(10)
                    if state['status'] not in {'uploaded', 'running'}:
                        raise AssertionError(state)
                    time.sleep(.03)
                raise AssertionError(state)

            path = (markers / 'path').read_text()
            before = json.loads((markers / 'before').read_text())
            first_id, second_id = before['ids']
            state = c.get(path).raise_for_status().json()
            assert state['status'] == 'partial', state
            assert [g['invoice_id'] for g in state['groups']] == before['ids'], state
            c.post(path + '/recognize', json=consent).raise_for_status()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                state = c.get(path).raise_for_status().json()
                if state['status'] == 'completed':
                    break
                time.sleep(.03)
            assert state['status'] == 'completed', state
            assert [g['invoice_id'] for g in state['groups']] == before['ids'], state
            assert {card['id'] for card in c.get(base).raise_for_status().json()['invoices']} == {first_id, second_id}
            first = c.get(base + '/' + first_id).raise_for_status().json()
            assert first['revision'] == before['first']['revision'] and first['draft'] == before['first']['draft']
            assert c.get(base + '/' + second_id).raise_for_status().json()['draft']['number'] == '102'
    ''')
    root = Path(__file__).resolve().parents[1]
    cmd = [sys.executable, '-c', child_code]
    with subprocess.Popen(cmd + ['start', str(coordination)], cwd=root, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env={**os.environ, 'DATA_DIR': str(old_root)}) as child:
        child.stdin.write(json.dumps(owner))
        child.stdin.close()
        child.stdin = None
        try:
            deadline = time.monotonic() + 18
            ready = coordination / 'ready-to-kill'
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(.04)
            if ready.exists():
                path = (coordination / 'path').read_text()
                with TestClient(app) as c:
                    assert read(c, path, owner)['status'] == 'running'
                    retry = c.post(path + '/recognize', headers=owner, json=CONSENT)
                    assert retry.status_code == 202 and retry.json()['status'] == 'running'
                assert (coordination / 'calls').read_text().splitlines() == ['classify', '101', '102']
        finally:
            if child.poll() is None:
                child.kill()
            console, _ = child.communicate(timeout=5)
        assert ready.exists(), console
    # The concurrent observer used the second root. The actual restarted
    # worker gets a third, empty root, not the previous worker's cache.
    new_root = replace_container()
    resumed = subprocess.run(cmd + ['resume', str(coordination)], cwd=root, text=True,
                             input=json.dumps(owner), capture_output=True, timeout=18,
                             env={**os.environ, 'DATA_DIR': str(new_root)})
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert (coordination / 'calls').read_text().splitlines() == ['classify', '101', '102', '102']
    assert observer_calls == []


def test_concurrent_idempotent_upload_creates_one_batch_after_redeploy(vision_hosted, replace_container):
    app, _, owner, _, photos, calls, _ = vision_hosted
    headers = {**owner, 'Idempotency-Key': 'qa-db-batch-concurrent'}
    start = Barrier(2, timeout=5)
    replace_container()

    def submit():
        start.wait()
        return upload(c, BATCHES, headers, photos)

    with TestClient(app) as c, ThreadPoolExecutor(max_workers=2) as executor:
        requests = [executor.submit(submit) for _ in range(2)]
        paths = [request.result(timeout=10) for request in requests]
    assert paths[0] == paths[1]
    replace_container()
    with TestClient(app) as c:
        assert [b['batch_id'] for b in read(c, BATCHES, headers)['batches']] == [paths[0].rsplit('/', 1)[1]]
        for index, (payload, mime) in enumerate(photos):
            response = c.get(f'{paths[0]}/original/{index}', headers=headers).raise_for_status()
            assert response.content == payload and response.headers['content-type'] == mime
        assert not calls


@pytest.mark.parametrize('kind', ['invoice', 'batch'])
def test_failed_publish_rolls_back_every_staged_row(kind, monkeypatch):
    from fastapi import HTTPException
    from sqlalchemy import select

    from app import db
    from app.invoice_storage import FILES, DatabaseInvoiceStorage

    store = DatabaseInvoiceStorage(db.engine, 'qa-failed-publish')
    folder = (store.root / 'batches' if kind == 'batch' else store.root) / ('a' * 32)
    marker = folder / ('batch.json' if kind == 'batch' else 'card.json')
    originals = [(folder / f'original-{i}', photo(color)[0]) for i, color in enumerate(('red', 'blue'))]
    operation = f'qa-publish-{kind}'

    def abort(observed):
        assert observed == operation
        raise OSError('synthetic failure before commit')

    with monkeypatch.context() as m:
        m.setattr(store, '_before_commit', abort)
        with pytest.raises(HTTPException) as error:
            store.publish(marker, b'{}', originals, operation=operation)
        assert error.value.status_code == 503
    with db.engine.connect() as conn:
        leaked = conn.scalars(select(FILES.c.name).where(FILES.c.tenant == store.tenant)).all()
        assert leaked == [], f'Failed publish leaked committed rows: {leaked}'
    assert store.folders(batches=kind == 'batch') == []
    assert store.publish(marker, b'{}', originals, operation=operation)
    assert store.folders(batches=kind == 'batch') == [folder]
    assert [store.read(path) for path, _ in originals] == [data for _, data in originals]


def test_expired_worker_cannot_overwrite_successor_commit(monkeypatch):
    from app import db, invoice_storage

    store = invoice_storage.DatabaseInvoiceStorage(db.engine, 'qa-claim-fence')
    slot = store.root / ('a' * 32)
    card = slot / 'card.json'
    now = [10000]
    monkeypatch.setattr(invoice_storage, '_now_ms', lambda conn: now[0])
    store.write(card, b'original')
    with store.locked(slot, nonblocking=True) as stale:
        store.write(card, b'first worker', claims=(stale,))
        now[0] += invoice_storage.LEASE_MS + 1
        other = invoice_storage.DatabaseInvoiceStorage(db.engine, store.tenant)
        with other.locked(slot, nonblocking=True) as successor:
            other.write(card, b'successor', claims=(successor,))
            with pytest.raises(invoice_storage.InvoiceClaimLost):
                store.write(card, b'stale worker', claims=(stale,))
            assert other.read(card) == b'successor'
    assert store.read(card) == b'successor'


def test_failed_hosted_draft_and_catalog_updates_keep_previous_values(replace_container, net_on, monkeypatch):
    from app.invoice_storage import DatabaseInvoiceStorage
    from app.main import app
    from app.net.invoices import XLSX

    _, _, owner = _agent('db-fault-owner', _department('DB write fault supply', 'supply'))
    catalog = BASE + '/api/catalog'
    catalog_headers = {**owner, 'Content-Type': XLSX}
    replace_container()
    with TestClient(app) as c:
        c.put(catalog, headers=catalog_headers, content=_catalog('QA-FIT')).raise_for_status()
        data, mime = photo('orange')
        created = c.post(INVOICES, headers={**owner, 'Content-Type': mime}, content=data).raise_for_status().json()
        path = f'{INVOICES}/{created["id"]}'
        saved = c.put(path, headers=owner, json={'revision': created['revision'], 'draft': draft('SAVED')}).raise_for_status().json()
        payload = {'revision': saved['revision'], 'draft': draft('RETRY')}

        def abort(store, operation):
            assert operation in ('write_card', 'write_catalog')
            raise OSError('private synthetic storage failure')

        with monkeypatch.context() as m:
            m.setattr(DatabaseInvoiceStorage, '_before_commit', abort)
            failed = (c.put(path, headers=owner, json=payload),
                      c.put(catalog, headers=catalog_headers, content=_catalog('QA-OTHER')))
            for response in failed:
                assert response.status_code == 503
                assert response.json() == {'detail': 'Invoice storage unavailable'}
    replace_container()
    with TestClient(app) as c:
        card = read(c, path, owner)
        assert card['revision'] == saved['revision'] and card['draft']['number'] == 'SAVED'
        assert read(c, catalog + '?query=QA-FIT', owner)['candidates'][0]['code'] == 'QA-FIT'
        assert c.get(path + '/original', headers=owner).raise_for_status().content == data
        changed = c.put(path, headers=owner, json=payload).raise_for_status().json()
        assert changed['revision'] == saved['revision'] + 1
        assert changed['draft']['number'] == 'RETRY'


def test_retry_after_group_checkpoint_failure_reuses_committed_draft_without_ocr(
    vision_hosted, replace_container, monkeypatch
):
    from app.invoice_storage import DatabaseInvoiceStorage

    app, _, owner, _, photos, calls, behavior = vision_hosted
    behavior['uncertain'] = False
    failed = []

    def abort_once(store, operation):
        # Extraction has returned and the invoice draft already committed.
        # Fail only the following batch checkpoint, not the card itself.
        if operation == 'write_batch' and calls['first'] == 1 and not failed:
            failed.append(operation)
            raise OSError('synthetic batch checkpoint failure')

    replace_container()
    with TestClient(app) as c:
        path = upload(c, BATCHES, owner, photos)
        with monkeypatch.context() as m:
            m.setattr(DatabaseInvoiceStorage, '_before_commit', abort_once)
            c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
            interrupted = poll(c, path, owner, 'failed')
        assert failed == ['write_batch']
        assert interrupted['error'] == 'interrupted'
        assert calls == {'classify': 1, 'first': 1}
        first_id = interrupted['groups'][0]['invoice_id']
        first_path = f'{INVOICES}/{first_id}'
        saved = read(c, first_path, owner)
        assert saved['ocr_status'] == 'draft_ready'
    replace_container()
    with TestClient(app) as c:
        c.post(path + '/recognize', headers=owner, json=CONSENT).raise_for_status()
        completed = poll(c, path, owner, 'completed')
        assert completed['groups'][0]['invoice_id'] == first_id
        assert read(c, first_path, owner) == saved
        assert calls == {'classify': 1, 'first': 1, 'second': 1}


def test_quiesced_legacy_volume_requires_opt_in_and_import_never_overwrites(
    replace_container, net_on, monkeypatch
):
    from app import db
    from app.main import app
    from app.net.invoices import XLSX

    if db.engine.dialect.name != 'sqlite':
        pytest.skip('Legacy fixture is created by the SQLite filesystem backend')
    _, _, owner = _agent('db-legacy-owner', _department('DB legacy supply', 'supply'))
    _, _, foreign = _agent('db-legacy-foreign', _department('DB legacy foreign', 'supply'))
    root = replace_container()
    monkeypatch.setenv('SUPPLY_INVOICE_STORAGE', 'filesystem')
    monkeypatch.delenv('SUPPLY_INVOICE_IMPORT_LEGACY', raising=False)
    catalog = BASE + '/api/catalog'
    original, mime = photo('yellow')
    catalog_bytes = _catalog('QA-FIT')
    with TestClient(app) as c:
        c.put(catalog, headers={**owner, 'Content-Type': XLSX}, content=catalog_bytes).raise_for_status()
        created = c.post(INVOICES, headers={**owner, 'Content-Type': mime}, content=original).raise_for_status().json()
        path = f'{INVOICES}/{created["id"]}'
        card = c.put(path, headers=owner, json={'revision': created['revision'], 'draft': draft('LEGACY')}).raise_for_status().json()
        batch = upload(c, BATCHES, owner, [photo('blue')])
    before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}
    assert before
    monkeypatch.setenv('SUPPLY_INVOICE_STORAGE', 'database')
    with TestClient(app) as c:
        assert c.get(INVOICES, headers=owner).status_code == 503
        assert read(c, INVOICES, foreign)['invoices'] == []
    monkeypatch.setenv('SUPPLY_INVOICE_IMPORT_LEGACY', '1')
    with TestClient(app) as c:
        assert read(c, path, owner)['draft'] == card['draft']
        assert c.get(path + '/original', headers=owner).raise_for_status().content == original
        assert read(c, batch, owner)['status'] == 'uploaded'
        assert c.get(batch + '/original/0', headers=owner).raise_for_status().content == photo('blue')[0]
        assert read(c, catalog + '?query=QA-FIT', owner)['candidates'][0]['code'] == 'QA-FIT'
        revision = card['revision']
        edited = c.put(path, headers=owner, json={'revision': revision, 'draft': draft('DB EDIT')}).raise_for_status().json()
    with TestClient(app) as c:
        assert read(c, path, owner) == edited
    assert {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()} == before
    replace_container()
    monkeypatch.delenv('SUPPLY_INVOICE_IMPORT_LEGACY', raising=False)
    with TestClient(app) as c:
        assert read(c, path, owner) == edited
        assert c.get(path, headers=foreign).status_code == 404
        assert c.get(batch + '/original/0', headers=foreign).status_code == 404
