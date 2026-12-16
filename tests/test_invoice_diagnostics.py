"""End-to-end safe OCR diagnostics; the private provider is always mocked."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from test_hosted_invoices import _agent, _department
from test_invoice_batch_service import (
    API, BATCHES, CONSENT, draft, fake_provider_response, files, hosted_classification, manifest, photo, upload, wait, workspace,
)

_SECRET = "PRIVATE-TEST-PROVIDER-ECHO-OR-INVOICE-TEXT"


@pytest.mark.parametrize(("failure", "stage", "reason", "upstream_status"), [
    ("timeout", "provider", "provider_timeout", None),
    ("non_200", "provider", "provider_http_error", 429),
    ("connection", "provider", "provider_transport", None),
    ("non_json_envelope", "provider", "provider_invalid_envelope", None),
    ("missing_choices", "provider", "provider_invalid_envelope", None),
    ("invalid_json", "extraction", "invalid_json", None),
    ("invalid_structure", "extraction", "invalid_draft", None),
    ("missing_pages", "extraction", "invalid_page_coverage", None),
])
def test_failed_group_persists_safe_reason_then_clears_on_retry(tmp_path, net_on, monkeypatch,
                                                               failure, stage, reason, upstream_status):
    from app import config, settings_store
    from app.db import SessionLocal
    from app.main import app
    from app.net import gateway, invoices
    from app.net.models import NetSpend

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    settings_store.set_many({"vision_model": "synthetic/vision"})
    _, agent_id, auth = _agent("qa-diagnostics", _department("Diagnostics Supply", "supply"))
    calls = 0
    # Classification is one separate call. Only extraction errors retry automatically.
    extraction_attempts = 2 if stage == "extraction" else 1
    failed_batch_calls = 1 + extraction_attempts
    invoice = draft("DIAG")["draft"]
    items = invoice.pop("items")
    invoice.update(gross_mass="8.021499", gross_mass_unit="т", cargo_places="24",
                   additional_requisites="Пломба: № 005")
    items[0].update(net_mass="126", net_mass_unit="кг", packaging="Коробка")
    valid = {"draft": invoice, "pages": [{"page": 1, "text": "Header", "items": []},
                                        {"page": 2, "text": "Detail", "items": items}]}

    def provider(_, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return fake_provider_response(hosted_classification([("DIAG", [1, 0])]))
        if calls > failed_batch_calls:
            return fake_provider_response(valid)
        if failure == "timeout":
            raise httpx.ReadTimeout(_SECRET)
        if failure == "connection":
            raise httpx.ConnectError(_SECRET)
        if failure == "non_200":
            return httpx.Response(429, text=_SECRET)
        if failure == "non_json_envelope":
            return httpx.Response(200, text=_SECRET)
        if failure == "missing_choices":
            return httpx.Response(200, json={"error": _SECRET})
        if failure == "invalid_json":
            return httpx.Response(200, json={"choices": [{"message": {"content": _SECRET}}]})
        if failure == "invalid_structure":
            return fake_provider_response({"draft": _SECRET})
        if failure == "missing_pages":
            return fake_provider_response({"draft": invoice, "pages": [{"page": 1, "text": _SECRET, "items": []}]})
        pytest.fail("Unexpected failure fixture")

    monkeypatch.setattr(gateway.httpx, "post", provider)
    with TestClient(app) as c:
        base = invoices.PREFIX + BATCHES
        batch = c.post(base, files=files(photo("red"), photo("green")), headers=auth).raise_for_status().json()
        path = base + "/" + batch["batch_id"]
        c.post(path + "/recognize", json=CONSENT, headers=auth).raise_for_status()
        failed = wait(c, path, "failed", headers=auth)
        assert failed["error"] == "extraction_failed"  # upstream HTTP 429 is not local budget exhaustion
        group, = failed["groups"]
        assert group["page_indices"] == [1, 0]
        assert group["error"] == "extraction_failed"
        card_url = invoices.PREFIX + API + "/" + group["invoice_id"]
        card = c.get(card_url, headers=auth).raise_for_status().json()
        assert card["ocr_status"] == "failed" and card["ocr_error"] == "openrouter_failed"
        assert card["ocr_text"] == ""
        diag = card["ocr_diagnostic"]
        assert diag == group["error_diagnostic"]
        assert diag["stage"] == stage and diag["reason"] == reason and diag["explanation"]
        assert diag.get("provider_status") == upstream_status
        assert set(diag) == {"stage", "reason", "explanation"} | ({"provider_status"} if upstream_status else set())
        assert _SECRET not in json.dumps([failed, card])
        assert calls == failed_batch_calls
        assert ("Автоматическая повторная попытка не помогла" in diag["explanation"]) == (extraction_attempts == 2)
    with SessionLocal() as session:
        rows = session.query(NetSpend).filter_by(agent_id=agent_id, skill="invoice-recognition").order_by(NetSpend.id).all()
        assert [row.ok for row in rows] == [True] + [stage == "extraction"] * extraction_attempts
        assert all(_SECRET not in row.error for row in rows)

    invoices._workspace.cache_clear()
    with TestClient(app) as c:
        assert c.get(path, headers=auth).raise_for_status().json() == failed
        assert c.get(card_url, headers=auth).raise_for_status().json()["ocr_diagnostic"] == diag
        c.post(path + "/recognize", json=CONSENT, headers=auth).raise_for_status()
        done = wait(c, path, "completed", headers=auth)
        completed, = done["groups"]
        assert completed["invoice_id"] == group["invoice_id"]
        assert completed["error"] is None and "error_diagnostic" not in completed
        final_card = c.get(card_url, headers=auth).raise_for_status().json()
        assert final_card["ocr_status"] == "draft_ready" and final_card["ocr_error"] is None
        assert "ocr_diagnostic" not in final_card
        assert final_card["draft"]["gross_mass"] == "8.021499"
        assert final_card["draft"]["additional_requisites"] == "Пломба: № 005"
        assert final_card["draft"]["items"][0]["net_mass"] == "126"
        assert final_card["draft"]["items"][0]["packaging"] == "Коробка"
        assert calls == failed_batch_calls + 1


def test_repeatedly_malformed_answer_is_salvaged_into_a_reviewable_draft(tmp_path, net_on, monkeypatch):
    """Misplaced rows, a bare-text row, a float mass and nested requisites must not fail the whole card."""
    from app import config, settings_store
    from app.main import app
    from app.net import gateway, invoices

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    settings_store.set_many({"vision_model": "synthetic/vision"})
    _, _, auth = _agent("qa-salvage", _department("Salvage Supply", "supply"))
    invoice = draft("SALV")["draft"]
    items = invoice.pop("items")
    items[0].update(net_mass="126", net_mass_unit="кг")
    crooked = {"draft": {**invoice, "items": [], "gross_mass": 8.021499, "gross_mass_unit": "т",
                         "additional_requisites": {"note": "Пломба 005"}},
               "pages": [{"page": 1, "text": "Header", "items": []},
                         {"page": 2, "text": "Detail", "items": [*items, "Болт М16x50 оцинкованный"]}]}
    calls = 0

    def provider(_, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return fake_provider_response(hosted_classification([("SALV", [1, 0])]))
        return fake_provider_response(crooked)

    monkeypatch.setattr(gateway.httpx, "post", provider)
    with TestClient(app) as c:
        base = invoices.PREFIX + BATCHES
        batch = c.post(base, files=files(photo("red"), photo("green")), headers=auth).raise_for_status().json()
        path = base + "/" + batch["batch_id"]
        c.post(path + "/recognize", json=CONSENT, headers=auth).raise_for_status()
        done = wait(c, path, "completed", headers=auth)
        group, = done["groups"]
        assert group["error"] is None
        card = c.get(invoices.PREFIX + API + "/" + group["invoice_id"], headers=auth).raise_for_status().json()
        assert card["ocr_status"] == "draft_ready" and card["ocr_error"] is None
        assert card["draft"]["gross_mass"] == "8.021499"
        assert card["draft"]["additional_requisites"] == "note: Пломба 005"
        names = [row["name"] for row in card["draft"]["items"]]
        assert names[-1] == "Болт М16x50 оцинкованный" and len(names) == len(items) + 1
        assert card["draft"]["items"][0]["net_mass"] == "126"
        assert calls == 3  # classification + one automatic retry, then the salvage


def test_unreadable_saved_original_does_not_call_provider(tmp_path):
    def runner(*_):
        pytest.fail("Recognition should not send a missing original to a provider")

    with workspace(tmp_path, single=runner) as c:
        submitted = c.post(API, headers={"Content-Type": "image/png"}, content=photo("red")).raise_for_status().json()
        (tmp_path / submitted["id"] / "original").unlink()
        path = API + "/" + submitted["id"]
        failed = c.post(path + "/recognize", json=CONSENT).raise_for_status().json()
        assert failed["ocr_error"] == "openrouter_failed"
        diag = failed["ocr_diagnostic"]
        assert diag["stage"] == "storage" and diag["reason"] == "original_unreadable"
        assert str(tmp_path) not in json.dumps(diag)
        assert c.get(path).raise_for_status().json()["ocr_diagnostic"] == diag


def test_failed_retry_records_latest_reason_without_discarding_partial_draft(tmp_path):
    from app.invoice_vision import recognize_pages

    header = draft("DIAG")["draft"]
    items = header.pop("items")
    payload = {"draft": header, "pages": [{"page": 1, "text": "Header", "items": items},
               {"page": 2, "text": "Detail", "items": [], "printed_item_ordinals": [2]}]}
    replies = [json.dumps(payload), _SECRET, _SECRET]
    calls = []

    def classify(_):
        return manifest([[0, 1]])

    def chat(*_, **__):
        calls.append(None)
        return replies[len(calls) - 1]

    def group_runner(pages):
        return recognize_pages(pages, chat=chat, model="synthetic")

    def single(*_):
        pytest.fail("A multipart invoice should use the grouped extractor")

    with workspace(tmp_path, classify, single, group_runner) as c:
        path = upload(c, [photo("red"), photo("blue")])
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        before, = wait(c, path, "failed")["groups"]
        assert before["error"] == "extraction_incomplete"
        assert before["error_diagnostic"]["reason"] == "incomplete_rows"
        assert len(calls) == 1
        card_url = API + "/" + before["invoice_id"]
        card_before = c.get(card_url).raise_for_status().json()
        c.post(path + "/recognize", json=CONSENT).raise_for_status()
        after, = wait(c, path, "failed")["groups"]
        assert after["invoice_id"] == before["invoice_id"]
        assert after["error"] == "extraction_incomplete"
        card_after = c.get(card_url).raise_for_status().json()
        assert card_after["ocr_diagnostic"] == after["error_diagnostic"]
        assert card_after["ocr_diagnostic"]["reason"] == "invalid_json"
        assert "Автоматическая повторная попытка не помогла" in card_after["ocr_diagnostic"]["explanation"]
        assert len(calls) == 3
        assert {k: v for k, v in card_before.items() if k != "ocr_diagnostic"} == {
            k: v for k, v in card_after.items() if k != "ocr_diagnostic"}
        assert _SECRET not in json.dumps([after, card_after])
