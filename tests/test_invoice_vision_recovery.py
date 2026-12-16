"""Exercise the recovery using synthetic originals and an offline chat spy."""
import base64
import json
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app import invoice_vision as vision


PHOTOS = [(b"main", "image/png"), (b"appendix-1", "image/jpeg"), (b"appendix-2", "image/png")]
MODEL = "test/selected-vision"


def reply():
    return {"draft": {"number": "TEST", "total": "19,23"}, "reviewed": True, "pages": [
        {"page": 1, "text": "Main", "items": []},
        {"page": 2, "text": "Appendix 1", "items": [{"name": "Part A", "quantity": "7", "total": "11"}]},
        {"page": 3, "text": "Appendix 2", "items": [{"name": "Part B", "total": "6", "material_id": "ignored",
                                                     "material_status": "confirmed"}]},
    ]}


@pytest.mark.parametrize("fault", ["header_items", "page_rows", "float", "missing_page", "broken_json", "truncated"])
def test_one_recovery_uses_same_gateway_model_and_original_pages(monkeypatch, fault):
    first = reply()
    if fault == "header_items":
        first["draft"]["items"] = []
    elif fault == "page_rows":
        first["pages"][1]["items"] = ["not a row"]
    elif fault == "float":
        first["pages"][1]["items"][0]["quantity"] = 1.25
    elif fault == "missing_page":
        first["pages"].pop()
    raw = json.dumps(first)
    if fault == "broken_json":
        raw = raw[:-5]
    elif fault == "truncated":
        raw = vision.llm.IncompleteResponse("fixture")
    chat = Mock(side_effect=[raw, "```JSON\n" + json.dumps(reply()) + "\n```"])
    monkeypatch.setattr(vision.llm, "chat", Mock(side_effect=AssertionError("bypassed supplied gateway")))
    monkeypatch.setattr(vision.settings_store, "get", Mock(side_effect=AssertionError("changed model")))

    result = vision.recognize_pages(PHOTOS, chat=chat, model=MODEL)

    assert chat.call_count == 2
    first_call, retry = chat.call_args_list
    assert first_call.args[0] == retry.args[0] == MODEL
    assert first_call.kwargs == retry.kwargs
    assert first_call.args[1][1] == retry.args[1][1]
    photos = [part["image_url"]["url"] for part in retry.args[1][1]["content"] if part["type"] == "image_url"]
    assert photos == [f"data:{mime};base64,{base64.b64encode(data).decode()}" for data, mime in PHOTOS]
    assert "Ключ draft.items запрещён" in retry.args[1][0]["content"]
    assert "not a row" not in retry.args[1][0]["content"]
    assert result["reviewed"] is False
    assert result["item_source_pages"] == [2, 3]
    assert result["draft"]["items"] == [{"name": "Part A", "quantity": "7", "total": "11"},
                                         {"name": "Part B", "total": "6"}]
    assert result["draft"]["total"] == "19,23"  # Never patched to match line totals.
    assert result["draft"]["items"][1].get("quantity") is None


@pytest.mark.parametrize("render", [lambda j: "invoice: " + j, lambda j: f"```text\n{j}\n```",
                                    lambda j: f"```json\n{j}\n```\nExtra prose",
                                    lambda j: j.replace('"number":', '"number":"other","number":', 1),
                                    lambda j: j.replace('"19,23"', 'NaN', 1)])
def test_invalid_json_exhausts_retry_without_extracting_embedded_object(render):
    chat = Mock(return_value=render(json.dumps(reply())))
    with pytest.raises(vision.InvoiceDiagnosticError) as error:
        vision.recognize_pages(PHOTOS, chat=chat, model=MODEL)
    assert error.value.invoice_reason == "invalid_json"
    assert chat.call_count == 2


def test_valid_grouped_reply_does_not_retry():
    chat = Mock(return_value=json.dumps(reply()))
    assert vision.recognize_pages(PHOTOS, chat=chat, model=MODEL)["item_source_pages"] == [2, 3]
    assert chat.call_count == 1


def test_two_malformed_results_salvage_rows_for_review_instead_of_failing():
    bad = reply()
    bad["draft"]["items"] = []
    chat = Mock(return_value=json.dumps(bad))
    result = vision.recognize_pages(PHOTOS, chat=chat, model=MODEL)
    assert chat.call_count == 2
    assert result["reviewed"] is False
    assert result["item_source_pages"] == [2, 3]
    assert [row["name"] for row in result["draft"]["items"]] == ["Part A", "Part B"]
    assert result["draft"]["total"] == "19,23"


@pytest.mark.parametrize("error", [HTTPException(403), HTTPException(429), vision.llm.BudgetError("limit"),
                                   vision.llm.LLMError("upstream"),
                                   vision.InvoiceDiagnosticError("provider_timeout", "upstream")])
@pytest.mark.parametrize("after_invalid_json", [False, True])
def test_gateway_errors_propagate_without_another_call(error, after_invalid_json):
    sequence = (["invalid JSON"] if after_invalid_json else []) + [error]
    chat = Mock(side_effect=sequence)
    with pytest.raises(type(error)) as caught:
        vision.recognize_pages(PHOTOS, chat=chat, model=MODEL)
    assert caught.value is error
    assert chat.call_count == len(sequence)
    assert not hasattr(caught.value, "invoice_recovery_attempted")


def test_explicit_truncation_is_not_relabelled_after_retry():
    error = vision.llm.IncompleteResponse("output limit")
    chat = Mock(side_effect=[error, error])
    with pytest.raises(vision.llm.IncompleteResponse) as caught:
        vision.recognize_pages(PHOTOS, chat=chat, model=MODEL)
    assert caught.value is error
    assert caught.value.invoice_recovery_attempted is True
    assert chat.call_count == 2


def test_validator_exception_is_recoverable_without_exposing_raw_draft(monkeypatch):
    validate = vision.validate_draft
    first = reply()
    first["draft"]["number"] = "synthetic-private-first-result"
    validator = Mock(side_effect=[ValueError("synthetic-private-first-result"), validate(reply()["draft"])])
    monkeypatch.setattr(vision, "validate_draft", validator)
    chat = Mock(side_effect=[json.dumps(first), json.dumps(reply())])
    result = vision.recognize_pages(PHOTOS, chat=chat, model=MODEL)
    assert validator.call_count == chat.call_count == 2
    assert result["draft"]["number"] == "TEST"
    assert "synthetic-private-first-result" not in repr(chat.call_args)
