"""Automatic invoice catalog integration using only local synthetic data."""
from collections import Counter

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.invoice_catalog import load_catalog, match_invoice_row, search_candidates
from app.invoice_service import create_app
from test_invoice_batch_service import API, CONSENT, HEADERS, draft, manifest, photo, upload, wait


ROWS = [
    ('A', 'S-100', 'Стойка стальная 100 мм'),
    ('B', 'S-200', 'Стойка стальная 200 мм'),
    ('C', 'S-300', 'Стойка алюминиевая 200 мм'),
    ('D', 'S-200', 'Полка стальная 200 мм'),
    ('E', 'S-400', 'Фланец'),
    ('F', 'S-500', 'Фланец'),
    ('G', '', 'Металлическая муфта'),
    ('H', '', 'Арматура АБ/12'),
]


def workbook(path, rows=ROWS):
    book = Workbook()
    book.active.append(['Код', 'Артикул', 'Наименование', 'Базовая ед. изм.'])
    for row in rows:
        book.active.append([*row, 'шт'])
    book.save(path)


def test_exact_ambiguous_and_conservative_family_ranking(tmp_path):
    path = tmp_path / 'catalog.xlsx'
    workbook(path, [*ROWS, ROWS[0], ('X', 'CONFLICT-1', 'Гайка'), ('X', 'CONFLICT-2', 'Винт')])
    catalog = load_catalog(path)

    def result(query):
        match = match_invoice_row(catalog, query)
        return match['status'], [row['code'] for row in match['candidates']]

    assert result('  СТОЙКА   стальная 100 мм ') == ('exact', ['A'])
    assert result('S-100') == ('exact', ['A'])
    assert result('S-200') == ('ambiguous', ['B', 'D'])
    assert result('Фланец') == ('ambiguous', ['E', 'F'])
    assert result('CONFLICT-1') == ('ambiguous', ['X'])
    assert result('Стойки стальные 20 см') == ('approximate', ['B', 'C', 'A'])
    assert result('Стойки S-100 стальные') == ('approximate', ['A', 'B', 'C'])
    assert result('Стойки S-100 стальные 200 мм') == ('approximate', ['B', 'C', 'A'])
    assert result('Муфта стальная 200 мм') == ('approximate', ['G'])  # «Металлическая муфта»
    assert result('Металлическая стойка') == ('approximate', ['A', 'B', 'C'])  # head noun, not descriptor
    assert result('Стойки S-100 стальные. Страна происхождения: Китай') == ('approximate', ['A', 'B', 'C'])
    assert result('Шестерня стальная') == ('no_match', [])
    assert result('Арматура АБ-12')[0] == 'approximate'  # do not erase identifier punctuation
    assert result('[неразборчиво]') == ('no_match', [])


SUPPLIER_ROWS = [
    ('0000031798', 'Лоток 50×50 L3000 (35020)'),
    ('0000031799', 'Лоток 100×50 L3000 (35021)'),
    ('0000013920', 'Труба жесткая оцинкованная о16*1*3000мм (6008-16L3)'),
    ('0000028480', 'Муфта металлорукав-коробка (KIT6014-2020)'),
    ('0000028479', 'Муфта металлорукав-коробка (KIT6014-20A)'),
    ('0000014911', 'KIT6014-1616 Муфта металлорукав-коробка'),
    ('0000019460', 'Болт М16×50 оцинкованный'),
    ('0000019461', 'Болт М12×40 оцинкованный'),
    ('0000020001', 'Гайка М16 оцинкованная'),
    ('0000020002', 'Шайба кузовная M8, горячеоцинкованная, арт. CM120800HDZ'),
    ('0000031802', 'Крышка лотка осн. 50 L3000'),
    ('0000031803', 'Крышка лотка осн.100 L3000'),
]


def test_supplier_article_inside_name(tmp_path):
    """Supplier invoices lead with the article and trail «Страна происхождения»."""
    path = tmp_path / 'catalog.xlsx'
    workbook(path, [(code, code, name) for code, name in SUPPLIER_ROWS])
    catalog = load_catalog(path)

    def result(query):
        match = match_invoice_row(catalog, query)
        return match['status'], [row['code'][-5:] for row in match['candidates']], match['candidates']

    status, codes, rows = result('35020 Лоток 50х50 L3000.')
    assert (status, codes) == ('exact', ['31798'])
    assert 'exact_article' in rows[0]['reasons']
    assert result('6008-16L3 Труба жесткая оцинкованная #16x3000 мм. Страна происк.: Китай')[:2] == ('exact', ['13920'])
    status, codes, rows = result('КiТ6014-25А Монтажный комплект муфта металлорукав-коробка DN 20.M25x1.5')
    assert status == 'approximate' and sorted(codes) == ['14911', '28479', '28480']
    assert all('article_series' in row['reasons'] for row in rows)
    status, codes, _ = result('CMOS1650HDZ-88 Болт с полукруглой головкой и квадратным подголовком M16x50')
    assert status == 'approximate' and codes[0] == '19460'
    assert result('Лестничные лотки 100x50 L=3 м')[1][0] == '31799'
    assert result('СМ120800HDZ Шайба кузовная')[:2] == ('exact', ['20002'])  # Cyrillic look-alikes
    assert result('Гайки М16')[:2] == ('approximate', ['20001'])
    assert result('Шестерня')[:2] == ('no_match', [])
    assert result('35516 Крышка для лотка осн.50 L3000')[1][0] == '31802'
    assert result('35517 Крышка для лотка осн. 100 L3000')[1][0] == '31803'
    assert result('Товар (продукция) согласно приложения на 2 листах')[:2] == ('no_match', [])
    assert [row['code'] for row in search_candidates(catalog, 'лотки 50х50')] == ['0000031798']


def test_batch_matching_catalog_retry_and_review_edits_persist(tmp_path):
    hits = Counter()
    original_names = ['Стойка стальная 100 мм', 'Фланец', 'Стойки стальные 200 мм', 'Шестерня']

    def recognize(*_):
        hits['ocr'] += 1
        result = draft('SYN-123', rows=len(original_names))
        for row, name in zip(result['draft']['items'], original_names):
            row.update(name=name, material_id='model-invented', material_status='confirmed')
        return result

    location = tmp_path / 'catalog.xlsx'
    root = tmp_path / 'workspace'

    def client():
        return TestClient(create_app(storage_dir=root, catalog_path=location, ocr_sends_external=True,
                          ocr=recognize, classify_batch=lambda _: manifest([[0]]),
                          token=HEADERS['Authorization'].split()[1]), headers=HEADERS)

    with client() as c:
        batch_path = upload(c, [photo('blue')], key='automatic-catalog-fixture')
        c.post(batch_path + '/recognize', json=CONSENT).raise_for_status()
        group, = wait(c, batch_path, 'completed')['groups']
        path = f'{API}/{group["invoice_id"]}'
        card = c.get(path).raise_for_status().json()
        assert card['catalog_matching'] == {'status': 'unavailable', 'rows': []}
        original_revision = card['revision']
        original_ocr = card['ocr_suggestion']
        assert [row['name'] for row in original_ocr['items']] == original_names
        assert all('material_id' not in row and 'material_status' not in row for row in card['draft']['items'])

        workbook(location)
        card = c.get(path).raise_for_status().json()
        assert card['revision'] == original_revision
        assert card['catalog_matching']['status'] == 'ready'
        rows = card['catalog_matching']['rows']
        assert [row['line'] for row in rows] == [1, 2, 3, 4]
        assert [row['query'] for row in rows] == original_names
        assert [row['status'] for row in rows] == ['exact', 'ambiguous', 'approximate', 'no_match']
        assert rows[0]['candidates'][0]['code'] == 'A'
        assert rows[2]['candidates'][0]['code'] == 'B'
        assert card['approved_revision'] is None

        card['draft']['items'][0].update(name='Стойка стальная 200 мм', material_id='B', material_status='confirmed')
        edited = c.put(path, json={'revision': card['revision'], 'draft': card['draft']}).raise_for_status().json()
        assert edited['catalog_matching']['rows'][0]['candidates'][0]['code'] == 'B'
        assert edited['ocr_suggestion'] == original_ocr
        assert c.post(batch_path + '/recognize', json=CONSENT).raise_for_status().json()['status'] == 'completed'

    with client() as c:
        reopened = c.get(path).raise_for_status().json()
        assert reopened['draft'] == edited['draft']
        assert reopened['draft']['items'][0]['material_id'] == 'B'
        assert reopened['ocr_suggestion'] == original_ocr
        assert reopened['catalog_matching'] == edited['catalog_matching']
        assert reopened['revision'] == edited['revision']
        assert hits == {'ocr': 1}
        assert c.get(path, headers={'Authorization': 'Bearer different-tenant'}).status_code == 401


def test_confirmed_choice_recalled_on_later_drafts_only_when_current(tmp_path):
    name = 'Стойки стальные 200 мм'
    source_code = 'SUP-TEST-007'
    source_supplier = 'Supplier 1'
    path = tmp_path / 'catalog.xlsx'
    root = tmp_path / 'workspace'

    def write_catalog(rows=ROWS, attribute='geometry v1'):
        book = Workbook()
        book.active.append(['Код', 'Артикул', 'Наименование', 'Базовая ед. изм.', 'Спецификация'])
        for row in rows:
            book.active.append([*row, 'шт', attribute if row[0] == 'C' else None])
        book.save(path)

    def recognize(*_):
        result = draft('SYN-MEM')
        result['draft']['supplier'] = source_supplier
        result['draft']['items'][0].update(name=name, code=source_code, unit='шт')
        return result

    def client():
        return TestClient(create_app(storage_dir=root, catalog_path=path, ocr_sends_external=True,
                          ocr=recognize, token=HEADERS['Authorization'].split()[1]), headers=HEADERS)

    def recognized_card(c, color):
        created = c.post(API, content=photo(color), headers={'Content-Type': 'image/png'}).raise_for_status().json()
        url = f'{API}/{created["id"]}'
        card = c.post(url + '/recognize', json=CONSENT).raise_for_status().json()
        assert card['ocr_status'] == 'draft_ready', card
        return url, card

    write_catalog()
    with client() as c:
        first_path, first = recognized_card(c, 'red')
        second_path, second = recognized_card(c, 'cyan')
        # Merely displaying an approximate suggestion never learns it.
        assert first['catalog_matching']['rows'][0]['status'] == 'approximate'
        assert second['catalog_matching']['rows'][0]['status'] == 'approximate'
        first['draft']['items'][0].update(material_id='C', material_status='confirmed')
        saved = c.put(first_path, json={'revision': first['revision'], 'draft': first['draft']}).raise_for_status().json()
        assert saved['catalog_matching']['rows'][0]['status'] == 'approximate'
        assert saved['draft']['items'][0]['material_id'] == 'C'

    with client() as c:
        name = '  СТОЙКИ  стальные  200 мм '
        later_path, later = recognized_card(c, 'green')
        recalled = later['catalog_matching']['rows'][0]
        assert recalled['status'] == 'remembered'
        assert recalled['query'] == name
        assert [candidate['code'] for candidate in recalled['candidates']] == ['C']
        assert recalled['candidates'][0]['reasons'] == ['previously_confirmed_selection']
        assert 'material_id' not in later['draft']['items'][0]
        assert later['approved_revision'] is None

        for color, field, value in [('blue', 'name', 'Стойки стальные 100 мм'),
                                    ('yellow', 'code', 'SUP-TEST-008'), ('purple', 'unit', 'м')]:
            name = 'Стойки стальные 200 мм'
            changed_url, changed = recognized_card(c, color)
            changed['draft']['items'][0][field] = value
            corrected = c.put(changed_url, json={'revision': changed['revision'], 'draft': changed['draft']}
                              ).raise_for_status().json()
            assert corrected['catalog_matching']['rows'][0]['status'] != 'remembered'

        # An unverified dimension must not be learned even after explicit
        # selection, and the human's saved choice still survives.
        name = 'Стойки стальные 250 мм'
        incompatible_path, incompatible = recognized_card(c, 'pink')
        incompatible['draft']['items'][0].update(material_id='C', material_status='confirmed')
        selected = c.put(incompatible_path, json={'revision': incompatible['revision'], 'draft': incompatible['draft']}
                         ).raise_for_status().json()
        assert selected['draft']['items'][0]['material_id'] == 'C'
        assert recognized_card(c, 'orange')[1]['catalog_matching']['rows'][0]['status'] != 'remembered'

        write_catalog(rows=list(reversed(ROWS)))
        assert c.get(later_path).raise_for_status().json()['catalog_matching']['rows'][0]['status'] == 'remembered'
        write_catalog(attribute='geometry v2')  # even a hidden workbook attribute matters
        assert c.get(later_path).raise_for_status().json()['catalog_matching']['rows'][0]['status'] == 'approximate'
        write_catalog(rows=[*ROWS, ('C', 'S-ANOTHER', 'Полка стальная 200 мм')])
        conflict = c.get(later_path).raise_for_status().json()['catalog_matching']['rows'][0]
        assert conflict['status'] == 'approximate' and not any(hit['code'] == 'C' for hit in conflict['candidates'])
        write_catalog(rows=[row for row in ROWS if row[0] != 'C'])
        missing = c.get(later_path).raise_for_status().json()['catalog_matching']['rows'][0]
        assert missing['status'] == 'approximate' and not any(hit['code'] == 'C' for hit in missing['candidates'])


def test_database_memory_is_department_scoped_durable_and_follows_card_commit(tmp_path, net_on, monkeypatch):
    from app import config, settings_store
    from app.invoice_storage import DatabaseInvoiceStorage
    from app.main import app
    from app.net import gateway, invoices
    from test_hosted_invoices import BASE, _agent, _department

    monkeypatch.setenv('SUPPLY_INVOICE_STORAGE', 'database')
    monkeypatch.setattr(config, 'DATA_DIR', tmp_path / 'container-a')
    monkeypatch.setattr(config, 'openrouter_key', lambda: 'synthetic-unused')
    settings_store.set_many({'vision_model': 'synthetic/memory-test'})
    calls = Counter()

    def fake_vision(*_):
        calls['ocr'] += 1
        result = draft('SYN-DB-MEM')
        result['draft']['items'][0].update(name='Стойки стальные 200 мм', unit='шт')
        return result

    def no_provider(*_args, **_kwargs):
        raise AssertionError('Do not call an external provider')

    monkeypatch.setattr(invoices, '_recognize', fake_vision)
    monkeypatch.setattr(gateway, 'private_invoice_vision', no_provider)
    dept = _department('DB memory Supply', 'supply')
    _, _, owner = _agent('db-memory-owner', dept)
    _, _, peer = _agent('db-memory-peer', dept)
    _, _, other = _agent('db-memory-other', _department('DB memory other', 'supply'))
    catalog = tmp_path / 'catalog.xlsx'
    workbook(catalog)

    def recognized_card(c, auth, color):
        created = c.post(BASE + API, content=photo(color), headers={**auth, 'Content-Type': 'image/png'}
                         ).raise_for_status().json()
        url = f'{BASE}{API}/{created["id"]}'
        card = c.post(url + '/recognize', headers=auth, json=CONSENT).raise_for_status().json()
        assert card['ocr_status'] == 'draft_ready', card
        return url, card

    invoices._workspace.cache_clear()
    try:
        with TestClient(app) as c:
            for auth in (owner, other):
                c.put(BASE + '/api/catalog', headers={**auth, 'Content-Type': invoices.XLSX},
                      content=catalog.read_bytes()).raise_for_status()
            first_url, first = recognized_card(c, owner, 'red')
            later_url, later = recognized_card(c, peer, 'green')
            other_url, foreign = recognized_card(c, other, 'blue')
            assert all(card['catalog_matching']['rows'][0]['status'] == 'approximate' for card in (first, later, foreign))
            first['draft']['items'][0].update(material_id='C', material_status='confirmed')
            request = {'revision': first['revision'], 'draft': first['draft']}

            def fail_save(_self, operation):
                if operation == 'write_card':
                    raise OSError('Injected rollback before commit')

            with monkeypatch.context() as context:
                context.setattr(DatabaseInvoiceStorage, '_before_commit', fail_save)
                assert c.put(first_url, headers=owner, json=request).status_code == 503
            assert c.get(later_url, headers=peer).raise_for_status().json()['catalog_matching']['rows'][0]['status'] == 'approximate'
            confirmed = c.put(first_url, headers=owner, json=request).raise_for_status().json()
            assert confirmed['draft']['items'][0]['material_id'] == 'C'
        invoices._workspace.cache_clear()
        monkeypatch.setattr(config, 'DATA_DIR', tmp_path / 'container-b')
        with TestClient(app) as c:
            recalled = c.get(later_url, headers=peer).raise_for_status().json()
            assert recalled['catalog_matching']['rows'][0]['status'] == 'remembered'
            assert recalled['catalog_matching']['rows'][0]['candidates'][0]['code'] == 'C'
            assert recalled['draft'] == later['draft'] and recalled['revision'] == later['revision']
            assert c.get(later_url, headers=other).status_code == 404
            isolated = c.get(other_url, headers=other).raise_for_status().json()
            assert isolated['catalog_matching']['rows'][0]['status'] == 'approximate'
            assert calls == {'ocr': 3}
    finally:
        invoices._workspace.cache_clear()
