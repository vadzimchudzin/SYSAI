import pytest

from app import ai_runtime, settings_store


def test_defaults_have_no_deliberate_response_delay():
    values = ai_runtime.current()
    assert values['burst_delay_ms'] == 0
    assert values['fast_reply'] is True
    assert values['style_rewrite'] is False


def test_settings_are_clamped_and_persisted():
    values = ai_runtime.clean({'runtime_request_timeout': '999',
                               'runtime_history_messages': '-9',
                               'runtime_reply_chars': 'invalid',
                               'runtime_fast_reply': 'on'})
    assert values['request_timeout'] == 90
    assert values['history_messages'] == 16
    assert values['reply_chars'] == 6000
    settings_store.set_many({'ai_runtime': values})
    assert ai_runtime.current() == values


def test_timeout_scope_restores_and_limits(monkeypatch):
    monkeypatch.setattr(ai_runtime.time, 'monotonic', lambda: 100)
    assert ai_runtime.bounded_timeout(90) == 90
    with ai_runtime.response_scope():
        assert ai_runtime.active()
        assert ai_runtime.bounded_timeout(90) == 20
        monkeypatch.setattr(ai_runtime.time, 'monotonic', lambda: 140)
        assert ai_runtime.bounded_timeout(90) == 5
        monkeypatch.setattr(ai_runtime.time, 'monotonic', lambda: 146)
        from app.llm import LLMError
        with pytest.raises(LLMError):
            ai_runtime.bounded_timeout(90)
    assert not ai_runtime.active()


def test_nested_scope_restores_outer_deadline(monkeypatch):
    monkeypatch.setattr(ai_runtime.time, 'monotonic', lambda: 100)
    with ai_runtime.response_scope():
        outer = ai_runtime._scope.deadline
        monkeypatch.setattr(ai_runtime.time, 'monotonic', lambda: 110)
        with ai_runtime.response_scope():
            assert ai_runtime._scope.deadline == outer + 10
        assert ai_runtime._scope.deadline == outer


def test_http_phase_timeout_does_not_exceed_small_positive_remainder(monkeypatch):
    monkeypatch.setattr(ai_runtime.time, 'monotonic', lambda: 100)
    with ai_runtime.response_scope():
        deadline = ai_runtime._scope.deadline
        monkeypatch.setattr(ai_runtime.time, 'monotonic', lambda: deadline - 0.02)
        assert ai_runtime.bounded_timeout(90) == pytest.approx(0.02)
