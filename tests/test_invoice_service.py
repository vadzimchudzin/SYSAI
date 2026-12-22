"""Local synthetic fixtures only: no personal documents, network, model or production DB."""
from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
import stat
import time

from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image
import pytest

from app import invoice_service as service

TOKEN = "prototype-test-token-not-used-elsewhere"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def photo():
    out = BytesIO()
    Image.new("RGB", (20, 12), "white").save(out, format="PNG")
    return out.getvalue()


def client(tmp_path, **overrides):
    cfg = {"storage_dir": tmp_path / "private", "catalog_path": None, "token": TOKEN}
    return TestClient(service.create_app(**{**cfg, **overrides}), headers=AUTH)


def upload(c, photo):
    response = c.post("/api/invoices", headers={"Content-Type": "image/png"}, content=photo)
    assert response.status_code == 201, response.text
    result = response.json()
    return f"/api/invoices/{result['id']}", result


def call(c, name, arguments, request_id=2):
    return c.post("/mcp", json={"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}}).json()


def text_result(payload):
    return json.loads(payload["result"]["content"][0]["text"])


def test_auth_required_on_shell_original_list_export_and_mcp(tmp_path, photo):
    good = client(tmp_path)
    path, card = upload(good, photo)
    bad = TestClient(good.app)
    for url in ("/", "/api/invoices", path, path + "/original", path + "/export?revision=1&format=csv", "/api/catalog?query=bolt"):
        assert bad.get(url).status_code == 401
    assert bad.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    assert bad.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
    basic = b64encode(f"invoice:{TOKEN}".encode()).decode()
    workspace = bad.get("/", headers={"Authorization": f"Basic {basic}"})
    assert workspace.status_code == 200
    assert 'не предназначены для загрузки в 1с' in workspace.text.lower()
    assert "frame-ancestors 'none'" in workspace.headers['content-security-policy']
    assert '__INVOICE_NONCE__' not in workspace.text
    assert workspace.headers['cache-control'] == 'no-store'
    assert good.get(path + "/original").content == photo
    assert good.get(path + "/original", headers={"Origin": "https://other.test"}).status_code == 403
    assert good.put(path, json={"revision": 1, "draft": {}}, headers={"Origin": "null"}).status_code == 403
    assert good.get(path, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert good.get("/api/invoices/not-a-document/original").status_code == 404
    assert good.get("/api/invoices/" + "f"*32).status_code == 404
    assert good.get("/api/invoices/original").status_code == 404
    assert card["id"] in path


def test_explicit_local_mode_needs_real_loopback_peer_host_and_no_proxy(tmp_path):
    app = service.create_app(storage_dir=tmp_path / "private", catalog_path=None, local_dev=True)
    local = TestClient(app, base_url="http://127.0.0.1:8085", client=("127.0.0.1", 12345))
    assert local.get("/").status_code == 200
    assert local.get("/", headers={"Host": "rebound.example"}).status_code == 401
    assert local.get("/", headers={"X-Forwarded-For": "10.1.2.3"}).status_code == 401
    remote = TestClient(app, base_url="http://127.0.0.1:8085", client=("10.1.2.3", 12345))
    assert remote.get("/").status_code == 401
    default = service.create_app(storage_dir=tmp_path / "locked", catalog_path=None)
    assert TestClient(default, base_url="http://localhost", client=("::1", 52)).get("/").status_code == 401


def test_rejects_storage_in_checkout_and_open_permissions(tmp_path):
    with pytest.raises(ValueError, match="outside"):
        service.create_app(storage_dir=Path(service.__file__).parent, catalog_path=None)
    open_directory = tmp_path / "open"
    open_directory.mkdir(mode=0o755)
    with pytest.raises(ValueError, match="private"):
        service.create_app(storage_dir=open_directory, catalog_path=None)


def test_upload_limits_and_errors_before_creating_document(tmp_path, photo, monkeypatch):
    c = client(tmp_path)
    route = "/api/invoices"
    assert c.post(route, headers={"Content-Type": "application/pdf"}, content=b'%PDF').status_code == 415
    assert c.post(route, headers={"Content-Type": "image/png"}, content=b'<svg/>').status_code == 415
    assert c.post(route, headers={"Content-Type": "image/jpeg"}, content=photo).status_code == 415
    assert c.post(route, headers={"Content-Type": "image/png"}, content=photo[:24]).status_code == 415
    monkeypatch.setattr(service, "MAX_PIXELS", 239)
    assert c.post(route, headers={"Content-Type": "image/png"}, content=photo).status_code == 413
    monkeypatch.setattr(service, "MAX_PHOTO", 10)
    assert c.post(route, headers={"Content-Type": "image/png"}, content=photo).status_code == 413
    assert c.post(route, headers={"Content-Type": "image/png"}, content=iter([photo[:6], photo[6:]])).status_code == 413
    assert c.get(route).json() == {"invoices": []}
    assert list((tmp_path / "private").iterdir()) == []


def test_mock_ocr_is_explicit_truthful_idempotent_and_persisted(tmp_path, photo):
    observed = []

    def ocr(data, mime, filename):
        observed.append((len(data), mime, filename))
        if len(observed) == 1:
            raise OSError("private stack trace")
        return {"text": "  Строка из фото  ", "engine": "mock-test", "warnings": ["Сверьте оригинал"],
                "word_count": 5, "low_confidence_words": 3, "rotation_degrees": 90}

    c = client(tmp_path, ocr=ocr)
    path, initial = upload(c, photo)
    assert initial["ocr_status"] == "ready"
    assert not observed
    assert c.post(path + "/recognize", json={"recognize": 1}).status_code == 422
    assert not observed
    failed = c.post(path + "/recognize", json={"recognize": True}).json()
    assert failed["ocr_status"] == "failed"
    assert failed["ocr_text"] == "" and "private stack trace" not in str(failed)
    recognized = c.post(path + "/recognize", json={"recognize": True}).json()
    assert recognized["ocr_status"] == "text_ready"
    assert recognized["ocr_text"] == "Строка из фото"
    assert recognized["ocr_engine"] == "mock-test"
    assert recognized["ocr_warnings"] == ["Сверьте оригинал"]
    assert recognized["ocr_quality"] == {"word_count": 5, "low_confidence_words": 3, "rotation_degrees": 90}
    assert recognized["draft"] == {"items": []}
    assert recognized["revision"] == 1
    assert c.post(path + "/recognize", json={"recognize": True}).json() == recognized
    assert observed == [(len(photo), "image/png", "original.png")] * 2
    reopened = client(tmp_path).get(path).json()
    assert reopened["ocr_text"] == recognized["ocr_text"]
    assert reopened["ocr_enabled"] is False
    assert reopened["draft"] == {"items": []}


def test_manual_review_confirmation_revision_and_both_generic_exports(tmp_path, photo):
    c = client(tmp_path)
    path, card = upload(c, photo)
    doc = card["id"]
    assert card["ocr_status"] == "unavailable"
    assert c.get("/api/invoices").json()["invoices"] == [{"id": doc, "number": None, "review_status": "needs_review"}]
    assert c.post(path + "/recognize", json={"recognize": True}).status_code == 503
    assert c.get(f"{path}/export?revision=1&format=json").status_code == 409
    assert c.post(path + "/approve", json={"revision": 1, "confirmed": True}).status_code == 422
    invoice = {"number": "ТТН-42", "date": "02.12.2026", "supplier": "=Testing supplier", "currency": "BYN", "total": "10,50",
               "items": [{"name": "Фитинг", "quantity": "1,5", "unit_price": "7", "total": "10,50"}]}
    bad = {**invoice, "items": [{**invoice["items"][0], "unit_price": 7.1}]}
    assert c.put(path, json={"revision": 1, "draft": bad}).status_code == 422
    assert c.put(path, json={"revision": 1, "draft": invoice, "approved_revision": 2}).status_code == 422
    saved = c.put(path, json={"revision": 1, "draft": invoice}).json()
    assert saved["revision"] == 2 and saved["review_status"] == "needs_review"
    assert not any(x["severity"] == "error" for x in saved["validation"]["issues"])
    assert c.put(path, json={"revision": 1, "draft": invoice}).status_code == 409
    assert c.post(path + "/approve", json={"revision": 2, "confirmed": False}).status_code == 422
    c = client(tmp_path)
    assert c.get(path).json()["draft"] == invoice
    assert c.get("/api/invoices").json()["invoices"] == [{"id": doc, "number": "ТТН-42", "review_status": "needs_review",
                                                        "supplier": "=Testing supplier", "total": "10,50", "currency": "BYN"}]
    assert c.post(path + "/approve", json={"revision": 2, "confirmed": True}).json()["review_status"] == "approved"
    c = client(tmp_path)
    assert c.get(path).json()["review_status"] == "approved"
    for fmt in ("csv", "json"):
        result = c.get(f"{path}/export?revision=2&format={fmt}")
        assert result.status_code == 200
        assert result.headers["x-invoice-export-type"] == "generic-not-1c"
        assert result.headers["content-disposition"].endswith(f'-generic.{fmt}"')
        if fmt == "json":
            assert result.json()["total"] == "10.50"
            assert result.json()["supplier"] == "=Testing supplier"
            assert result.json()["items"][0]["name"] == "Фитинг"
        else:
            assert "'=Testing supplier" in result.text
        mcp = text_result(call(c, "draft_export", {"document_id": doc, "revision": 2, "format": fmt}))
        assert "not a 1C import" in mcp["description"] and mcp["content"].encode() == result.content
    assert c.put(path, json={"revision": 2, "draft": {**invoice, "number": "ТТН-43"}}).json()["review_status"] == "needs_review"
    assert c.get(f"{path}/export?revision=2&format=json").status_code == 409
    assert c.get(f"{path}/export?revision=3&format=json").status_code == 409
    private = tmp_path / "private"
    for item, permissions in [(private, 0o700), (private / doc, 0o700), (private / doc / "original", 0o600), (private / doc / "card.json", 0o600)]:
        assert stat.S_IMODE(item.stat().st_mode) == permissions


def test_mcp_draft_list_pages_do_not_modify_saved_cards(tmp_path, photo, monkeypatch):
    monkeypatch.setattr(service, "MCP_DRAFT_PAGE", 2)
    c = client(tmp_path)
    ids = sorted(upload(c, photo)[1]["id"] for _ in range(3))
    first = text_result(call(c, "draft_list", {}))
    assert [row["id"] for row in first["invoices"]] == ids[:2]
    assert first["next_after_document_id"] == ids[1]
    next_page = text_result(call(c, "draft_list", {"after_document_id": first["next_after_document_id"]}))
    assert [row["id"] for row in next_page["invoices"]] == ids[2:]
    assert next_page["next_after_document_id"] is None
    assert all(c.get("/api/invoices/" + doc_id).json()["revision"] == 1 for doc_id in ids)


def test_mcp_contract_and_real_catalog_candidates(tmp_path, photo):
    workbook = Workbook()
    workbook.active.append(["Код", "Артикул", "Наименование", "Базовая ед. изм."])
    for i in range(1, 7):
        workbook.active.append([f"P-00{i}", f"A-{i}", "Фитинг", "шт"])
    workbook.active.append(["CONFLICT", "A-7", "Деталь A", "шт"])
    workbook.active.append(["CONFLICT", "A-8", "Деталь B", "кг"])
    path = tmp_path / 'catalog.xlsx'
    workbook.save(path)
    before = path.read_bytes()
    c = client(tmp_path, catalog_path=path)
    route, card = upload(c, photo)
    doc = card["id"]
    init = c.post('/mcp', json={'jsonrpc': '2.0', 'method': 'initialize', 'id': 1,
                                'params': {'protocolVersion': '2025-03-26'}}).json()
    assert init['result']['protocolVersion'] == '2025-03-26'
    assert c.post('/mcp', json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}).status_code == 202
    listing = c.post('/mcp', json={'jsonrpc': '2.0', 'method': 'tools/list', 'id': 1}).json()['result']['tools']
    assert {t['name']: t['inputSchema']['required'] for t in listing} == {
        'catalog_lookup': ['query'], 'draft_list': [], 'draft_read': ['document_id'], 'draft_validate': ['document_id'],
        'draft_export': ['document_id', 'revision', 'format']}
    assert text_result(call(c, 'draft_list', {})) == {
        'invoices': c.get('/api/invoices').json()['invoices'], 'next_after_document_id': None}
    assert call(c, 'draft_list', {'after_document_id': '../drafts'})['error']['code'] == -32602
    assert call(c, 'draft_list', {'department_id': 1})['error']['code'] == -32602
    assert call(c, 'draft_read', {})['error']['code'] == -32602
    assert call(c, 'draft_read', {'document_id': '../drafts'})['error']['code'] == -32602
    assert call(c, 'draft_read', {'document_id': 'f'*32})['result']['isError'] is True
    assert text_result(call(c, 'draft_read', {'document_id': doc}))['id'] == doc
    assert text_result(call(c, 'draft_validate', {'document_id': doc}))['issues']
    assert call(c, 'draft_export', {'document_id': doc, 'revision': 1, 'format': 'csv'})['result']['isError'] is True
    assert call(c, 'draft_export', {'document_id': doc, 'revision': 1, 'format': '1c'})['error']['code'] == -32602
    http = c.get('/api/catalog', params={'query': 'Фитинг'}).json()
    assert len(http['candidates']) == 4
    assert http == text_result(call(c, 'catalog_lookup', {'query': 'Фитинг'}))
    assert c.get('/api/catalog', params={'query': 'P-006'}).json()['candidates'][0]['code'] == 'P-006'
    assert c.get('/api/catalog', params={'query': 'not in catalog'}).json() == {'candidates': []}
    assert c.get(route).json()['draft'] == {'items': []}
    for code in ('UNKNOWN', 'CONFLICT'):
        bad_row = {'name': 'Фитинг из накладной', 'material_id': code, 'material_status': 'confirmed'}
        assert c.put(route, json={'revision': 1, 'draft': {'items': [bad_row]}}).status_code == 422
        assert c.get(route).json()['revision'] == 1
    selected = {'name': 'Фитинг из накладной', 'material_id': 'P-006', 'material_status': 'confirmed'}
    saved = c.put(route, json={'revision': 1, 'draft': {'items': [selected]}}).json()
    assert saved['draft']['items'] == [selected]
    assert client(tmp_path, catalog_path=path).get(route).json()['draft']['items'] == [selected]
    assert before == path.read_bytes()
    assert c.post('/mcp', headers={'Content-Type': 'application/json'}, content=b'{').json()['error']['code'] == -32700


def test_enabling_local_ocr_on_existing_card_and_empty_result(tmp_path, photo, monkeypatch):
    from app import invoice_ocr

    old = client(tmp_path)
    path, first = upload(old, photo)
    assert first['ocr_status'] == 'unavailable'
    calls = []

    def local_ocr(data, mime, filename):
        calls.append((data, mime, filename))
        return {'text': '', 'engine': 'local-mock', 'warnings': ['No readable text']}

    monkeypatch.setattr(invoice_ocr, 'recognize', local_ocr)
    monkeypatch.setenv('INVOICE_STORAGE', str(tmp_path / 'private'))
    monkeypatch.setenv('INVOICE_TOKEN', TOKEN)
    monkeypatch.setenv('INVOICE_LOCAL_OCR', '1')
    monkeypatch.delenv('INVOICE_CATALOG', raising=False)
    c = TestClient(service.create_from_env(), headers=AUTH)
    assert c.get(path).json()['ocr_status'] == 'ready'
    assert not calls
    result = c.post(path + '/recognize', json={'recognize': True}).json()
    assert calls == [(photo, 'image/png', 'original.png')]
    assert result['ocr_status'] == 'empty'
    assert result['ocr_text'] == '' and result['draft'] == {'items': []}
    assert result['ocr_warnings'] == ['No readable text']


def test_openrouter_consent_draft_prefill_validation_and_no_autoapproval(tmp_path, photo):
    calls = []

    def vision(data, mime, filename):
        calls.append((data, mime, filename))
        return {"text": "Invoice source", "engine": "openrouter:mock",
                "draft": {"number": "42", "date": "02.12.2026", "supplier": "Synthetic", "items": [{"name": "Кран", "quantity": "2,50",
                            "material_id": "invented catalog code", "material_status": "confirmed"}]},
                "validation": {"issues": []}, "reviewed": True, "warnings": ["Unclear totals"]}

    c = client(tmp_path, ocr=vision, ocr_sends_external=True)
    path, card = upload(c, photo)
    assert card["ocr_mode"] == "openrouter" and not calls
    for consent in ({"recognize": True}, {"recognize": True, "allow_external": 1}):
        assert c.post(path + "/recognize", json=consent).status_code == 422
    assert not calls
    result = c.post(path + "/recognize", json={"recognize": True, "allow_external": True}).json()
    assert calls == [(photo, "image/png", "original.png")]
    assert result["ocr_status"] == "draft_ready" and result["ocr_warnings"] == ["Unclear totals"]
    assert result["ocr_suggestion"] == result["draft"] == {
        "number": "42", "date": "2026-12-02", "supplier": "Synthetic", "items": [{"name": "Кран", "quantity": "2.50"}]}
    assert result["revision"] == result["ocr_prefilled_revision"] == 2
    assert result["review_status"] == "needs_review" and result["approved_revision"] is None
    assert any(issue["severity"] == "error" for issue in result["ocr_validation"]["issues"])
    assert c.get(path + "/export?revision=2&format=json").status_code == 409
    assert c.post(path + "/approve", json={"revision": 2, "confirmed": True}).status_code == 422
    assert client(tmp_path).get(path).json()["draft"] == result["draft"]
    c.post(path + "/recognize", json={"recognize": True, "allow_external": True})
    assert len(calls) == 1


def test_openrouter_preserves_manual_edits_and_reports_failure_without_provider_details(tmp_path, photo):
    state = {"fail": True}

    def vision(data, mime, filename):
        if state["fail"]:
            raise RuntimeError("do not disclose private provider details")
        return {"text": "Synthetic", "draft": {"number": "proposed", "items": []}, "warnings": []}

    c = client(tmp_path, ocr=vision, ocr_sends_external=True)
    path, _ = upload(c, photo)
    manual = {"number": "operator", "items": []}
    assert c.put(path, json={"revision": 1, "draft": manual}).status_code == 200
    consent = {"recognize": True, "allow_external": True}
    failed = c.post(path + "/recognize", json=consent).json()
    assert failed["ocr_status"] == "failed" and failed["ocr_error"] == "openrouter_failed"
    assert "private provider details" not in str(failed) and failed["draft"] == manual
    state["fail"] = False
    result = c.post(path + "/recognize", json=consent).json()
    assert result["draft"] == manual and result["revision"] == 2
    assert result["ocr_suggestion"]["number"] == "proposed"
    pristine, _ = upload(c, photo)
    result = c.post(pristine + "/recognize", json={**consent, "preserve_draft": True}).json()
    assert result["draft"] == {"items": []} and result["revision"] == 1
    assert result["ocr_suggestion"]["number"] == "proposed"


def test_ocr_enabled_prefers_openrouter_and_configured_runner_isolated(tmp_path, photo, monkeypatch):
    import subprocess
    import sqlite3
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import OperationalError

    database = tmp_path / "cabinet.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE settings (key TEXT, value TEXT)")
        conn.execute("INSERT INTO settings VALUES ('vision_model', 'synthetic-id')")
    url = f"sqlite:///file:{database}?mode=ro&uri=true"
    engine = create_engine(service._readonly_settings_url(url))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT value FROM settings")).scalar_one() == "synthetic-id"
        with pytest.raises(OperationalError):
            conn.execute(text("UPDATE settings SET value='changed'"))
    engine.dispose()
    with pytest.raises(ValueError, match="mode=ro"):
        service._readonly_settings_url(f"sqlite:///{database}")
    postgres = service._readonly_settings_url('postgresql://user:pw@localhost/testing?sslmode=require')
    assert 'default_transaction_read_only%3Don' in postgres and 'sslmode=require' in postgres

    observed = []

    def process(args, **kwargs):
        observed.append(kwargs)
        assert "invoice_vision.recognize" in args[2]
        assert "llm.record_cost = lambda" in args[2]
        return subprocess.CompletedProcess(args, 0, stdout=b'{"text":"provider stub","draft":{"number":"1"}}')

    monkeypatch.setattr(service.subprocess, 'run', process)
    monkeypatch.setenv('INVOICE_STORAGE', str(tmp_path / 'private'))
    monkeypatch.setenv('INVOICE_OCR_ENABLED', '1')
    monkeypatch.setenv('INVOICE_LOCAL_OCR', '1')
    monkeypatch.setenv('INVOICE_TOKEN', TOKEN)
    monkeypatch.setenv('INVOICE_SETTINGS_DATABASE_URL', url)
    monkeypatch.setenv('DATABASE_URL', 'must-not-be-inherited')
    monkeypatch.delenv('INVOICE_OCR_MODE', raising=False)
    monkeypatch.delenv('INVOICE_CATALOG', raising=False)
    c = TestClient(service.create_from_env(), headers=AUTH)
    path, result = upload(c, photo)
    assert result['ocr_mode'] == 'openrouter' and observed == []
    result = c.post(path + '/recognize', json={'recognize': True, 'allow_external': True}).json()
    assert result['ocr_text'] == 'provider stub' and result['draft']['number'] == '1'
    assert observed[0]['input'] == photo
    assert observed[0]['env']['DATABASE_URL'] == url
    assert observed[0]['env']['OPENROUTER_BASE_URL'] == 'https://openrouter.ai/api/v1'
    assert Path(observed[0]['env']['DATA_DIR']).is_dir() is False


def test_real_vision_adapter_uses_readonly_cabinet_setting_with_mock_http(tmp_path, photo, monkeypatch):
    import sqlite3

    cabinet = tmp_path / 'cabinet.db'
    with sqlite3.connect(cabinet) as conn:
        conn.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)')
        conn.executemany('INSERT INTO settings VALUES (?,?)', [
            ('vision_model', json.dumps('synthetic/cabinet-vision-model')),
            ('daily_budget_usd', '0'),
        ])
        conn.execute('CREATE TABLE llm_spend (id INTEGER PRIMARY KEY, day TEXT, model TEXT, cost REAL)')
    before = cabinet.read_bytes()
    # Run the actual isolated adapter and llm.chat. Replace its HTTP boundary
    # inside the child before any provider access can occur.
    stub = '''
import json, httpx
from app import llm

def fake_post(url, *, json, headers, timeout):
    assert url == 'https://openrouter.ai/api/v1/chat/completions'
    assert json['model'] == 'synthetic/cabinet-vision-model'
    assert json['messages'][1]['content'][1]['image_url']['url'].startswith('data:image/png;base64,')
    body = '{"text":"visible synthetic text", "draft":{"number":"MOCK-1","items":[]}, "warnings":[]}'
    return httpx.Response(200, json={"choices":[{"message":{"content":body},"finish_reason":"stop"}],"usage":{"cost":0.25}})

llm.httpx.post = fake_post
'''
    monkeypatch.setattr(service, '_VISION_CHILD', stub + service._VISION_CHILD)
    recognizer = service._configured_vision(f'sqlite:///file:{cabinet}?mode=ro&uri=true', 'synthetic-key')
    c = client(tmp_path, ocr=recognizer, ocr_sends_external=True)
    path, _ = upload(c, photo)
    card = c.post(path + '/recognize', json={'recognize': True, 'allow_external': True}).json()
    assert card['ocr_engine'] == 'openrouter:synthetic/cabinet-vision-model'
    assert card['ocr_text'] == 'visible synthetic text'
    assert card['draft'] == {'number': 'MOCK-1', 'items': []}
    assert card['review_status'] == 'needs_review'
    assert before == cabinet.read_bytes()


def _write_match_catalog(path, rows):
    workbook = Workbook()
    workbook.active.append(['Код', 'Наименование', 'Базовая ед. изм.'])
    for row in rows:
        workbook.active.append(row)
    workbook.save(path)


def _catalog_invoice(**selection):
    return {'number': 'CAT-1', 'date': '2026-01-01', 'supplier': 'Synthetic', 'currency': 'BYN', 'total': '10',
            'items': [{'name': 'Фитинг', 'quantity': '1', 'unit_price': '10', 'total': '10', **selection}]}


@pytest.mark.parametrize(('selection', 'error'), [
    ({'material_id': 'MATCH'}, 'unconfirmed_material_id'),
    ({'material_id': 'MATCH', 'material_status': 'needs_confirmation'}, 'unconfirmed_material_id'),
    ({'material_id': 'MISSING', 'material_status': 'confirmed'}, 'unknown or conflicting'),
    ({'material_id': 'CONFLICT', 'material_status': 'confirmed'}, 'unknown or conflicting'),
    ({'material_status': 'confirmed'}, 'confirmed_material_missing_id'),
])
def test_save_requires_explicit_and_valid_catalog_selection(tmp_path, photo, selection, error):
    catalog = tmp_path / 'catalog.xlsx'
    _write_match_catalog(catalog, [('MATCH', 'Фитинг', 'шт'), ('CONFLICT', 'Переходник', 'шт'),
                                   ('CONFLICT', 'Гайка', 'шт')])
    c = client(tmp_path, catalog_path=catalog)
    route, _ = upload(c, photo)
    res = c.put(route, json={'revision': 1, 'draft': _catalog_invoice(**selection)})
    assert res.status_code == 422 and error in res.json()['detail']
    assert c.get(route).json()['revision'] == 1
    assert c.get(route + '/export?revision=1&format=json').status_code == 409


@pytest.mark.parametrize('catalog_change', ['removed_code', 'conflicting_code', 'missing_catalog'])
def test_live_catalog_invalidates_use_of_saved_match_approval(tmp_path, photo, catalog_change):
    catalog = tmp_path / 'catalog.xlsx'
    _write_match_catalog(catalog, [('MATCH', 'Фитинг', 'шт')])
    c = client(tmp_path, catalog_path=catalog)
    route, original = upload(c, photo)
    matched = _catalog_invoice(material_id='MATCH', material_status='confirmed')
    saved = c.put(route, json={'revision': 1, 'draft': matched}).json()
    assert saved['validation']['items'][0]['material_id'] == 'MATCH'
    assert c.get('/api/catalog', params={'query': 'MATCH'}).json()['candidates'][0]['confirmed_material'] is None
    assert c.post(route + '/approve', json={'revision': 2, 'confirmed': True}).json()['review_status'] == 'approved'
    assert c.get(route + '/export?revision=2&format=json').json()['items'][0]['material_id'] == 'MATCH'

    ready = c.get(route + '/validate').json()
    assert (ready['revision'], ready['review_status'], ready['exchange1c_ready']) == (2, 'approved', True)

    if catalog_change == 'removed_code':
        _write_match_catalog(catalog, [('DIFFERENT', 'Фитинг', 'шт')])
    elif catalog_change == 'conflicting_code':
        _write_match_catalog(catalog, [('MATCH', 'Фитинг', 'шт'), ('MATCH', 'Фитинг с другим кодом', 'кг')])
    else:
        catalog.unlink()

    card = c.get(route).json()
    assert card['review_status'] == 'needs_review' and card['revision'] == 2
    assert card['exchange1c_ready'] is False
    assert c.get(route + '/export?revision=2&format=exchange1c').status_code == 409
    blocked_package = call(c, 'draft_export', {'document_id': original['id'], 'revision': 2, 'format': 'exchange1c'})
    assert blocked_package['result']['isError'] is True
    assert card['draft']['items'][0]['material_id'] == 'MATCH'  # retained only for correction
    assert card['validation']['items'][0]['material_id'] is None
    expected = 'catalog_unavailable' if catalog_change == 'missing_catalog' else 'catalog_code_unknown_or_conflicting'
    check = c.get(route + '/validate').json()
    assert (check['revision'], check['review_status'], check['exchange1c_ready']) == (2, 'needs_review', False)
    assert any(i['code'] == expected and i['severity'] == 'error' for i in check['issues'])
    assert c.get('/api/invoices').json()['invoices'][0]['review_status'] == 'needs_review'
    assert c.post(route + '/approve', json={'revision': 2, 'confirmed': True}).status_code == 422
    assert c.put(route, json={'revision': 2, 'draft': matched}).status_code in (422, 503)
    assert c.get(route + '/export?revision=2&format=json').status_code == 409
    mcp = call(c, 'draft_export', {'document_id': original['id'], 'revision': 2, 'format': 'csv'})
    assert mcp['result']['isError'] is True
    mcp_validate = text_result(call(c, 'draft_validate', {'document_id': original['id']}))
    assert mcp_validate == check

    cleared = c.put(route, json={'revision': 2, 'draft': _catalog_invoice(material_status='needs_confirmation')}).json()
    assert cleared['revision'] == 3 and cleared['approved_revision'] is None
    assert c.get(route + '/export?revision=2&format=json').status_code == 409
    assert c.get(route + '/export?revision=3&format=json').status_code == 409
    assert c.post(route + '/approve', json={'revision': 3, 'confirmed': True}).json()['review_status'] == 'approved'
    exported = c.get(route + '/export?revision=3&format=json')
    assert exported.headers['x-invoice-export-type'] == 'generic-not-1c'
    assert exported.json()['items'][0]['material_id'] is None
    assert exported.json()['items'][0]['material_status'] == 'needs_confirmation'


@pytest.mark.parametrize('status', [None, 'needs_confirmation', 'confirmed'])
def test_legacy_saved_approval_cannot_export_unverified_code(tmp_path, photo, status):
    # Create the on-disk shape written by a previous service version.
    c = client(tmp_path)
    route, original = upload(c, photo)
    path = tmp_path / 'private' / original['id'] / 'card.json'
    saved = json.loads(path.read_bytes())
    saved.update(draft=_catalog_invoice(material_id='LEGACY', material_status=status), approved_revision=1)
    path.write_text(json.dumps(saved), encoding='utf-8')
    card = c.get(route).json()
    assert card['review_status'] == 'needs_review'
    assert card['validation']['items'][0]['material_id'] is None
    assert c.post(route + '/approve', json={'revision': 1, 'confirmed': True}).status_code == 422
    assert c.get(route + '/export?revision=1&format=json').status_code == 409


def test_exchange_download_identity_matches_mcp_and_requires_current_approval(tmp_path, photo):
    catalog = tmp_path / 'catalog.xlsx'
    _write_match_catalog(catalog, [('MATCH', 'Фитинг', 'шт')])
    c = client(tmp_path, catalog_path=catalog)
    route, original = upload(c, photo)
    download = route + '/export'
    doc_id = original['id']
    assert original['exchange1c_ready'] is False
    matched = _catalog_invoice(material_id='MATCH', material_status='confirmed')
    saved = c.put(route, json={'revision': 1, 'draft': matched}).json()
    assert saved['revision'] == 2 and saved['exchange1c_ready'] is False
    params = {'revision': 2, 'format': 'exchange1c'}
    assert c.get(download, params=params).status_code == 409
    request_args = {'document_id': doc_id, **params}
    assert call(c, 'draft_export', request_args)['result']['isError'] is True
    assert c.post(route + '/approve', json={'revision': 2, 'confirmed': True}).json()['exchange1c_ready'] is True
    assert TestClient(c.app).get(download, params=params).status_code == 401

    response = c.get(download, params=params)
    assert response.status_code == 200 and response.headers['content-type'] == 'application/json'
    assert response.headers['x-invoice-export-type'] == 'exchange1c-requires-setup'
    filename = f'invoice-{doc_id}-r2-exchange1c.json'
    assert response.headers['content-disposition'] == f'attachment; filename="{filename}"'
    assert response.headers['cache-control'] == 'no-store'
    package = response.json()
    assert (package['format'], package['version']) == ('sysai.invoice.exchange', 1)
    assert package['source_document_id'] == doc_id and package['revision'] == 2
    assert package['document_intent'] == 'unposted'
    assert package['target_validation']['compatible_with_1c'] is False
    assert package['target_validation']['requires_configuration_mapping'] is True
    assert package['draft']['items'][0]['material_id'] == 'MATCH'
    assert len(package['exchange_id']) == 64

    c = client(tmp_path, catalog_path=catalog)
    assert c.get(download, params=params).content == response.content
    tools = c.post('/mcp', json={'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list'}).json()['result']['tools']
    export_tool = next(tool for tool in tools if tool['name'] == 'draft_export')
    assert export_tool['inputSchema']['properties']['format']['enum'] == ['json', 'csv', 'exchange1c']
    mcp_file = text_result(call(c, 'draft_export', request_args))
    assert mcp_file['filename'] == filename and mcp_file['content'].encode('utf-8') == response.content
    assert 'requires configuration' in mcp_file['description']
    assert c.put(route, json={'revision': 2, 'draft': {**matched, 'number': 'CAT-2'}}).json()['exchange1c_ready'] is False
    assert c.get(download, params=params).status_code == 409
    next_params = {**params, 'revision': 3}
    assert c.get(download, params=next_params).status_code == 409
    assert c.post(route + '/approve', json={'revision': 3, 'confirmed': True}).json()['exchange1c_ready'] is True
    next_package = c.get(download, params=next_params).json()
    assert next_package['source_document_id'] == doc_id and next_package['revision'] == 3
    assert next_package['exchange_id'] != package['exchange_id']


def test_one_unmatched_line_blocks_exchange_but_not_generic_exports(tmp_path, photo):
    catalog = tmp_path / 'catalog.xlsx'
    _write_match_catalog(catalog, [('MATCH', 'Фитинг', 'шт')])
    c = client(tmp_path, catalog_path=catalog)
    route, original = upload(c, photo)
    draft = _catalog_invoice(material_id='MATCH', material_status='confirmed')
    draft['total'] = '20'
    draft['items'] += _catalog_invoice(material_status='needs_confirmation')['items']
    assert c.put(route, json={'revision': 1, 'draft': draft}).status_code == 200
    card = c.post(route + '/approve', json={'revision': 2, 'confirmed': True}).json()
    assert card['review_status'] == 'approved' and card['exchange1c_ready'] is False
    for extension in ('json', 'csv'):
        generic = c.get(route + f'/export?revision=2&format={extension}')
        assert generic.status_code == 200 and generic.headers['x-invoice-export-type'] == 'generic-not-1c'
    params = {'revision': 2, 'format': 'exchange1c'}
    exchange = c.get(route + '/export', params=params)
    assert exchange.status_code == 422 and 'every line' in exchange.json()['detail']
    rpc = call(c, 'draft_export', {'document_id': original['id'], **params})['result']
    assert rpc['isError'] is True and 'every line' in rpc['content'][0]['text']


def test_card_matching_exposes_selected_catalog_mass(tmp_path, photo):
    catalog = tmp_path / 'catalog.xlsx'
    book = Workbook()
    book.active.append(['Код', 'Наименование', 'Базовая ед. изм.', 'Вес брутто', 'Вес нетто'])
    book.active.append(['MATCH', 'Фитинг', 'шт', 2.5, 2.25])
    book.save(catalog)
    c = client(tmp_path, catalog_path=catalog)
    route, original = upload(c, photo)
    draft = _catalog_invoice(material_id='MATCH', material_status='confirmed')
    assert c.put(route, json={'revision': 1, 'draft': draft}).status_code == 200
    card_path = tmp_path / 'private' / original['id'] / 'card.json'
    saved = json.loads(card_path.read_bytes())
    saved['ocr_suggestion'] = saved['draft']
    card_path.write_text(json.dumps(saved), encoding='utf-8')
    matching = {}
    for _ in range(100):
        matching = c.get(route).json()['catalog_matching']
        if matching['status'] == 'ready':
            break
        time.sleep(0.02)
    assert matching['status'] == 'ready'
    row = matching['rows'][0]
    assert row['selected'] == {'code': 'MATCH', 'article': '', 'name': 'Фитинг', 'unit': 'шт',
                               'gross_mass': '2.5', 'net_mass': '2.25'}
    assert row['candidates'][0]['gross_mass'] == '2.5'
