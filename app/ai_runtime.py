"""Bounded, per-conversation response settings. Never grant permissions."""
import contextlib
import threading
import time

from . import settings_store

LIMITS = {
    "request_timeout": (5, 90, 20),
    "response_budget": (15, 180, 45),
    "burst_delay_ms": (0, 2500, 0),
    "history_messages": (16, 100, 40),
    "history_chars": (4000, 48000, 16000),
    "reply_chars": (900, 12000, 6000),
}
LABELS = {"request_timeout": "Ожидание одного запроса к модели, секунд",
          "response_budget": "Бюджет ожидания моделей на ответ, секунд",
          "burst_delay_ms": "Сбор быстрых сообщений, миллисекунд",
          "history_messages": "Последних сообщений в контексте",
          "history_chars": "Объём свежей истории, символов",
          "reply_chars": "Максимальная длина ответа, символов"}
DEFAULT_FLAGS = {"fast_reply": True, "style_rewrite": False}
_scope = threading.local()


def _number(raw, low, high, default):
    try:
        return min(high, max(low, int(raw)))
    except (ValueError, TypeError, OverflowError):
        return default


def current():
    saved = settings_store.get("ai_runtime") or {}
    if not isinstance(saved, dict):
        saved = {}
    values = {key: _number(saved.get(key), *bounds) for key, bounds in LIMITS.items()}
    values.update({key: bool(saved.get(key, default)) for key, default in DEFAULT_FLAGS.items()})
    return values


def clean(form):
    values = {key: _number(form.get("runtime_" + key), *bounds) for key, bounds in LIMITS.items()}
    values.update({key: bool(form.get("runtime_" + key)) for key in DEFAULT_FLAGS})
    return values


@contextlib.contextmanager
def response_scope():
    previous = getattr(_scope, "deadline", None)
    _scope.deadline = time.monotonic() + current()["response_budget"]
    try:
        yield
    finally:
        _scope.deadline = previous


def bounded_timeout(requested):
    deadline = getattr(_scope, "deadline", None)
    if deadline is None:
        return requested
    from .llm import LLMError
    request_timeout = current()["request_timeout"]
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise LLMError("Истекло время ожидания ответа Сияй")
    return min(requested, request_timeout, remaining)


def active():
    return getattr(_scope, "deadline", None) is not None
