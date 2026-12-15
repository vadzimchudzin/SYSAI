"""Allowlisted invoice failure metadata. Never serialize exception messages."""

_REASONS = {
    "provider_timeout": ("provider", "Сервис распознавания не ответил вовремя. Повторите позже."),
    "provider_http_error": ("provider", "Сервис распознавания отклонил запрос. Повторите позже или обратитесь к администратору."),
    "provider_transport": ("provider", "Не удалось связаться с сервисом распознавания. Повторите позже."),
    "provider_invalid_envelope": ("provider", "Сервис распознавания вернул ответ без результата. Повторите позже или обратитесь к администратору."),
    "invalid_json": ("extraction", "Модель вернула некорректный JSON. Повторите распознавание или заполните накладную вручную."),
    "malformed_result": ("extraction", "Модель вернула строки или реквизиты в неподдерживаемом формате. Повторите распознавание или заполните их вручную."),
    "invalid_draft": ("extraction", "Не удалось разобрать поля накладной. Повторите распознавание или заполните их вручную."),
    "invalid_page_coverage": ("extraction", "В ответе модели не удалось подтвердить все страницы. Проверьте порядок и читаемость фото перед повтором."),
    "incomplete_rows": ("extraction", "Не удалось подтвердить все товарные строки. Сверьте черновик с оригиналом."),
    "original_unreadable": ("storage", "Не удалось открыть сохранённый оригинал. Проверьте, открывается ли фото, или обратитесь к администратору."),
    "recognition_failed": ("extraction", "Не удалось получить черновик. Повторите распознавание или заполните накладную вручную."),
}


class InvoiceDiagnosticError(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.invoice_reason = reason


def diagnostic(reason, provider_status=None):
    stage, explanation = _REASONS[reason]
    data = {"stage": stage, "reason": reason, "explanation": explanation}
    if reason == "provider_http_error" and type(provider_status) is int and 100 <= provider_status <= 599:
        data["provider_status"] = provider_status
    return data


def from_exception(exc, fallback="recognition_failed"):
    reason = getattr(exc, "invoice_reason", None)
    if type(reason) is not str or reason not in _REASONS:
        reason = fallback
    return diagnostic(reason, getattr(exc, "invoice_provider_status", None))
