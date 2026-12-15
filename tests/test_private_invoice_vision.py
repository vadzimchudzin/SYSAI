"""Invoice-only provider boundary; all upstream responses are synthetic."""

from types import SimpleNamespace

import httpx
import pytest

from app import db, invoice_diagnostics, llm
from app.net import gateway
from app.net.models import NetSpend

_PRIVATE = "SYNTHETIC PRIVATE PHOTO OR PROVIDER ERROR"
_TEXT = '{"draft": {}}'


@pytest.fixture
def call(monkeypatch):
    monkeypatch.setattr(gateway.access, "rules_for", lambda _: {"models": {
        "tiers": ["vision"], "budget_day_usd": 0, "budget_project_usd": 0,
    }})
    monkeypatch.setattr(gateway.config, "openrouter_key", lambda: "mock-key")
    ctx = SimpleNamespace(agent_id=None, user_id=1, name="test-invoice-agent")
    messages = [{"role": "user", "content": _PRIVATE}]

    def run(choice, *, envelope=None, expected_calls=1):
        requests = []

        def post(url, *, json, **kwargs):
            requests.append(json)
            assert url.endswith("/chat/completions")
            assert json == {"model": "synthetic/vision", "messages": messages, "temperature": 0,
                            "max_tokens": 7001, "usage": {"include": True}, "user": ctx.name}
            return httpx.Response(200, json={"choices": [choice], "usage": {
                "prompt_tokens": 45, "completion_tokens": 7, "cost": 0.125,
            }, **(envelope or {})})

        monkeypatch.setattr(gateway.httpx, "post", post)
        try:
            return gateway.private_invoice_vision(ctx, "synthetic/vision", messages, max_tokens=7001, timeout=45)
        finally:
            assert len(requests) == expected_calls

    return run


def _assert_spend(ok):
    with db.SessionLocal() as session:
        spend = session.query(NetSpend).one()
        assert spend.ok is ok
        assert spend.skill == "invoice-recognition"
        assert (spend.prompt_tokens, spend.completion_tokens) == (45, 7)
        assert spend.cost == session.query(db.LlmSpend).one().cost == 0.125
        assert _PRIVATE not in spend.error
        assert bool(spend.error) is not ok


@pytest.mark.parametrize("status", [{}, {"finish_reason": None}, {"finish_reason": "stop"}])
def test_private_invoice_accepts_stop_and_legacy_mock_shapes(call, status):
    assert call({"message": {"content": _TEXT}, **status}) == _TEXT
    _assert_spend(True)


@pytest.mark.parametrize("choice,envelope,reason", [
    ({"finish_reason": "length", "message": {"content": _TEXT}}, {}, "provider_truncated"),
    ({"finish_reason": "length"}, {}, "provider_truncated"),
    ({"finish_reason": "content_filter", "message": {"content": _PRIVATE}}, {}, "provider_content_filtered"),
    ({"finish_reason": "error", "error": {"message": _PRIVATE}}, {"error": _PRIVATE}, "provider_completion_error"),
    ({"finish_reason": "stop", "message": {"refusal": _PRIVATE, "content": _TEXT}}, {}, "provider_refused"),
    ({"finish_reason": _PRIVATE, "message": {"content": _TEXT}}, {}, "provider_invalid_envelope"),
    ({"finish_reason": "length", "message": {"content": _PRIVATE}}, {"error": _PRIVATE}, "provider_invalid_envelope"),
    ({"message": {"content": [_PRIVATE]}}, {}, "provider_invalid_envelope"),
])
def test_private_invoice_rejects_failed_completions_and_preserves_cost(call, choice, envelope, reason):
    with pytest.raises(gateway.GatewayError) as caught:
        call(choice, envelope=envelope)
    exc = caught.value
    assert exc.status == 502 and exc.code == "upstream_error"
    assert isinstance(exc, llm.IncompleteResponse) is (reason == "provider_truncated")
    assert _PRIVATE not in str(exc) and _PRIVATE not in str(exc.body())
    diagnostic = invoice_diagnostics.from_exception(exc)
    assert diagnostic["stage"] == "provider" and diagnostic["reason"] == reason
    assert "повторная попытка" not in diagnostic["explanation"]
    assert "provider_status" not in diagnostic
    assert _PRIVATE not in str(diagnostic)
    _assert_spend(False)


@pytest.mark.parametrize("finish", ["length", "stop"])
def test_private_invoice_usage_blocks_paid_followup_when_budget_reached(call, monkeypatch, finish):
    monkeypatch.setattr(llm, "budget_usd", lambda: 0.125)
    choice = {"finish_reason": finish, "message": {"content": "{malformed"}}
    if finish == "length":
        with pytest.raises(llm.IncompleteResponse):
            call(choice)
    else:
        assert call(choice) == "{malformed"  # the invoice engine owns parsing
    _assert_spend(finish == "stop")
    with pytest.raises(gateway.GatewayError) as caught:
        call(choice, expected_calls=0)
    assert caught.value.status == 429 and caught.value.code == "budget_exceeded"
    with db.SessionLocal() as session:
        assert [row.cost for row in session.query(NetSpend).order_by(NetSpend.id)] == [0.125, 0]
        assert session.query(db.LlmSpend).count() == 1


@pytest.mark.parametrize("reason,eligible", [("malformed_result", True), ("provider_truncated", True),
                                             ("provider_timeout", False), ("provider_refused", False)])
def test_private_invoice_diagnostic_only_reports_recovery_on_eligible_marked_failures(reason, eligible):
    exc = invoice_diagnostics.InvoiceDiagnosticError(reason, _PRIVATE)
    original = invoice_diagnostics.from_exception(exc)
    exc.invoice_recovery_attempted = True
    after = invoice_diagnostics.from_exception(exc)
    assert (original != after) is eligible
    assert ("оригиналы сохранены" in after["explanation"]) is eligible
    assert _PRIVATE not in str(after)
