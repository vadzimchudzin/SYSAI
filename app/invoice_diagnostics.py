"""Allowlisted invoice failure metadata. Never serialize exception messages."""

_REASONS = {
    "provider_timeout": ("provider", "Сервис распознавания не ответил вовремя. Повторите позже."),
    "provider_http_error": ("provider", "Сервис распознавания отклонил запрос. Повторите позже или обратитесь к администратору."),
    "provider_transport": ("provider", "Не удалось связаться с сервисом распознавания. Повторите позже."),
    "provider_invalid_envelope": ("provider", "Сервис распознавания вернул ответ без результата. Повторите позже или обратитесь к администратору."),
    "provider_truncated": ("provider", "Ответ сервиса распознавания оборвался из-за ограничения длины."),
    "provider_content_filtered": ("provider", "Сервис распознавания заблокировал ответ. Обратитесь к администратору."),
    "provider_completion_error": ("provider", "Сервис распознавания не завершил ответ. Повторите позже."),
    "provider_refused": ("provider", "Сервис распознавания отказался вернуть результат. Обратитесь к администратору."),
    "invalid_json": ("extraction", "Не удалось прочитать ответ модели."),
    "malformed_result": ("extraction", "Модель вернула строки или реквизиты в неподдерживаемом формате."),
    "invalid_draft": ("extraction", "Не удалось разобрать поля накладной."),
    "invalid_page_coverage": ("extraction", "В ответе модели не удалось подтвердить все страницы. Проверьте порядок и читаемость фото перед повтором."),
    "incomplete_rows": ("extraction", "Не удалось подтвердить все товарные строки. Сверьте черновик с оригиналом."),
    "original_unreadable": ("storage", "Не удалось открыть сохранённый оригинал. Проверьте, открывается ли фото, или обратитесь к администратору."),
    "recognition_failed": ("extraction", "Не удалось получить черновик. Попробуйте повторить распознавание."),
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
    data = diagnostic(reason, getattr(exc, "invoice_provider_status", None))
    if (reason in ("invalid_json", "malformed_result", "invalid_draft", "invalid_page_coverage", "provider_truncated")
            and getattr(exc, "invoice_recovery_attempted", None) is True):
        data["explanation"] += " Автоматическая повторная попытка не помогла. Загруженные оригиналы сохранены."
    return data
