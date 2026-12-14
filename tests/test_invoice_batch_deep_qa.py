"""Independent offline batch resilience and accounting regressions."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from pathlib import Path

from fastapi.testclient import TestClient

from app import invoice_service as service
from test_invoice_batch_durability_qa import CONSENT, poll, upload
from test_invoice_batch_partition_qa import photo

BASE = '/api/invoices/batches'
HEADERS = {'Authorization': 'Bearer synthetic-local'}


def client(tmp_path, classifier=None, ocr=None, *, raw=False):
    app = service.create_app(storage_dir=tmp_path, catalog_path=None,
                             token='synthetic-local', classify_batch=classifier, ocr=ocr)
    return TestClient(app, headers=HEADERS, raise_server_exceptions=not raw)


def single_group(_):
    return {'groups': [{'page_indices': [0], 'requires_review': False}],
            'duplicates': [], 'uncertain': [], 'requires_review': False}


def test_recognition_requests_for_same_batch_coalesce_while_other_batch_runs(tmp_path):
    entered = [Event(), Event()]
    release = Event()
    photos = [photo('red'), photo('blue')]
    calls = []

    def recognize(data, *_):
        index = next(i for i, (original, _) in enumerate(photos) if original == data)
        calls.append(index)
        entered[index].set()
        assert release.wait(5)
        return {'draft': {'number': f'QA-{index}', 'items': [{'name': 'QA'}]}}

    with client(tmp_path, single_group, recognize) as c:
        first, second = [upload(c, BASE, HEADERS, [p]) for p in photos]
        try:
            c.post(first + '/recognize', json=CONSENT).raise_for_status()
            assert entered[0].wait(3)
            with ThreadPoolExecutor(max_workers=4) as requests:
                futures = [requests.submit(c.post, first + '/recognize', json=CONSENT) for _ in range(3)]
                futures.append(requests.submit(c.post, second + '/recognize', json=CONSENT))
                for f in futures:
                    assert f.result(timeout=3).status_code == 202
            assert entered[1].wait(3)
            assert c.get(first).json()['status'] == c.get(second).json()['status'] == 'running'
            assert calls == [0, 1]
        finally:
            release.set()
        poll(c, first, HEADERS, 'completed')
        poll(c, second, HEADERS, 'completed')
        assert calls == [0, 1]


def test_corrupt_batch_does_not_hide_other_batches(tmp_path):
    with client(tmp_path, raw=True) as c:
        broken = upload(c, BASE, HEADERS, [photo('red')])
        healthy = upload(c, BASE, HEADERS, [photo('blue')])
    manifest = tmp_path / 'batches' / Path(broken).name / 'batch.json'
    manifest.write_text('{"status":')
    with client(tmp_path, raw=True) as c:
        assert c.get(healthy).status_code == 200
        response = c.get(BASE)
        assert response.status_code == 200, (response.status_code, response.text)
        assert Path(healthy).name in {b['batch_id'] for b in response.json()['batches']}


def test_long_main_summary_does_not_inflate_payable_lines():
    from decimal import Decimal
    import json
    from app.invoice_vision import recognize_pages

    def row(name, gross):
        return {'name': name, 'quantity': '1', 'total': gross}

    summary = 'Товары согласно приложению № 1 на двух листах, 2 наименования'
    payload = {'draft': {'number': 'QA-LONG', 'total': '30.00'}, 'warnings': [], 'pages': [
        {'page': 1, 'text': summary, 'items': [row(summary, '25.00'), row('QA main item', '5.00')]},
        {'page': 2, 'text': 'QA appendix', 'items': [row('QA appendix item A', '10.00'),
                                                     row('QA appendix item B', '15.00')]},
    ]}
    result = recognize_pages([photo('red'), photo('blue')], model='mock-only',
                             chat=lambda *_, **__: json.dumps(payload))
    items = result['draft']['items']
    assert result['reviewed'] is False
    assert [r['name'] for r in items] == ['QA main item', 'QA appendix item A', 'QA appendix item B']
    assert sum(Decimal(r['total']) for r in items) == Decimal(result['draft']['total'])


def test_stream_and_per_photo_rejections_leave_no_batch(tmp_path, monkeypatch):
    monkeypatch.setattr(service, 'MAX_BATCH_BYTES', 256)
    monkeypatch.setattr(service, 'MAX_MULTIPART_OVERHEAD', 256)
    monkeypatch.setattr(service, 'MAX_PHOTO', 100)
    with client(tmp_path) as c:
        oversize_stream = c.post(BASE, content=iter([b'x' * 255] * 3),
                                 headers={'Content-Type': 'multipart/form-data; boundary=qa'})
        assert oversize_stream.status_code == 413
        data, mime = photo('red')
        oversized_file = c.post(BASE, files=[('pages', ('qa.png', data.ljust(101, b'\0'), mime))])
        assert oversized_file.status_code == 413
        assert c.get(BASE).raise_for_status().json()['batches'] == []


def test_numeric_model_ordinals_are_normalized_without_loosening_indices():
    import pytest
    from test_invoice_batch_partition_qa import classify, group, page

    photos = [photo('blue'), photo('green'), photo('red')]
    records = [page(0, 'appendix', '2', '18'), page(1, 'appendix', '1', '1'), page(2)]
    result = classify(photos, [group(*records)])
    assert not result['requires_review']
    assert result['groups'][0]['page_indices'] == [2, 1, 0]
    assert [p['printed_page'] for p in result['groups'][0]['page_metadata']] == [None, 1, 2]
    with pytest.raises(ValueError):
        classify(photos, [group(dict(records[0], page_index='0'), *records[1:])])
    for bad in ('0', '01', '1.0', ' 1 ', True, '10001'):
        with pytest.raises(ValueError):
            classify(photos, [group(dict(records[0], printed_page=bad), *records[1:])])


def test_unavailable_original_in_one_group_preserves_other_draft_and_retries(tmp_path):
    photos = [photo('red'), photo('blue')]
    calls = []

    def classify(_):
        return dict(single_group(None), groups=[{'page_indices': [i], 'requires_review': False}
                                               for i in range(2)])

    def recognize(data, *_):
        number = 'QA-RED' if data == photos[0][0] else 'QA-BLUE'
        calls.append(number)
        return {'draft': {'number': number, 'items': [{'name': 'QA'}]}}

    with client(tmp_path, classify, recognize) as c:
        path = upload(c, BASE, HEADERS, photos)
        batch_dir = tmp_path / 'batches' / Path(path).name
        # Leave the original available during classification, then make it
        # temporarily unreadable before the group can be materialized.
    moved = []

    def classify_with_loss(data):
        result = classify(data)
        original = batch_dir / service._original_name(1)
        backup = tmp_path / 'interrupted-original'
        original.rename(backup)
        moved.append((original, backup))
        return result

    with client(tmp_path, classify_with_loss, recognize) as c:
        c.post(path + '/recognize', json=CONSENT).raise_for_status()
        partial = poll(c, path, HEADERS, 'partial')
        first, second = partial['groups']
        assert first['status'] == 'failed' and second['status'] == 'completed'
        assert calls == ['QA-BLUE']
        original, backup = moved[0]
        backup.rename(original)
    with client(tmp_path, classify_with_loss, recognize) as c:
        c.post(path + '/recognize', json=CONSENT).raise_for_status()
        finished = poll(c, path, HEADERS, 'completed')
        assert [g['invoice_id'] for g in finished['groups']] == [first['invoice_id'], second['invoice_id']]
        assert calls == ['QA-BLUE', 'QA-RED']
