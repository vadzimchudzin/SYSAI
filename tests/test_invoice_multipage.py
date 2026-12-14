"""Ordered original photos and atomic recognition; all provider replies are synthetic."""
import base64
from io import BytesIO
import json

from fastapi.testclient import TestClient
import httpx
from PIL import Image
import pytest

from app import config, invoice_service, invoice_vision, settings_store
from app.db import SessionLocal
from app.net import access, gateway
from app.net.models import NetSpend
from test_hosted_invoices import BASE, _agent, _department

AUTH = {"Authorization": "Bearer synthetic-invoice-test"}
LIST = "/api/invoices"
CONSENT = {"recognize": True, "allow_external": True}


def _photo(fmt, color):
    out = BytesIO()
    Image.new("RGB", (20, 12), color).save(out, format=fmt)
    return out.getvalue()


@pytest.fixture
def originals():
    return [(_photo("PNG", "black"), "image/png"), (_photo("JPEG", "white"), "image/jpeg")]


def _parts(originals):
    return [("pages", (f"{i}.photo", data, mime)) for i, (data, mime) in enumerate(originals, 1)]


def _client(tmp_path, **kwargs):
    return TestClient(invoice_service.create_app(storage_dir=tmp_path / "invoices", catalog_path=None,
                                                 token="synthetic-invoice-test", **kwargs), headers=AUTH)


def _proposal():
    row = {"name": "Part A", "unit": "pcs", "quantity": "1", "unit_price": "2", "total": "2"}
    return {"pages": [{"page": 1, "text": "first page"}, {"page": 2, "text": "second page"}],
            "draft": {"number": "INV-42", "date": "2026-01-31", "supplier": "Synthetic Supplier",
                      "currency": "BYN", "total": "4", "items": [row, dict(row)]},
            "warnings": ["Synthetic page warning"]}


def test_upload_order_persistence_and_legacy_original(tmp_path, originals):
    c = _client(tmp_path)
    upload = c.post(LIST + "/pages", files=_parts(originals))
    assert upload.status_code == 201
    card = upload.json()
    path = LIST + "/" + card["id"]
    assert card["pages"] == [{"page": i, "mime": mime} for i, (_, mime) in enumerate(originals, 1)]
    assert card["mime"] == "image/png"
    assert len(c.get(LIST).json()["invoices"]) == 1

    c = _client(tmp_path)
    assert c.get(path).json()["pages"] == card["pages"]
    for page, (data, mime) in enumerate(originals, 1):
        result = c.get(f"{path}/original/{page}")
        assert result.content == data and result.headers["content-type"] == mime
    assert c.get(path + "/original").content == originals[0][0]
    assert c.get(path + "/original/0").status_code == 404
    assert c.get(path + "/original/3").status_code == 404

    photo, mime = originals[0]
    single = c.post(LIST, content=photo, headers={"Content-Type": mime}).raise_for_status().json()
    # Simulate a previously stored card without the additive pages key.
    metadata = tmp_path / "invoices" / single["id"] / "card.json"
    old = json.loads(metadata.read_text())
    del old["pages"]
    metadata.write_text(json.dumps(old))
    legacy = LIST + "/" + single["id"]
    assert c.get(legacy).json()["pages"] == [{"page": 1, "mime": mime}]
    assert c.get(legacy + "/original/1").content == photo


def test_upload_limits_invalid_mime_and_incomplete_multipart_leave_no_invoice(tmp_path, originals, monkeypatch):
    c = _client(tmp_path)
    route = LIST + "/pages"
    assert c.post(route, files=_parts(originals[:1])).status_code == 422
    assert c.post(route, files=_parts(originals * 3)).status_code == 413
    assert c.post(route, files=_parts([originals[0], (b"fake", "image/jpeg")])).status_code == 415
    assert c.post(route, files=_parts([originals[0], (originals[0][0], "image/jpeg")])).status_code == 415
    assert c.post(route, files=[*_parts(originals), ("note", (None, "not a photo"))]).status_code == 422
    request = c.build_request("POST", route, files=_parts(originals))
    complete = request.read()
    assert c.post(route, content=complete[:-5], headers={"Content-Type": request.headers["Content-Type"]}).status_code == 400

    with monkeypatch.context() as patch:
        patch.setattr(invoice_service, "MAX_PHOTO", len(originals[0][0]))
        assert c.post(route, files=_parts(originals)).status_code == 413
    with monkeypatch.context() as patch:
        patch.setattr(invoice_service, "MAX_PAGE_BYTES", sum(len(data) for data, _ in originals) - 1)
        assert c.post(route, files=_parts(originals)).status_code == 413
    assert c.get(LIST).json() == {"invoices": []}
    assert list((tmp_path / "invoices").iterdir()) == []


def test_upload_write_failure_hides_group_and_removes_partial_originals(tmp_path, originals, monkeypatch):
    c = _client(tmp_path)
    write = invoice_service._write

    def fail_second_page(path, data):
        if path.name == "original-2":
            assert (path.parent / "original").is_file()
            raise OSError("synthetic storage failure")
        return write(path, data)

    monkeypatch.setattr(invoice_service, "_write", fail_second_page)
    assert c.post(LIST + "/pages", files=_parts(originals)).status_code == 503
    assert c.get(LIST).json() == {"invoices": []}
    assert list((tmp_path / "invoices").iterdir()) == []


@pytest.mark.parametrize("reply", [
    '{"pages":[{"page":1,"text":"one","items":[]}],"draft":{}}',
    '{"pages":[{"page":1,"text":"one","items":[]},{"page":2,"text":"two"}],"draft":{}}',
    '{"pages":[],"pages":[{"page":1,"text":"one","items":[]},'
    '{"page":2,"text":"two","items":[]}],"draft":{}}',
])
def test_vision_rejects_incomplete_or_ambiguous_page_results(monkeypatch, originals, reply):
    monkeypatch.setattr(invoice_vision.settings_store, "get", lambda _: "synthetic/model")
    with pytest.raises(ValueError):
        invoice_vision.recognize_pages(originals, chat=lambda *args, **kwargs: reply)


@pytest.mark.parametrize("problem", ["missing", "reversed", "blank", "malformed_draft", "too_many_rows", "too_much_text"])
def test_incomplete_recognition_fails_atomically_and_can_retry(tmp_path, originals, problem):
    proposal = _proposal()
    if problem == "missing":
        proposal["pages"].pop()
    elif problem == "reversed":
        proposal["pages"].reverse()
    elif problem == "blank":
        proposal["pages"][1]["text"] = " "
    elif problem == "malformed_draft":
        proposal["draft"]["items"] = "not a list"
    elif problem == "too_many_rows":
        proposal["draft"]["items"] *= invoice_service.MAX_ITEMS
    else:
        proposal["pages"][1]["text"] = "a" * invoice_service.MAX_OCR_TEXT

    responses = iter((proposal, _proposal()))

    def grouped(pages):
        assert pages == originals
        return next(responses)

    def single(*_):
        pytest.fail("Grouped recognition must never fall back to a single image")

    c = _client(tmp_path, ocr=single, ocr_pages=grouped, ocr_sends_external=True)
    card = c.post(LIST + "/pages", files=_parts(originals)).raise_for_status().json()
    path = LIST + "/" + card["id"]
    response = c.post(path + "/recognize", json=CONSENT)
    for observation in (response, c.get(path)):
        failed = observation.raise_for_status().json()
        assert failed["ocr_status"] == "failed" and failed["ocr_error"] == "openrouter_failed"
        assert failed["ocr_text"] == "" and failed["ocr_suggestion"] is None
        assert failed["draft"] == {"items": []} and failed["revision"] == 1
    retry = c.post(path + "/recognize", json=CONSENT).raise_for_status().json()
    assert retry["ocr_status"] == "draft_ready"
    assert retry["revision"] == 2 and retry["approved_revision"] is None
    assert len(retry["draft"]["items"]) == 2


def test_group_recognition_preserves_existing_revision(tmp_path, originals):
    c = _client(tmp_path, ocr=lambda *_: None, ocr_pages=lambda _: _proposal(), ocr_sends_external=True)
    card = c.post(LIST + "/pages", files=_parts(originals)).raise_for_status().json()
    path = LIST + "/" + card["id"]
    draft = {"number": "User edit", "items": []}
    assert c.put(path, json={"revision": 1, "draft": draft}).raise_for_status().json()["revision"] == 2
    result = c.post(path + "/recognize", json=CONSENT).raise_for_status().json()
    assert result["ocr_suggestion"]["number"] == "INV-42"
    assert result["draft"] == draft and result["revision"] == 2
    assert c.put(path, json={"revision": 1, "draft": draft}).status_code == 409


def test_group_local_ocr_reads_each_page_in_order(tmp_path, originals):
    observed = []

    def local(data, mime, filename):
        observed.append((data, mime))
        return {"text": filename, "engine": "mock-local"}

    c = _client(tmp_path, ocr=local)
    card = c.post(LIST + "/pages", files=_parts(originals)).raise_for_status().json()
    assert observed == []
    result = c.post(f"{LIST}/{card['id']}/recognize", json={"recognize": True}).raise_for_status().json()
    assert result["ocr_status"] == "text_ready"
    assert observed == originals
    assert result["ocr_text"] == "Страница 1 / 2\noriginal.png\n\nСтраница 2 / 2\noriginal.jpeg"


def test_hosted_group_uses_one_cabinet_vision_call_and_existing_guards(tmp_path, net_on, monkeypatch, originals):
    from app.main import app

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    _, agent_id, auth = _agent("qa-group-owner", _department("Group Supply", "supply"))
    _, _, outsider = _agent("qa-group-outsider", _department("Other Supply", "supply"))
    settings_store.set_many({"vision_model": "synthetic/group-vision"})
    calls = []

    def provider(url, *, json, headers, timeout):
        calls.append(json)
        return httpx.Response(200, json={"choices": [{"message": {"content": serialize_proposal()}}],
                                         "usage": {"cost": 0.17, "prompt_tokens": 40}})

    def serialize_proposal():
        reply = _proposal()
        rows = reply["draft"].pop("items")
        for page, row in zip(reply["pages"], rows, strict=True):
            page["items"] = [row]
        return json.dumps(reply)

    monkeypatch.setattr(gateway.httpx, "post", provider)
    route = BASE + LIST + "/pages"
    with TestClient(app) as c:
        assert c.post(route, files=_parts(originals)).status_code == 401
        card = c.post(route, headers=auth, files=_parts(originals)).raise_for_status().json()
        path = BASE + LIST + "/" + card["id"]
        assert c.get(path + "/original/2", headers=outsider).status_code == 404
        assert c.post(path + "/recognize", headers=outsider, json=CONSENT).status_code == 404
        assert c.post(path + "/recognize", headers=auth, json={"recognize": True}).status_code == 422
        assert not calls

        ready = c.post(path + "/recognize", headers=auth, json=CONSENT).raise_for_status().json()
        assert ready["ocr_status"] == "draft_ready" and ready["ocr_text"].endswith("second page")
        assert ready["draft"]["total"] == "4"
        assert [row["name"] for row in ready["draft"]["items"]] == ["Part A", "Part A"]
        assert len(calls) == 1 and calls[0]["model"] == "synthetic/group-vision"
        images = [part["image_url"]["url"] for part in calls[0]["messages"][1]["content"] if part["type"] == "image_url"]
        assert images == [f"data:{mime};base64,{base64.b64encode(data).decode()}" for data, mime in originals]
        c.post(path + "/recognize", headers=auth, json=CONSENT).raise_for_status()
        assert len(calls) == 1
        with SessionLocal() as session:
            spend = session.query(NetSpend).filter_by(agent_id=agent_id, skill="invoice-recognition").one()
            assert spend.cost == 0.17 and spend.tier == "vision"

        export = path + "/export?revision=2&format=json"
        assert c.get(export, headers=auth).status_code == 409
        assert c.post(path + "/approve", headers=auth, json={"revision": 2, "confirmed": True}).status_code == 200
        assert c.get(export, headers=auth).status_code == 200

        next_card = c.post(route, headers=auth, files=_parts(originals)).raise_for_status().json()
        retry = BASE + LIST + "/" + next_card["id"] + "/recognize"
        access.set_agent_access(agent_id, overrides={"models": {"budget_day_usd": 0.1}})
        assert c.post(retry, headers=auth, json=CONSENT).status_code == 429
        assert len(calls) == 1
