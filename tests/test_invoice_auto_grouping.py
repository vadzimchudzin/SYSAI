"""Local classifier and grouped extraction contract tests; no provider requests."""
import json

import pytest

from app import invoice_batch, invoice_vision


IDENTITY = {"document_type": "ТТН", "document_number": "TEST-1", "supplier": "ООО Тест", "date": "2025-01-30"}
PARTIAL = {key: None for key in IDENTITY}
PHOTOS = [(f"input-{i}".encode(), "image/png") for i in range(5)]


def page(i, role="main", *, number=None, row=None, observed=None):
    if observed is None:
        observed = IDENTITY if role == "main" else PARTIAL
    return {"page_index": i, "role": role, "printed_page": number, "first_item_number": row,
            "evidence": "Печатный номер и непрерывная нумерация позиций", "observed_identity": observed}


def group(*pages, identity=IDENTITY, confidence="high"):
    return {"identity": identity, "confidence": confidence, "pages": list(pages)}


def classify(photos, *groups, duplicates=(), uncertain=()):
    response = json.dumps({"groups": list(groups), "duplicates": list(duplicates), "uncertain": list(uncertain)})
    return invoice_batch.classify_invoice_batch(photos, model="test/vision", chat=lambda *_a, **_k: response)


def test_reorders_appendices_without_merging_other_invoice_from_same_supplier():
    another = dict(IDENTITY, document_number="TEST-2")
    result = classify(PHOTOS[:4],
                      group(page(0, "continuation", row=13), page(3, "appendix", row=1), page(2)),
                      group(page(1, observed=another), identity=another))
    assert [g["page_indices"] for g in result["groups"]] == [[2, 3, 0], [1]]
    assert result["groups"][0]["identity"] == IDENTITY
    assert not result["requires_review"]


def test_gateway_uses_cabinet_model_and_sends_exact_copy_only_once(monkeypatch):
    monkeypatch.setattr(invoice_batch.settings_store, "get", lambda key: {"vision_model": "from/cabinet"}[key])

    def gateway(model, messages, **options):
        assert model == "from/cabinet" and options["max_tokens"] <= 16000
        parts = messages[1]["content"]
        assert [p["text"] for p in parts if "page_index=" in p.get("text", "")] == ["Вход page_index=0", "Вход page_index=2"]
        assert sum(p["type"] == "image_url" for p in parts) == 2
        return json.dumps({"groups": [group(page(0))], "uncertain": [],
                           "duplicates": [{"page_index": 2, "duplicate_of": 0, "evidence": "Same printed page"}]})

    result = invoice_batch.classify_invoice_batch([PHOTOS[0], PHOTOS[0], PHOTOS[1]], chat=gateway)
    assert result["duplicates"] == [{"page_index": 1, "duplicate_of": 0}, {"page_index": 2, "duplicate_of": 0}]
    assert not result["requires_review"]


@pytest.mark.parametrize("groups", [
    [group(page(0), page(1, "appendix"), page(2, "continuation"))],
    [group(page(0), page(1, "appendix", number=2), page(2, "continuation", number=4))],
    [group(page(0), page(1, "appendix", number=2), page(2, "continuation", number=3), confidence="low")],
    [group(page(0), page(1, "appendix", number=2, observed=dict(PARTIAL, document_number="DIFFERENT")),
           page(2, "continuation", number=3))],
    [group(page(0)), group(page(1), page(2, "appendix"))],
])
def test_inconclusive_groups_require_review(groups):
    assert classify(PHOTOS[:3], *groups)["requires_review"]


def test_explicit_uncertain_page_requires_review():
    result = classify(PHOTOS[:2], group(page(1)), uncertain=[{"page_index": 0, "reason": "Номер нечитаем"}])
    assert result["uncertain"][0]["page_index"] == 0 and result["requires_review"]


@pytest.mark.parametrize("groups,duplicates", [
    ([group(page(0))], []),
    ([group(page(0), page(0))], []),
    ([group(page(False), page(1))], []),
    ([group(page(0))], [{"page_index": 1, "duplicate_of": 1, "evidence": "fake"}]),
    ([group(page(0), page(1), page(2))], []),
])
def test_invalid_partition_rejected(groups, duplicates):
    with pytest.raises(ValueError):
        classify(PHOTOS[:2], *groups, duplicates=duplicates)


def test_limits_before_gateway_and_strict_json():
    with pytest.raises(ValueError):
        invoice_batch.classify_invoice_batch(PHOTOS * 5, chat=lambda *_a, **_k: pytest.fail("unexpected provider call"))
    with pytest.raises(ValueError):
        invoice_batch.classify_invoice_batch(PHOTOS[:1], model="test/vision",
            chat=lambda *_a, **_k: '{"groups":[],"groups":[],"duplicates":[],"uncertain":[]}')


def test_grouped_extraction_does_not_double_count_and_reports_source_pages():
    # The adapter receives a main-page roll-up plus 24 real rows on two sheets.
    # Same product on two sheets is not a duplicate item.
    items = [{"name": f"Деталь {i % 12}", "quantity": "1"} for i in range(24)]

    def gateway(model, messages, **_options):
        assert model == "test/vision"
        assert "сводная строка" in messages[0]["content"]
        assert sum(p["type"] == "image_url" for p in messages[1]["content"]) == 3
        return json.dumps({"draft": {"number": "TEST-1", "total": "24"}, "pages": [
            {"page": 1, "text": "Main", "items": [{"name": "Товары согласно приложению", "total": "24"}]},
            {"page": 2, "text": "Appendix", "items": items[:12] + [{"name": "Итого по странице", "total": "12"}]},
            {"page": 3, "text": "Continuation", "items": items[12:]},
        ]})

    result = invoice_vision.recognize_pages(PHOTOS[:3], model="test/vision", chat=gateway)
    assert result["draft"]["items"] == items
    assert result["draft"]["total"] == "24"
    assert result["item_source_pages"] == [2] * 12 + [3] * 12
    assert result["reviewed"] is False


def test_large_batch_stays_supported_but_oversized_group_requires_review():
    photos = [(f"photo-{i}".encode(), "image/png") for i in range(20)]
    oversized = group(page(0), *(page(i, "continuation", number=i + 1) for i in range(1, 6)))
    remaining = []
    for i in range(6, 20):
        identity = dict(IDENTITY, document_number=f"TEST-{i}")
        remaining.append(group(page(i, observed=identity), identity=identity))
    result = classify(photos, oversized, *remaining)
    assert result["requires_review"] and result["groups"][0]["requires_review"]
    assert not any(g["requires_review"] for g in result["groups"][1:])


def test_classifier_enforces_service_limits_before_using_gateway(monkeypatch):
    from app import invoice_service

    def unexpected(*_a, **_k):
        pytest.fail("unexpected provider call")

    assert (invoice_service.MAX_BATCH_PAGES, invoice_service.MAX_BATCH_BYTES) == (20, 64 * 1024**2)
    assert (invoice_service.MAX_PAGES, invoice_service.MAX_PAGE_BYTES) == (5, 24 * 1024**2)
    assert invoice_service.MAX_PHOTO == 8 * 1024**2
    for limit, value, photos in (
        ("MAX_BATCH_PAGES", 1, PHOTOS[:2]),
        ("MAX_BATCH_BYTES", 10, PHOTOS[:2]),
        ("MAX_PHOTO", 6, PHOTOS[:1]),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(invoice_service, limit, value)
            with pytest.raises(ValueError):
                invoice_batch.classify_invoice_batch(photos, model="test/vision", chat=unexpected)


@pytest.mark.parametrize("main_number", [None, 1])
def test_separately_numbered_appendix_starts_at_one(main_number):
    result = classify(PHOTOS[:3], group(page(0, "continuation", number=2, row=18),
                                      page(1, number=main_number), page(2, "appendix", number=1, row=1)))
    assert result["groups"][0]["page_indices"] == [1, 2, 0]
    assert not result["requires_review"]


def test_conflicting_appendix_page_and_row_order_requires_review():
    result = classify(PHOTOS[:3], group(page(0, "continuation", number=2, row=1),
                                      page(1), page(2, "appendix", number=1, row=18)))
    assert result["requires_review"]


def test_qualified_summary_excluded_without_losing_genuine_goods():
    from decimal import Decimal

    summary = "Товары согласно приложению № 1 на двух листах, 2 наименования"
    genuine = [
        {"name": "Крепёж согласно приложению № 1 на двух листах", "total": "5.00"},
        {"name": "Товары согласно приложению № 1 — комплект шайб", "total": "10.00"},
        {"name": "Товары согласно приложению № 1", "code": "ARTICLE-1", "total": "15.00"},
    ]
    payload = {"draft": {"total": "30.00"}, "pages": [
        {"page": 1, "text": summary, "items": [{"name": summary, "quantity": "1", "total": "25.00"}, genuine[0]]},
        {"page": 2, "text": "Appendix", "items": genuine[1:]},
    ]}
    result = invoice_vision.recognize_pages(PHOTOS[:2], model="test/vision",
                                            chat=lambda *_a, **_k: json.dumps(payload))
    assert result["draft"]["items"] == genuine
    assert sum(Decimal(item["total"]) for item in result["draft"]["items"]) == Decimal("30.00")
    assert result["item_source_pages"] == [1, 2, 2]


def test_quoted_provider_ordinals_are_normalized_before_ordering():
    result = classify(PHOTOS[:3], group(page(0, "continuation", number="2", row="18"),
                                      page(1, "appendix", number="1", row="1"), page(2)))
    assert not result["requires_review"]
    assert result["groups"][0]["page_indices"] == [2, 1, 0]
    assert [p["printed_page"] for p in result["groups"][0]["page_metadata"]] == [None, 1, 2]


@pytest.mark.parametrize("ordinal", ["01", "0", "1.0", "1/2", " 1", "١", "10001", True, 1.0])
def test_invalid_provider_ordinals_are_not_guessed(ordinal):
    with pytest.raises(ValueError):
        classify(PHOTOS[:2], group(page(0), page(1, "appendix", number=ordinal)))
