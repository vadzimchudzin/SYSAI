"""Offline replay of malformed grouped replies through the real hosted Vision gateway."""
import base64
from copy import deepcopy
import json as jsonlib

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, invoice_vision, settings_store
from app.db import SessionLocal
from app.net import access, agents, gateway, invoices
from app.net.models import NetSpend
from test_hosted_invoices import _agent, _department
from test_invoice_batch_service import files, manifest, photo, wait

MODEL = "synthetic/grouped-strict-vision"
CONSENT = {"recognize": True, "allow_external": True}


def good_reply():
    # Include bogus approval/catalog claims; no human approved this result.
    return {"reviewed": True, "approved_revision": 100, "draft": {
        "number": "AUDIT-21", "supplier": "Synthetic supplier", "date": "2026-01-31",
        "currency": "BYN", "subtotal": "30", "vat": "6", "total": "36", "reviewed": True,
    }, "pages": [{"page": page, "text": f"source page {page}", "printed_item_ordinals": [page],
                   "items": [{"name": name, "quantity": "1", "unit_price": str(price),
                              "subtotal": str(price), "vat_rate": "20", "vat": str(price // 5),
                              "total": str(price * 6 // 5), "material_id": "model-selected",
                              "material_status": "exact"}]}
                  for page, name, price in [(1, "Main line", 10), (2, "Annex line", 20)]]}


def broken_reply(mode):
    reply = good_reply()
    if mode == "misplaced-items":
        reply["draft"]["items"] = [row for page in reply["pages"] for row in page["items"]]
    elif mode == "non-object-row":
        reply["pages"][1]["items"] = ["Annex line"]
    elif mode == "float-field":
        reply["pages"][1]["items"][0]["unit_price"] = 20.5
    elif mode == "repeated-page":
        reply["pages"][1] = deepcopy(reply["pages"][0])
    elif mode == "relabeled-page":
        reply["pages"][1] = deepcopy(reply["pages"][0])
        reply["pages"][1]["page"] = 2
        # Arithmetic checks pass: this isolates coverage, not mismatched totals.
        reply["draft"].update(subtotal="20", vat="4", total="24")
    elif mode == "omitted-page":
        reply["pages"].pop()
    elif mode == "empty-annex-table":
        reply["pages"][1]["items"] = []  # Explicit printed ordinal still proves a missing row.
    else:
        raise AssertionError(mode)
    return reply


@pytest.mark.parametrize("original", ["misplaced-items", "non-object-row", "float-field"])
def test_retry_uses_same_page_bytes_and_returns_only_new_unreviewed_result(original):
    photos = [(b"header photo", "image/png"), (b"annex photo", "image/jpeg")]
    calls = []
    first = broken_reply(original)
    first["draft"]["number"] = "DO-NOT-SAVE-FIRST-REPLY"

    def chat(model, messages, **kwargs):
        calls.append((model, messages, kwargs))
        assert len(calls) <= 2
        return jsonlib.dumps(first if len(calls) == 1 else good_reply())

    result = invoice_vision.recognize_pages(photos, chat=chat, model=MODEL)
    assert len(calls) == 2
    for model, messages, options in calls:
        assert model == MODEL
        assert 0 < options["timeout"] <= 180 and 0 < options["max_tokens"] <= 16000
        urls = [p["image_url"]["url"] for p in messages[1]["content"] if p["type"] == "image_url"]
        assert urls == [f"data:{mime};base64,{base64.b64encode(data).decode()}" for data, mime in photos]
    assert "DO-NOT-SAVE-FIRST-REPLY" not in str(calls[1][1])
    assert result["reviewed"] is False
    assert result["draft"]["number"] == "AUDIT-21"
    assert result["item_source_pages"] == [1, 2]
    assert [row["name"] for row in result["draft"]["items"]] == ["Main line", "Annex line"]
    assert all("material_id" not in row and "material_status" not in row for row in result["draft"]["items"])


@pytest.mark.parametrize("scenario, expected_error, provider_attempts", [
    ("clean-first", None, 1),
    ("recover", None, 2),
    ("truncated-first", None, 2),
    ("provider-failure-first", "extraction_failed", 1),
    ("provider-failure-after-malformed", "extraction_failed", 2),
    ("repeat-malformed", "extraction_failed", 2),
    ("repeated-page", "extraction_failed", 2),
    ("relabeled-page", "extraction_failed", 2),
    ("known-copy-with-repeated-heading", None, 2),
    ("omitted-page", "extraction_failed", 2),
    ("empty-annex-table", "extraction_incomplete", 2),
    ("budget", "budget_exceeded", 1),
    ("revoke", "authorization_changed", 1),
    ("remove-vision", "authorization_changed", 1),
])
def test_hosted_grouped_recovery_consent_gateway_and_persisted_card(
        tmp_path, net_on, monkeypatch, scenario, expected_error, provider_attempts):
    from app.main import app

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    settings_store.set_many({"vision_model": MODEL})
    department_id = _department("Malformed audit supply", "supply")
    _, agent_id, auth = _agent("malformed-audit", department_id)
    if scenario == "revoke":
        _, _, reader = _agent("malformed-audit-reader", department_id)
    if scenario == "budget":
        access.set_agent_access(agent_id, overrides={"models": {"budget_day_usd": 1.0}})
    main, annex = photo("red"), photo("blue")
    calls, classifications = [], []
    known_copy = scenario == "known-copy-with-repeated-heading"
    uploaded = [annex, main, main] if known_copy else [annex, main]

    def classify(request, tenant, pages):
        assert [data for data, _mime in pages] == uploaded
        classifications.append(tenant)
        result = manifest([[1, 0]], duplicates=[{"page_index": 2, "duplicate_of": 1}] if known_copy else [])
        result["groups"][0]["page_metadata"] = [
            {"page_index": 1, "role": "main", "first_item_number": 1},
            {"page_index": 0, "role": "appendix", "first_item_number": 2},
        ]
        return result

    def provider(url, *, json, headers, timeout):
        calls.append(json)
        if len(calls) > 3:
            pytest.fail("Unbounded provider calls")
        if ((scenario == "provider-failure-first" and len(calls) == 1)
                or (scenario == "provider-failure-after-malformed" and len(calls) == 2)):
            return httpx.Response(502, text="synthetic upstream failure")
        finish = "length" if scenario == "truncated-first" and len(calls) == 1 else "stop"
        if len(calls) == 1:
            if scenario == "revoke":
                agents.revoke(agent_id, by="test")
            if scenario == "remove-vision":
                access.set_agent_access(agent_id, overrides={"models": {"tiers": ["cheap"]}})
            # A parseable prefix on a length-stop is not authoritative.
            reply = good_reply() if scenario in ("clean-first", "truncated-first") else broken_reply("misplaced-items")
            if finish == "length":
                reply["draft"]["number"] = "REJECT-TRUNCATED-PREFIX"
        elif scenario == "repeat-malformed":
            reply = broken_reply("non-object-row")
        elif scenario in ("repeated-page", "relabeled-page", "omitted-page", "empty-annex-table"):
            reply = broken_reply(scenario)
        else:
            reply = good_reply()
            if known_copy:
                reply["pages"][1]["text"] = reply["pages"][0]["text"] = "Same table heading"
        return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {
            "content": jsonlib.dumps(reply)}}], "usage": {"cost": 1.01}})

    # Classification is independent. Extraction uses actual auth, gateway budget and spend recording.
    monkeypatch.setattr(invoices, "_classify_batch", classify)
    monkeypatch.setattr(gateway.httpx, "post", provider)
    api = invoices.PREFIX + "/api/invoices"
    with TestClient(app) as client:
        batch_id = client.post(api + "/batches", headers=auth, files=files(*uploaded)).raise_for_status().json()["batch_id"]
        path = api + "/batches/" + batch_id
        endpoint = path + "/recognize"
        assert client.post(endpoint, headers=auth, json={"recognize": True}).status_code == 422
        assert client.post(endpoint, headers=auth, json={"recognize": True, "allow_external": False}).status_code == 422
        assert not calls and not classifications
        assert client.post(endpoint, headers=auth, json=CONSENT).status_code == 202
        if scenario == "revoke":
            # Use a separate same-tenant reader for the persisted result.
            auth = reader
        batch = wait(client, path, "failed" if expected_error else "completed", headers=auth)
        assert len(classifications) == 1
        group = batch["groups"][0]
        assert group["error"] == expected_error
        assert group["page_indices"] == [1, 0]
        if known_copy:
            assert batch["duplicates"] == [{"page_index": 2, "duplicate_of": 1}]
            assert client.get(path + "/original/2", headers=auth).raise_for_status().content == main
        card_path = api + "/" + group["invoice_id"]
        card = client.get(card_path, headers=auth).raise_for_status().json()
        assert card["approved_revision"] is None
        assert client.get(card_path + "/export", headers=auth, params={
            "revision": card["revision"], "format": "json"}).status_code == 409
        assert client.get(card_path + "/original/1", headers=auth).content == main
        assert client.get(card_path + "/original/2", headers=auth).content == annex
        if expected_error is None:
            assert card["draft"]["number"] == "AUDIT-21"
            assert [row["name"] for row in card["draft"]["items"]] == ["Main line", "Annex line"]
            assert all(row.get("material_id") != "model-selected" for row in card["draft"]["items"])
        elif scenario != "empty-annex-table":
            assert card["draft"] == {"items": []}
            assert card["ocr_suggestion"] is None
        if scenario in ("repeated-page", "relabeled-page", "omitted-page"):
            assert group["error_diagnostic"]["reason"] == "invalid_page_coverage"
        if scenario == "repeat-malformed":
            assert group["error_diagnostic"]["reason"] == "malformed_result"
        if scenario.startswith("provider-failure-"):
            assert group["error_diagnostic"]["reason"] == "provider_http_error"
        assert len(calls) == provider_attempts
        with SessionLocal() as session:
            entries = session.query(NetSpend).filter_by(agent_id=agent_id, skill="invoice-recognition").all()
            assert sum(row.cost for row in entries) == pytest.approx(1.01 * (provider_attempts - int(scenario.startswith("provider-failure-"))))
        for call in calls[:2]:
            assert call["model"] == MODEL
            actual = [base64.b64decode(p["image_url"]["url"].split(",", 1)[1])
                      for p in call["messages"][1]["content"] if p["type"] == "image_url"]
            assert actual == [main, annex]


@pytest.mark.parametrize("earlier_start, start, ledger", [
    (1, None, [1]), (None, 2, [1]), (1, 1, [1]), (1, 2, []), (1, 2, [1, 1]), (1, 2, [3]),
])
def test_missing_uncertain_or_incomplete_ordinal_evidence_is_not_a_page_contradiction(earlier_start, start, ledger):
    from app.invoice_service import _group_recognition_result

    proposal = good_reply()
    proposal["pages"][1]["printed_item_ordinals"] = ledger
    # Headings alone convey no page identity.
    proposal["pages"][1]["text"] = proposal["pages"][0]["text"]
    result = invoice_vision.recognize_pages(
        [(b"header photo", "image/png"), (b"annex photo", "image/png")],
        chat=lambda *_args, **_options: jsonlib.dumps(proposal), model=MODEL)
    checked = _group_recognition_result(result, 2, require_draft=True, page_indices=[1, 0], page_metadata=[
        {"page_index": 1, "role": "main", "first_item_number": earlier_start},
        {"page_index": 0, "role": "appendix", "first_item_number": start},
    ])
    assert checked["ocr_status"] == "draft_ready" and checked["ocr_error"] is None
    assert [item["name"] for item in checked["ocr_suggestion"]["items"]] == ["Main line", "Annex line"]
