"""Offline probes for row loss on a classified appendix; all inputs are synthetic."""
import base64
import json

import pytest

from app.invoice_vision import recognize_pages
from test_invoice_batch_service import API, CONSENT, manifest, photo, upload, wait, workspace


def row(n):
    return {"name": f"Synthetic product {n}", "quantity": "1", "unit_price": "2",
            "subtotal": "2", "vat_rate": "0", "vat": "0", "total": "2"}


@pytest.mark.parametrize("last_count,start,ledger,incomplete", [
    (0, 18, None, True),                          # Classifier saw a product, legacy extraction returned none.
    (3, 18, list(range(18, 25)), True),            # Independently transcribed seven explicit row ordinals.
    (7, 18, list(range(18, 25)), False),
    (3, 18, None, False),                         # Cannot infer a last-page count from its first position.
    (0, None, None, False),                       # Uncertain whether this physical page starts any products.
    (3, 1, [1, 4, 7], False),                    # Restarted/gapped numbering is not a continuous range.
    (3, 18, [18, 18, 19, 20, 21, 22], False),     # Unreliable evidence is ignored.
])
def test_batch_preserves_originals_and_rows_and_only_flags_supported_omissions(tmp_path, last_count, start, ledger, incomplete):
    main, first, last = [photo(color) for color in ("red", "blue", "green")]
    payload = {
        "draft": {"number": "MO-SYNTH-1", "date": "2026-01-03", "supplier": "Synthetic supplier",
                  "currency": "BYN", "subtotal": str(2 * (17 + last_count)),
                  "vat": "0", "total": str(2 * (17 + last_count))},
        "pages": [{"page": 1, "text": "Main form: 24 product positions over two appendix sheets", "items": []},
                  {"page": 2, "text": "Appendix sheet 1, positions 1 through 17",
                   "items": [row(n) for n in range(1, 18)]},
                  {"page": 3, "text": "Appendix sheet 2, positions 18 through 24",
                   "items": [row(n) for n in range(18, 18 + last_count)]}],
        "warnings": [],
    }

    if ledger is not None:
        payload["pages"][2]["printed_item_ordinals"] = ledger

    def classify(pages):
        assert [img for img, _ in pages] == [last, main, first]
        result = manifest([[1, 2, 0]])
        result["groups"][0]["page_metadata"] = [
            {"page_index": 1, "role": "main", "first_item_number": None, "printed_page": None},
            {"page_index": 2, "role": "appendix", "first_item_number": 1, "printed_page": 1},
            {"page_index": 0, "role": "appendix", "first_item_number": start, "printed_page": 2},
        ]
        return result

    def provider(_, messages, **options):
        images = [base64.b64decode(p["image_url"]["url"].split(",", 1)[1])
                  for p in messages[-1]["content"] if p["type"] == "image_url"]
        assert images == [main, first, last]
        return json.dumps(payload)

    def group_runner(pages):
        output = recognize_pages(pages, chat=provider, model="synthetic-only")
        return output

    def unexpected_single(*_):
        pytest.fail("The classified group must not be extracted page by page")

    with workspace(tmp_path, classify, unexpected_single, group_runner) as client:
        batch_path = upload(client, [last, main, first])
        assert client.post(batch_path + "/recognize", json=CONSENT).status_code == 202
        batch = wait(client, batch_path, "failed" if incomplete else "completed")
        group, = batch["groups"]
        assert group["page_indices"] == [1, 2, 0]
        card_path = API + "/" + group["invoice_id"]
        card = client.get(card_path).raise_for_status().json()
        assert [client.get(f"{card_path}/original/{i}").content for i in (1, 2, 3)] == [main, first, last]
        assert card["ocr_status"] == "draft_ready"
        assert "Appendix sheet 2" in card["ocr_text"]
        for key in ("draft", "ocr_suggestion"):
            assert [r["name"] for r in card[key]["items"]] == [row(n)["name"] for n in range(1, 18 + last_count)]
        error = "extraction_incomplete" if incomplete else None
        assert card["ocr_error"] == group["error"] == batch["error"] == error
        assert (card["ocr_warnings"][0].startswith("Страница 3: распознавание неполное")) is incomplete
        assert not any("Страница 1: распознавание неполное" in warning for warning in card["ocr_warnings"])
        assert not any(issue["code"] == "line_sum_mismatch" for issue in card["ocr_validation"]["issues"])
        if not incomplete:
            return

        # A repeated incomplete response that drops the optional ledger may not
        # erase earlier row-count evidence. All original photos are reused.
        payload["pages"][2].pop("printed_item_ordinals", None)
        assert client.post(batch_path + "/recognize", json=CONSENT).status_code == 202
        assert wait(client, batch_path, "failed")["error"] == "extraction_incomplete"

        # A real correction can complete the same batch/card without re-upload.
        revision = card["revision"]
        if last_count == 3:
            card["draft"]["items"][0]["name"] = "Manually corrected"
            edit = client.put(card_path, json={"revision": revision, "draft": card["draft"]}).raise_for_status().json()
            revision = edit["revision"]
        payload["pages"][2]["items"] = [row(n) for n in range(18, 25)]
        payload["draft"].update(subtotal="48", total="48")
        assert client.post(batch_path + "/recognize", json=CONSENT).status_code == 202
        assert wait(client, batch_path, "completed")["groups"][0]["invoice_id"] == group["invoice_id"]
        corrected = client.get(card_path).raise_for_status().json()
        assert corrected["ocr_error"] is None
        assert len(corrected["ocr_suggestion"]["items"]) == 24
        if last_count == 3:
            assert corrected["revision"] == revision
            assert corrected["draft"] == edit["draft"]
        else:
            assert corrected["revision"] == revision + 1
            assert len(corrected["draft"]["items"]) == 24
