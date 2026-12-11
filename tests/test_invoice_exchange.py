import json

import pytest

from app.invoice_draft import confirm_draft, export_json, validate_draft
from app.invoice_exchange import export_exchange


DOC = "0000000000000000000000000000002a"
OTHER_DOC = "0000000000000000000000000000002b"


def source():
    return {
        "number": "0007-A", "date": "2024-02-29", "supplier": "Тест", "currency": "BYN",
        "subtotal": "−1 234,56", "vat": "(246.91)", "total": "-1,481.47",
        "items": [{"name": " Уголок, оцинкованный ", "country": "Беларусь", "code": "00019",
                   "quantity": "−1,500", "unit_price": "823,04", "subtotal": "−1.234,56", "vat_rate": "20 %",
                   "vat": "-246,91", "total": "-1 481,47", "material_id": "00000077", "material_status": "confirmed",
                   "material_type": "Материал"}],
    }


def approved(data=None):
    return confirm_draft(source() if data is None else data, confirmed=True)


def test_envelope_preserves_draft_and_requires_target_verification():
    draft = approved()
    envelope = json.loads(export_exchange(draft, document_id=DOC, revision=2))
    assert (envelope["format"], envelope["version"]) == ("sysai.invoice.exchange", 1)
    assert envelope["document_intent"] == "unposted"
    assert envelope["target_validation"] == {
        "compatible_with_1c": False,
        "requires_configuration_mapping": True,
        "requires_material_type_verification": True,
    }
    assert envelope["draft"] == json.loads(export_json(draft))
    assert envelope["draft"]["total"] == "-1481.47"
    item = envelope["draft"]["items"][0]
    assert item["name"] == " Уголок, оцинкованный "
    assert item["quantity"] == "-1.500"
    assert item["unit_price"] == "823.04"
    assert item["vat"] == "-246.91"
    assert item["country"] == "Беларусь"
    assert item["code"] == "00019"
    assert item["material_id"] == "00000077"
    assert item["material_status"] == "confirmed"
    assert "material_type" not in item


def test_retry_stability_and_duplicate_policy_across_revisions():
    first = export_exchange(approved(), document_id=DOC, revision=1)
    assert first == export_exchange(approved(), document_id=DOC, revision=1)
    first = json.loads(first)
    second = json.loads(export_exchange(approved(), document_id=DOC, revision=2))
    other = json.loads(export_exchange(approved(), document_id=OTHER_DOC, revision=1))
    assert first["source_document_id"] == second["source_document_id"] == DOC
    assert other["source_document_id"] == OTHER_DOC
    assert len({first["exchange_id"], second["exchange_id"], other["exchange_id"]}) == 3
    assert first["revision"] == 1 and second["revision"] == 2
    assert first["target_duplicate_policy"] == second["target_duplicate_policy"] == {
        "document_identity": "source_document_id",
        "retry_identity": "exchange_id",
        "same_revision": "no_duplicate_create",
        "newer_revision": "manual_review_no_create",
        "older_revision": "reject",
    }


def test_raw_and_validation_preview_are_not_approved():
    data = {**source(), "confirmed": True, "approved_revision": 1}
    for draft in (data, validate_draft(data), export_json(approved()), None):
        with pytest.raises(TypeError, match="confirmed draft"):
            export_exchange(draft, document_id=DOC, revision=1)


@pytest.mark.parametrize("status", [None, "needs_confirmation"])
def test_every_line_needs_confirmed_catalog_code_even_if_invoice_code_exists(status):
    data = source()
    data["items"].append({**data["items"][0], "material_id": None, "material_status": status})
    data.update(subtotal="-2469.12", vat="-493.82", total="-2962.94")
    with pytest.raises(ValueError, match="Line 2:.*confirmed catalog code"):
        export_exchange(approved(data), document_id=DOC, revision=1)


@pytest.mark.parametrize("bad_id", ["", None, True, 123, "/tmp/private", "../draft", "A" * 32,
                                    DOC + "\n", DOC[:-1], DOC + "0"])
def test_rejects_invalid_workspace_ids(bad_id):
    with pytest.raises(ValueError, match="workspace document ID") as error:
        export_exchange(approved(), document_id=bad_id, revision=1)
    assert "/tmp/private" not in str(error.value)


@pytest.mark.parametrize("bad_revision", [0, -1, True, "1", 1.0, None, 2**53])
def test_rejects_invalid_or_nonportable_revision(bad_revision):
    with pytest.raises(ValueError, match="revision"):
        export_exchange(approved(), document_id=DOC, revision=bad_revision)
