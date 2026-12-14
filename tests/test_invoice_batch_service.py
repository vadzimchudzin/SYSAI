"""Durable batch API tests. All images and Vision responses are synthetic."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from threading import Event
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app import invoice_service as service

API = "/api/invoices"
BATCHES = API + "/batches"
HEADERS = {"Authorization": "Bearer local-synthetic-batch-test"}
CONSENT = {"recognize": True, "allow_external": True}


def photo(color):
    buf = BytesIO()
    Image.new("RGB", (40, 30), color).save(buf, format="PNG")
    return buf.getvalue()


def files(*pages):
    return [("pages", (f"{i}.png", page, "image/png")) for i, page in enumerate(pages)]


def manifest(groups, *, duplicates=(), uncertain=(), review=False):
    return {"groups": [{"page_indices": entry, "requires_review": review} for entry in groups],
            "duplicates": list(duplicates), "uncertain": list(uncertain), "requires_review": review}


def draft(number, rows=1):
    return {"engine": "synthetic-vision", "draft": {"number": number, "supplier": "Synthetic Supplier",
            "date": "2026-01-31", "currency": "BYN", "total": str(rows),
            "items": [{"name": f"Synthetic item {n}", "quantity": "1", "unit_price": "1", "total": "1"}
                      for n in range(1, rows + 1)]}}


def workspace(root, classify=None, single=None, multiple=None):
    return TestClient(service.create_app(storage_dir=root, catalog_path=None,
                      token=HEADERS["Authorization"].split()[1], ocr=single, ocr_pages=multiple,
                      ocr_sends_external=True, classify_batch=classify), headers=HEADERS)


def upload(c, pages, key=None):
    res = c.post(BATCHES, files=files(*pages), headers={"Idempotency-Key": key} if key is not None else {})
    assert res.status_code == 201, res.text
    return BATCHES + "/" + res.json()["batch_id"]


def wait(c, path, status=None, **kwargs):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        batch = c.get(path, **kwargs).raise_for_status().json()
        if batch["status"] != "running":
            if status:
                assert batch["status"] == status, batch
            return batch
        time.sleep(0.01)
    pytest.fail("Batch worker did not finish")


def test_mixed_batch_async_results_preserve_order_and_full_table(tmp_path):
    main, other, annex = [photo(color) for color in ("red", "blue", "green")]
    entered, release = Event(), Event()
    hits = Counter()

    def classifier(pages):
        hits["classify"] += 1
        assert [data for data, _ in pages] == [annex, other, main, annex]
        entered.set()
        assert release.wait(10)
        return manifest([[2, 0], [1]], duplicates=[{"page_index": 3, "duplicate_of": 0}])

    def single(data, *_):
        hits["single"] += 1
        assert data == other
        return draft("TTN-2")

    def multiple(pages):
        hits["multiple"] += 1
        assert [data for data, _ in pages] == [main, annex]
        return {**draft("TN-1", rows=24), "pages": [{"page": 1, "text": "main"}, {"page": 2, "text": "annex"}]}

    root = tmp_path / "workspace"
    with workspace(root, classifier, single, multiple) as c, workspace(root, classifier, single, multiple) as other_c:
        path = upload(c, [annex, other, main, annex])
        assert hits == {}
        assert c.post(path + "/recognize", json={"allow_external": True}).status_code == 422
        assert c.post(path + "/recognize", json={"recognize": True}).status_code == 422
        assert hits == {}
        try:
            res = c.post(path + "/recognize", json=CONSENT)
            assert res.status_code == 202 and res.json()["status"] == "running"
            assert entered.wait(5)
            assert other_c.get(path).json()["status"] == "running"
            assert other_c.post(path + "/recognize", json=CONSENT).status_code == 202
            assert c.post(path + "/confirm", json={"groups": [[0, 2], [1, 3]]}).status_code == 409
            assert hits == {"classify": 1}
        finally:
            release.set()
        batch = wait(c, path, "completed")
        assert batch["duplicates"] == [{"page_index": 3, "duplicate_of": 0}]
        group, second = batch["groups"]
        assert group["page_indices"] == [2, 0] and second["page_indices"] == [1]
        card_path = API + "/" + group["invoice_id"]
        card = c.get(card_path).json()
        assert card["draft"]["number"] == "TN-1" and len(card["draft"]["items"]) == 24
        assert card["approved_revision"] is None
        assert c.get(card_path + "/export", params={"revision": card["revision"], "format": "json"}).status_code == 409
        assert c.get(card_path + "/original/1").content == main
        assert c.get(card_path + "/original/2").content == annex
        assert c.get(path + "/original/3").content == annex
        assert c.get(path + "/original/4").status_code == 404
        # Byte-identical data are retained in the upload, but extracted once.
        assert (root / group["invoice_id"] / "original-2").samefile(root / "batches" / batch["batch_id"] / "original")
        assert c.post(path + "/recognize", json=CONSENT).status_code == 200
        assert hits == {"classify": 1, "single": 1, "multiple": 1}


def test_uncertain_pages_require_exhaustive_confirmation_and_new_consent(tmp_path):
    pages = [photo("red"), photo("green"), photo("blue"), photo("red")]
    calls = []

    def classifier(_):
        calls.append("classify")
        return manifest([[0, 1]], duplicates=[{"page_index": 3, "duplicate_of": 0}],
                        uncertain=[{"page_index": 2, "reason": "Unreadable appendix reference"}], review=True)

    def single(data, *_):
        calls.append(data)
        return draft("Human-confirmed group")

    root = tmp_path / "workspace"
    with workspace(root, classifier, single) as c:
        path = upload(c, pages)
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        pending = wait(c, path, "needs_confirmation")
        assert pending["uncertain"][0]["page_index"] == 2
        assert pending["requires_review"] is True
        assert c.post(path + "/recognize", json=CONSENT).json()["status"] == "needs_confirmation"
        assert calls == ["classify"]
        assert c.get(API).json() == {"invoices": []}
        for rejected in ([[]], [[0], [1]], [[0], [1], [2, 0]], [[0], [1], [4]], [[False], [1], [2]]):
            assert c.post(path + "/confirm", json={"groups": rejected}).status_code == 422
        assert c.get(path).json() == pending

    with workspace(root, classifier, single) as c:
        assert c.get(BATCHES).json()["batches"] == [pending]
        accepted = {"groups": [[0], [1], [2]]}
        confirmed = c.post(path + "/confirm", json=accepted).raise_for_status().json()
        assert c.post(path + "/confirm", json=accepted).json() == confirmed
        assert confirmed["status"] == "uploaded" and not confirmed["requires_review"]
        assert c.post(path + "/recognize", json={"recognize": True}).status_code == 422
        assert calls == ["classify"]
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        wait(c, path, "completed")
    assert calls == ["classify", *pages[:3]]


def test_partial_retry_reuses_cards_and_classification_across_new_workspace(tmp_path):
    pages = [photo("red"), photo("green"), photo("blue")]
    hits = Counter()

    def classifier(_):
        hits["classify"] += 1
        return manifest([[0], [1], [2]])

    def single(data, *_):
        hits[data] += 1
        if data == pages[1] and hits[data] == 1:
            raise RuntimeError("Private synthetic provider response")
        return draft(f"Invoice {pages.index(data)}")

    root = tmp_path / "workspace"
    with workspace(root, classifier, single) as c:
        path = upload(c, pages)
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        partial = wait(c, path, "partial")
        assert [g["status"] for g in partial["groups"]] == ["completed", "failed", "completed"]
        assert "Private synthetic" not in str(partial)
    with workspace(root, classifier, single) as c:
        assert c.get(path).json() == partial
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        finished = wait(c, path, "completed")
        assert [g["invoice_id"] for g in finished["groups"]] == [g["invoice_id"] for g in partial["groups"]]
        assert len(c.get(API).json()["invoices"]) == 3
    assert hits == {"classify": 1, pages[0]: 1, pages[1]: 2, pages[2]: 1}


def test_interrupted_checkpoint_with_saved_draft_neither_resends_nor_duplicates(tmp_path):
    root = tmp_path / "workspace"
    image = photo("orange")
    with workspace(root, lambda _: manifest([[0]]), lambda *_: draft("Existing after checkpoint")) as c:
        path = upload(c, [image])
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        completed = wait(c, path, "completed")
    p = root / "batches" / completed["batch_id"] / "batch.json"
    # Simulate a process exit after publishing the card, before the manifest
    # changed its running group to completed. No process holds the flock.
    state = json.loads(p.read_text())
    state["status"] = state["groups"][0]["status"] = "running"
    service._write(p, json.dumps(state).encode())
    unexpected = []

    def no_call(*_):
        unexpected.append(True)
        raise RuntimeError

    with workspace(root, no_call, no_call) as c:
        recovered = c.get(BATCHES).json()["batches"][0]
        assert recovered["status"] == "failed" and recovered["error"] == "interrupted"
        assert recovered["groups"][0]["status"] == "failed"
        assert c.get(path).json() == recovered
        assert c.post(path + "/recognize", json={"recognize": True}).status_code == 422
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        assert wait(c, path, "completed") == completed
        assert len(c.get(API).json()["invoices"]) == 1
    assert unexpected == []


def test_idempotent_upload_concurrency_and_pagination(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "BATCH_LIST_LIMIT", 1)
    image = photo("red")
    root = tmp_path / "workspace"
    with workspace(root) as c, workspace(root) as d, ThreadPoolExecutor(2) as pool:
        a = pool.submit(upload, c, [image], "drop-synthetic-1")
        b = pool.submit(upload, d, [image], "drop-synthetic-1")
        assert a.result(10) == b.result(10)
        assert len(list((root / "batches").iterdir())) == 1
        collision = c.post(BATCHES, files=files(photo("blue")), headers={"Idempotency-Key": "drop-synthetic-1"})
        assert collision.status_code == 409
        assert c.post(BATCHES, files=files(image), headers={"Idempotency-Key": "bad key"}).status_code == 422
        upload(c, [image], "drop-synthetic-2")
        first = c.get(BATCHES).json()
        second = c.get(BATCHES, params={"after_batch_id": first["next_after_batch_id"]}).json()
        assert first["batches"][0]["batch_id"] != second["batches"][0]["batch_id"]
        assert second["next_after_batch_id"] is None


@pytest.mark.parametrize("rejection", ["count", "bytes", "photo", "bad-image"])
def test_batch_limits_leave_no_visible_originals(tmp_path, monkeypatch, rejection):
    image = photo("red")
    limits = {"count": ("MAX_BATCH_PAGES", 1), "bytes": ("MAX_BATCH_BYTES", len(image) * 2 - 1),
              "photo": ("MAX_PHOTO", len(image) - 1)}
    if rejection in limits:
        monkeypatch.setattr(service, *limits[rejection])
    with workspace(tmp_path / "workspace") as c:
        res = c.post(BATCHES, files=files(image, b"not PNG" if rejection == "bad-image" else image))
        assert res.status_code == (415 if rejection == "bad-image" else 413)
        assert c.get(BATCHES).json()["batches"] == []


def test_classification_overlap_fails_closed_and_retry_can_reclassify(tmp_path):
    calls = []

    def classifier(_):
        calls.append("classify")
        return manifest([[0, 1], [0]]) if len(calls) == 1 else manifest([[0], [1]])

    with workspace(tmp_path / "workspace", classifier, lambda *_: draft("Manual stub")) as c:
        path = upload(c, [photo("red"), photo("green")])
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        assert wait(c, path, "failed")["error"] == "classification_failed"
        assert c.get(API).json() == {"invoices": []}
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        wait(c, path, "completed")
    assert calls == ["classify", "classify"]


def hosted_classification(groups):
    payload = {"groups": [], "duplicates": [], "uncertain": []}
    for number, indices in groups:
        identity = {"document_type": "ТТН", "document_number": number, "supplier": "Synthetic Supplier", "date": "2026-01-31"}
        pages = [{"page_index": index, "role": "main" if position == 1 else "appendix", "observed_identity": identity,
                  "printed_page": position, "first_item_number": None, "evidence": "Synthetic identity observed on page"}
                 for position, index in enumerate(indices, 1)]
        payload["groups"].append({"identity": identity, "confidence": "high", "pages": pages})
    return payload


def fake_provider_response(content, cost=0):
    import httpx
    return httpx.Response(200, json={"model": "synthetic/vision", "usage": {"cost": cost},
                                    "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}]})


def test_hosted_mixed_batch_uses_real_adapters_with_mock_provider(tmp_path, net_on, monkeypatch):
    import base64

    from app import config, settings_store
    from app.main import app
    from app.net import gateway, invoices
    from test_hosted_invoices import _agent, _department

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    settings_store.set_many({"vision_model": "synthetic/vision"})
    owner_dept = _department("Mixed Batch", "supply")
    isolated_dept = _department("Other Batch", "supply")
    _, _, auth = _agent("qa-mixed-batch", owner_dept)
    _, _, isolated = _agent("qa-other-batch", isolated_dept)
    main, other, annex = [photo(color) for color in ("red", "blue", "green")]
    source_order = [annex, other, main]
    calls = []

    def provider(_, **kwargs):
        payload = kwargs["json"]
        content = payload["messages"][1]["content"]
        images = [base64.b64decode(part["image_url"]["url"].split(",", 1)[1])
                  for part in content if part["type"] == "image_url"]
        calls.append(images)
        assert payload["model"] == "synthetic/vision"
        if len(calls) == 1:
            return fake_provider_response(hosted_classification([("TTN-A", [2, 0]), ("TTN-B", [1])]))
        if len(images) == 1:
            return fake_provider_response({"text": "Read other invoice", "draft": draft("TTN-B")["draft"], "warnings": []})
        header = draft("TTN-A", rows=24)["draft"]
        items = header.pop("items")
        # Exercise the real grouped adapter's bookkeeping-row exclusion as
        # well as preservation of all 24 detail rows in the saved card.
        return fake_provider_response({"draft": header, "warnings": [], "pages": [
            {"page": 1, "text": "Main page", "items": [{"name": "Товары согласно приложению"}]},
            {"page": 2, "text": "Appendix details", "items": [*items, {"name": "Итого"}]},
        ]})

    monkeypatch.setattr(gateway.httpx, "post", provider)
    base = invoices.PREFIX + BATCHES
    with TestClient(app) as c:
        assert c.post(base, files=files(*source_order)).status_code == 401
        created = c.post(base, files=files(*source_order), headers=auth).raise_for_status().json()
        path = base + "/" + created["batch_id"]
        assert c.get(base, headers=isolated).json()["batches"] == []
        assert c.get(path, headers=isolated).status_code == 404
        assert c.get(path + "/original/0", headers=isolated).status_code == 404
        assert c.post(path + "/recognize", json=CONSENT, headers=isolated).status_code == 404
        assert c.post(path + "/recognize", json={"recognize": True}, headers=auth).status_code == 422
        assert calls == []
        assert c.post(path + "/recognize", json=CONSENT, headers=auth).status_code == 202
        done = wait(c, path, "completed", headers=auth)
        cards = [c.get(invoices.PREFIX + API + "/" + g["invoice_id"], headers=auth).raise_for_status().json()
                 for g in done["groups"]]
        assert {c["draft"]["number"]: len(c["draft"]["items"]) for c in cards} == {"TTN-A": 24, "TTN-B": 1}
    assert calls == [source_order, [main, annex], [other]]


@pytest.mark.parametrize("halt", ["budget", "membership"])
def test_hosted_checks_access_and_budget_again_between_paid_calls(tmp_path, net_on, monkeypatch, halt):
    from app import accounts, config, settings_store
    from app.main import app
    from app.net import access, gateway, invoices
    from test_hosted_invoices import _agent, _department

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    settings_store.set_many({"vision_model": "synthetic/vision"})
    original = _department("Job Department", "supply")
    moved = _department("Moved Department", "supply")
    user, agent, auth = _agent("qa-job-owner", original)
    _, _, peer = _agent("qa-job-peer", original)
    if halt == "budget":
        access.set_agent_access(agent, overrides={"models": {"budget_day_usd": 0.50}})
    calls = []

    def provider(_, **kwargs):
        calls.append(kwargs["json"])
        assert len(calls) == 1
        if halt == "membership":
            accounts.set_department(user, moved)
        return fake_provider_response(hosted_classification([("TN-1", [0]), ("TN-2", [1])]), cost=1.00)

    monkeypatch.setattr(gateway.httpx, "post", provider)
    base = invoices.PREFIX + BATCHES
    with TestClient(app) as c:
        saved = c.post(base, headers=auth, files=files(photo("red"), photo("blue"))).raise_for_status().json()
        path = base + "/" + saved["batch_id"]
        c.post(path + "/recognize", headers=auth, json=CONSENT).raise_for_status()
        failed = wait(c, path, "failed", headers=peer)
        assert failed["error"] == ("budget_exceeded" if halt == "budget" else "authorization_changed")
        assert [g["status"] for g in failed["groups"]] == ["failed", "pending"]
        assert len(calls) == 1
        if halt == "membership":
            assert c.get(path, headers=auth).status_code in (401, 403)


@pytest.mark.parametrize("invalid_manifest", [b'{"status":', b'\xff', b'{"status":"running"}'])
def test_batch_listing_skips_damaged_records_without_consuming_page_slots(tmp_path, monkeypatch, invalid_manifest):
    monkeypatch.setattr(service, "BATCH_LIST_LIMIT", 1)
    root = tmp_path / "workspace"
    with workspace(root) as c:
        first, damaged, last = sorted(upload(c, [photo(color)]) for color in ("red", "green", "blue"))
        damaged_id = damaged.rsplit("/", 1)[1]
        path = root / "batches" / damaged_id / "batch.json"
        path.write_bytes(invalid_manifest)
        first_page = c.get(BATCHES).raise_for_status().json()
        assert [batch["batch_id"] for batch in first_page["batches"]] == [first.rsplit("/", 1)[1]]
        second_page = c.get(BATCHES, params={"after_batch_id": first_page["next_after_batch_id"]}).raise_for_status().json()
        assert [batch["batch_id"] for batch in second_page["batches"]] == [last.rsplit("/", 1)[1]]
        assert second_page["next_after_batch_id"] is None
        assert c.get(last).status_code == 200
        assert c.get(damaged).status_code == 503
        assert path.read_bytes() == invalid_manifest
