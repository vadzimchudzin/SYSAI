"""Local, synthetic regression checks for automatic hosted Supply."""
from fastapi.testclient import TestClient

from app import config
from app import invoice_service
from app.net import invoices
from test_hosted_invoices import BASE, _agent, _catalog, _department


def test_rejected_catalog_preserves_prior_bytes(tmp_path, net_on, monkeypatch):
    from app.main import app

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    _, _, auth = _agent("qa-catalog-preservation", _department("QA catalog limits", "supply"))
    url = BASE + "/api/catalog"
    headers = {**auth, "Content-Type": invoices.XLSX}
    valid = _catalog("KEEP")
    with TestClient(app) as client:
        assert client.put(url, headers=headers, content=valid).status_code == 200
        stored, = tmp_path.rglob("catalog.xlsx")
        for invalid in (b"not a workbook", valid[:len(valid) // 2]):
            response = client.put(url, headers=headers, content=invalid)
            assert response.status_code == 422
            assert stored.read_bytes() == valid
            assert list(stored.parent.glob("*.xlsx")) == [stored]


def test_hosted_raw_body_limits_without_content_length(tmp_path, net_on, monkeypatch):
    from app.main import app

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(invoices, "MAX_CATALOG", 32)
    monkeypatch.setattr(invoice_service, "MAX_PHOTO", 32)
    _, _, auth = _agent("qa-stream-limits", _department("QA body limits", "supply"))
    with TestClient(app) as client:
        for method, path, mime in (("PUT", "/api/catalog", invoices.XLSX),
                                   ("POST", "/api/invoices", "image/png")):
            response = client.request(method, BASE + path, headers={**auth, "Content-Type": mime},
                                      content=iter((b"a" * 16, b"b" * 17)))
            assert "content-length" not in response.request.headers
            assert response.status_code == 413
        assert client.get(BASE + "/api/invoices", headers=auth).json() == {"invoices": []}
        assert not list(tmp_path.rglob("catalog.xlsx"))


def test_mcp_initialization_does_not_replace_bearer_auth(tmp_path, net_on, monkeypatch):
    from app.main import app

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    _, _, auth = _agent("qa-mcp-stateless", _department("QA MCP boundary", "supply"))
    with TestClient(app) as client:
        req = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        listing = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        for url in (BASE + "/mcp", "/api/invoices/catalog/mcp"):
            response = client.post(url, headers=auth, json=req)
            assert response.status_code == 200 and "result" in response.json()
            assert "mcp-session-id" not in response.headers
            assert client.post(url, json=listing).status_code == 401
            response = client.post(url, headers=auth, json=listing)
            assert response.status_code == 200 and response.json()["result"]["tools"]
            for value in (response.text, str(response.headers)):
                assert auth["Authorization"].split()[1] not in value


def test_ocr_consent_is_not_reused_for_second_photo(tmp_path, net_on, monkeypatch):
    import httpx
    from app import settings_store
    from app.main import app
    from app.net import gateway
    from test_hosted_invoices import _photo

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    payloads = []

    def provider(_url, *, json, headers, timeout):
        payloads.append(json)
        return httpx.Response(200, json={"choices": [{"message": {
            "content": '{"text":"synthetic OCR","draft":{"items":[]}}'}}]})

    monkeypatch.setattr(gateway.httpx, "post", provider)
    settings_store.set_many({"vision_model": "synthetic/test-vision"})
    _, _, auth = _agent("qa-per-photo-consent", _department("QA OCR consent", "supply"))
    collection = BASE + "/api/invoices"
    with TestClient(app) as client:
        def upload():
            return client.post(collection, headers={**auth, "Content-Type": "image/png"},
                               content=_photo()).raise_for_status().json()["id"]

        first, second = upload(), upload()
        assert first != second and not payloads
        def recognize(photo_id, **consent):
            return client.post(f"{collection}/{photo_id}/recognize", headers=auth,
                               json={"recognize": True, **consent})

        assert recognize(first, allow_external=True).status_code == 200
        assert recognize(second).status_code == 422
        assert recognize(second, allow_external=False).status_code == 422
        assert len(payloads) == 1
        assert recognize(second, allow_external=True).status_code == 200
        assert len(payloads) == 2
