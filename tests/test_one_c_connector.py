"""Synthetic 1C HTTP service tests: no network, real HTTP client with mock transport."""
from base64 import b64encode
from io import BytesIO
import json

from fastapi.testclient import TestClient
import httpx
from openpyxl import Workbook, load_workbook
from PIL import Image
import pytest

from app import invoice_catalog, invoice_service as service, one_c_connector as connector

TOKEN = "connector-test-token-not-used-elsewhere"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SETTINGS = connector.OneCSettings(url="http://1c.example/base", token="secret-token")


def _settings(tmp_path, one_c=SETTINGS, catalog=True):
    catalog_path = tmp_path / "catalog.xlsx" if catalog else None
    if catalog_path is not None:
        book = Workbook()
        book.active.append(["Код", "Наименование", "Базовая ед. изм."])
        book.active.append(["OLD", "Старая позиция", "шт"])
        book.save(catalog_path)
    app = service.create_app(storage_dir=tmp_path / "private", catalog_path=catalog_path,
                             token=TOKEN, one_c=one_c)
    return TestClient(app, headers=AUTH), catalog_path


def _package(exchange_id):
    return {"format": connector.EXCHANGE_FORMAT, "version": connector.EXCHANGE_VERSION,
            "exchange_id": exchange_id.encode().hex().ljust(64, "0"),
            "source_document_id": "a" * 32, "revision": 1, "draft": {"items": []}}


def _photo():
    out = BytesIO()
    Image.new("RGB", (20, 12), "white").save(out, format="PNG")
    return out.getvalue()


def _approved_invoice(c):
    response = c.post("/api/invoices", headers={"Content-Type": "image/png"}, content=_photo())
    assert response.status_code == 201, response.text
    route = f"/api/invoices/{response.json()['id']}"
    draft = {"number": "INV-1", "date": "2026-01-01", "supplier": "Synthetic", "currency": "BYN", "total": "10",
             "items": [{"name": "Фитинг", "quantity": "1", "unit_price": "10", "total": "10",
                        "material_id": "OLD", "material_status": "confirmed"}]}
    assert c.put(route, json={"revision": 1, "draft": draft}).status_code == 200
    card = c.post(route + "/approve", json={"revision": 2, "confirmed": True}).json()
    assert card["review_status"] == "approved" and card["exchange1c_ready"] is True
    return route, card


def test_normalize_base_url_and_env_settings():
    assert connector.normalize_base_url(" http://srv/base/ ") == "http://srv/base"
    assert connector.normalize_base_url("https://srv/base/hs/sysai") == "https://srv/base"
    for bad in ("ftp://srv", "http://user:pass@srv/base", "http://srv/base?x=1", "not a url"):
        with pytest.raises(ValueError):
            connector.normalize_base_url(bad)
    settings = connector.settings_from_env({"SYSAI_1C_URL": "http://srv/base", "SYSAI_1C_TOKEN": "t"})
    assert settings.configured and settings.url == "http://srv/base"
    assert not connector.settings_from_env({"SYSAI_1C_URL": "bad"}).configured


def test_send_invoice_posts_envelope_and_maps_errors():
    requests = []

    def handler(request):
        requests.append(request)
        payload = json.loads(request.content)
        exchange_id = bytes.fromhex(payload["exchange_id"]).rstrip(b"\x00").decode()
        if exchange_id == "auth":
            return httpx.Response(401, json={"message": "bad token"})
        if exchange_id == "bad":
            return httpx.Response(400, json={"message": "Некорректный пакет обмена"})
        if exchange_id == "reject":
            return httpx.Response(422, json={"message": "Нет номенклатуры"})
        if exchange_id == "conflict":
            return httpx.Response(409, json={"message": "Другая ревизия"})
        return httpx.Response(201, json={"status": "created", "exchange_id": payload["exchange_id"],
                                         "document": {"ref": "1", "number": "00-1"}})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    result = connector.send_invoice(_package("ok"), settings=SETTINGS, client=client)
    assert result["status"] == "created" and result["document"]["number"] == "00-1"
    assert requests[0].url == "http://1c.example/base/hs/sysai/invoice"
    assert requests[0].headers["Authorization"] == "Bearer secret-token"
    for exchange_id, code in (("auth", "auth"), ("bad", "rejected"),
                              ("reject", "rejected"), ("conflict", "rejected")):
        with pytest.raises(connector.OneCError) as error:
            connector.send_invoice(_package(exchange_id), settings=SETTINGS, client=client)
        assert error.value.code == code
    with pytest.raises(connector.OneCError) as error:
        connector.send_invoice(_package("ok"), settings=connector.OneCSettings(), client=client)
    assert error.value.code == "not_configured"


def test_redirect_is_not_followed_and_token_not_forwarded():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://evil.example/steal"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    with pytest.raises(connector.OneCError):
        connector.send_invoice(_package("ok"), settings=SETTINGS, client=client)
    assert len(seen) == 1


def test_fetch_catalog_paginates_and_rejects_bad_pages():
    pages = {
        None: {"status": "ok", "items": [{"code": "A1", "name": "Фитинг", "unit": "шт", "gross_mass": "2.5", "net_mass": 0}],
               "next_cursor": "p2"},
        "p2": {"status": "ok", "items": [{"code": "B2", "name": "=HYPERLINK(1)", "unit": "шт"}]},
    }

    def handler(request):
        cursor = request.url.params.get("cursor")
        return httpx.Response(200, json=pages[cursor])

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    items = connector.fetch_catalog(settings=SETTINGS, client=client)
    assert [item["code"] for item in items] == ["A1", "B2"]
    assert items[0]["gross_mass"] == "2.5" and items[0]["net_mass"] == ""

    def empty(request):
        return httpx.Response(200, json={"status": "ok", "items": []})

    with pytest.raises(connector.OneCError) as error:
        connector.fetch_catalog(settings=SETTINGS, client=httpx.Client(
            transport=httpx.MockTransport(empty), follow_redirects=False))
    assert error.value.code == "invalid_catalog"

    def loop(request):
        return httpx.Response(200, json={"status": "ok", "items": [{"code": "A", "name": "B"}], "next_cursor": "same"})

    with pytest.raises(connector.OneCError) as error:
        connector.fetch_catalog(settings=SETTINGS, client=httpx.Client(
            transport=httpx.MockTransport(loop), follow_redirects=False))
    assert error.value.code == "invalid_response"

    def too_big(request):
        return httpx.Response(200, json={"status": "ok", "items": [{"code": "A", "name": "B"}] * 50000})

    with pytest.raises(connector.OneCError) as error:
        connector.fetch_catalog(settings=SETTINGS, client=httpx.Client(
            transport=httpx.MockTransport(too_big), follow_redirects=False))
    assert error.value.code == "invalid_catalog"


def test_fetch_catalog_allows_large_catalogs_and_rejects_endless_pages():
    def handler(request):
        cursor = int(request.url.params.get("cursor", "0"))
        next_cursor = str(cursor + 1) if cursor < 99 else None
        return httpx.Response(200, json={"status": "ok", "items": [{"code": f"C{cursor:04d}", "name": "Позиция"}],
                                         "next_cursor": next_cursor})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    assert len(connector.fetch_catalog(settings=SETTINGS, client=client)) == 100

    def endless(request):
        return httpx.Response(200, json={"status": "ok", "items": [{"code": "A", "name": "B"}], "next_cursor": "next"})

    with pytest.raises(connector.OneCError) as error:
        connector.fetch_catalog(settings=SETTINGS, client=httpx.Client(
            transport=httpx.MockTransport(endless), follow_redirects=False))
    assert error.value.code == "invalid_response"


def test_catalog_to_xlsx_keeps_formula_like_values_as_text(tmp_path):
    data = connector.catalog_to_xlsx([
        {"code": "=1+1", "name": "Фитинг", "unit": "шт", "gross_mass": "2.5", "net_mass": ""},
        {"code": "B2", "name": "=cmd|' /C calc'!A0", "unit": "шт", "gross_mass": "", "net_mass": ""},
    ])
    book = load_workbook(BytesIO(data))
    sheet = book.active
    assert sheet.cell(row=2, column=1).data_type != "f"
    assert sheet.cell(row=2, column=1).value == "=1+1"
    assert sheet.cell(row=3, column=3).data_type != "f"
    assert sheet.cell(row=3, column=3).value == "=cmd|' /C calc'!A0"
    path = tmp_path / "catalog.xlsx"
    path.write_bytes(data)
    assert invoice_catalog.catalog_import_summary(path)["records"] == 2
    loaded = invoice_catalog.load_catalog(path)
    rows = invoice_catalog.search_candidates(loaded, "Фитинг")
    assert rows and rows[0]["code"] == "=1+1"


def test_send_1c_requires_approved_package_and_records_result(tmp_path, monkeypatch):
    c, _ = _settings(tmp_path)
    route, card = _approved_invoice(c)
    sent = []

    def fake_send(package, *, settings):
        sent.append((package, settings.url, settings.token))
        return {"status": "created", "exchange_id": package["exchange_id"],
                "document": {"ref": "1", "number": "00-1"}, "message": ""}

    monkeypatch.setattr(connector, "send_invoice", fake_send)
    response = c.post(route + "/send-1c", json={"revision": 2})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["exchange_1c"]["status"] == "created"
    assert body["one_c"]["configured"] is True
    assert sent[0][0]["source_document_id"] == card["id"] and sent[0][1:] == ("http://1c.example/base", "secret-token")
    assert c.post(route + "/send-1c", json={"revision": 1}).status_code == 409
    assert c.post(route + "/send-1c", json={"revision": True}).status_code == 422
    assert c.post(route + "/send-1c", json={"revision": 2, "extra": 1}).status_code == 422

    def fail_send(package, *, settings):
        raise connector.OneCError("rejected", "1С отклонила: нет номенклатуры", status=422)

    monkeypatch.setattr(connector, "send_invoice", fail_send)
    failed = c.post(route + "/send-1c", json={"revision": 2})
    assert failed.status_code == 502 and "номенклатуры" in failed.json()["detail"]
    stored = c.get(route).json()["exchange_1c"]
    assert stored["status"] == "failed" and stored["code"] == "rejected"


def test_send_1c_not_configured_returns_503(tmp_path):
    c, _ = _settings(tmp_path, one_c=connector.OneCSettings())
    route, _ = _approved_invoice(c)
    response = c.post(route + "/send-1c", json={"revision": 2})
    assert response.status_code == 503 and "не настроен" in response.json()["detail"]


def test_catalog_from_1c_replaces_catalog_and_keeps_search(tmp_path, monkeypatch):
    c, catalog_path = _settings(tmp_path)

    def fake_fetch(*, settings):
        assert settings.url == "http://1c.example/base"
        return [{"code": "NEW1", "name": "Новый фитинг", "unit": "шт", "gross_mass": "1.25", "net_mass": ""}]

    monkeypatch.setattr(connector, "fetch_catalog", fake_fetch)
    response = c.post("/api/catalog/1c")
    assert response.status_code == 200, response.text
    assert response.json()["items"] == 1 and response.json()["summary"]["records"] == 1
    found = c.get("/api/catalog", params={"query": "Новый"}).json()
    assert found["candidates"][0]["code"] == "NEW1"
    assert c.get("/api/catalog", params={"query": "Старая"}).json()["candidates"] == []
    assert catalog_path.exists()


def test_catalog_from_1c_errors_when_unconfigured_or_no_catalog(tmp_path, monkeypatch):
    c, _ = _settings(tmp_path, one_c=connector.OneCSettings())
    assert c.post("/api/catalog/1c").status_code == 503
    c2, _ = _settings(tmp_path / "nocatalog", catalog=False)
    monkeypatch.setattr(connector, "fetch_catalog", lambda **_: [{"code": "A", "name": "B"}])
    response = c2.post("/api/catalog/1c")
    assert response.status_code == 503 and "не настроен" in response.json()["detail"]


def test_hosted_workspace_catalog_route_uses_same_validated_write(tmp_path, monkeypatch):
    """The local workspace route rejects an oversized/broken workbook before replacing the catalog."""
    c, catalog_path = _settings(tmp_path)
    before = catalog_path.read_bytes()
    monkeypatch.setattr(connector, "catalog_to_xlsx", lambda items: b"not an xlsx")
    monkeypatch.setattr(connector, "fetch_catalog", lambda **_: [{"code": "A", "name": "B"}])
    assert c.post("/api/catalog/1c").status_code == 422
    assert catalog_path.read_bytes() == before
