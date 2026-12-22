"""HTTP connector between SYSAI invoices and a 1C:Enterprise HTTP service.

The 1C side contract lives in integrations/1c/README.md and is implemented by
integrations/1c/HttpService.bsl:

    POST <base>/hs/sysai/invoice   — accepts a sysai.invoice.exchange v1 package
    GET  <base>/hs/sysai/catalog   — returns catalog positions with mass

The connector refuses redirects so the bearer token never follows a redirect
to another host, bounds every response and fails closed on unexpected shapes.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
import os
import re
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx

from .invoice_catalog import _COLUMNS
from .invoice_exchange import EXCHANGE_FORMAT, EXCHANGE_VERSION

SERVICE_PREFIX = "/hs/sysai"
DEFAULT_TIMEOUT = 30.0
MAX_INVOICE_RESPONSE_BYTES = 1 * 1024 * 1024
MAX_CATALOG_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_CATALOG_XLSX_BYTES = 8 * 1024 * 1024
MAX_CATALOG_PAGES = 100
# The catalog workbook allows 50 000 rows including the header row.
MAX_CATALOG_ITEMS = 49999
MAX_PACKAGE_BYTES = 4 * 1024 * 1024

_EXCHANGE_ID = re.compile(r"[0-9a-f]{64}")
_DOCUMENT_ID = re.compile(r"[0-9a-f]{32}")
_MASS = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_CATALOG_TEXT = {
    "code": 100, "article": 200, "name": 1000, "full_name": 2000,
    "unit": 100, "item_class": 500, "purchase_location": 500,
}


class OneCError(Exception):
    """A connector failure with a machine-readable code and a user-facing message."""

    def __init__(self, code: str, message: str, *, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass(frozen=True)
class OneCSettings:
    url: str = ""
    token: str = ""
    timeout: float = DEFAULT_TIMEOUT

    @property
    def configured(self) -> bool:
        return bool(self.url and self.token)


def normalize_base_url(value: str) -> str:
    """Validate and normalize the 1C base address (for example http://server/base)."""
    text = (value or "").strip()
    if not text:
        return ""
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Адрес 1С должен быть вида http://сервер/база")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Адрес 1С не должен содержать логин, пароль, параметры или якорь")
    path = parts.path.rstrip("/")
    if path.lower().endswith(SERVICE_PREFIX):
        path = path[:-len(SERVICE_PREFIX)].rstrip("/")
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def settings_from_env(environ=None) -> OneCSettings:
    env = os.environ if environ is None else environ
    try:
        url = normalize_base_url(env.get("SYSAI_1C_URL", ""))
    except ValueError:
        url = ""
    return OneCSettings(url=url, token=(env.get("SYSAI_1C_TOKEN") or "").strip())


def _require_settings(settings: OneCSettings | None) -> OneCSettings:
    if not isinstance(settings, OneCSettings) or not settings.configured:
        raise OneCError("not_configured", "Коннектор 1С не настроен: укажите адрес и токен 1С в настройках")
    return settings


def _new_client(settings: OneCSettings) -> httpx.Client:
    timeout = httpx.Timeout(settings.timeout, connect=min(settings.timeout, 10.0))
    return httpx.Client(timeout=timeout, follow_redirects=False)


def _headers(settings: OneCSettings, extra: dict | None = None) -> dict:
    headers = {"Accept": "application/json", "Authorization": f"Bearer {settings.token}"}
    if extra:
        headers.update(extra)
    return headers


def _message_of(data) -> str:
    if isinstance(data, dict) and isinstance(data.get("message"), str):
        return " ".join(data["message"].split())[:500]
    return ""


def _read_json(response, limit: int) -> dict:
    declared = response.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise OneCError("invalid_response", "1С вернула слишком большой ответ", status=response.status_code)
    chunks, total = [], 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > limit:
            raise OneCError("invalid_response", "1С вернула слишком большой ответ", status=response.status_code)
        chunks.append(chunk)
    try:
        data = json.loads(b"".join(chunks).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise OneCError("invalid_response", "1С вернула ответ не в формате JSON", status=response.status_code) from None
    if not isinstance(data, dict):
        raise OneCError("invalid_response", "1С вернула неожиданный ответ", status=response.status_code)
    return data


def _http_error(status: int, data, *, what: str) -> OneCError:
    message = _message_of(data)
    if status in (401, 403):
        return OneCError("auth", "1С отклонила токен коннектора — проверьте токен в настройках 1С и SYSAI", status=status)
    if 400 <= status < 500:
        return OneCError("rejected", message or f"1С отклонила {what}", status=status)
    if status >= 500:
        return OneCError("unreachable", "Сервис 1С временно недоступен", status=status)
    return OneCError("upstream", f"Сервис 1С ответил ошибкой {status}" + (f": {message}" if message else ""), status=status)


def _envelope(package) -> dict:
    if isinstance(package, (bytes, bytearray)):
        if len(package) > MAX_PACKAGE_BYTES:
            raise OneCError("invalid_package", "Пакет для 1С слишком большой")
        try:
            package = bytes(package).decode("utf-8")
        except UnicodeDecodeError:
            raise OneCError("invalid_package", "Пакет для 1С повреждён") from None
    if isinstance(package, str):
        if len(package.encode("utf-8")) > MAX_PACKAGE_BYTES:
            raise OneCError("invalid_package", "Пакет для 1С слишком большой")
        try:
            package = json.loads(package)
        except ValueError:
            raise OneCError("invalid_package", "Пакет для 1С не является JSON") from None
    if not isinstance(package, dict):
        raise OneCError("invalid_package", "Пакет для 1С должен быть объектом")
    if package.get("format") != EXCHANGE_FORMAT or package.get("version") != EXCHANGE_VERSION:
        raise OneCError("invalid_package", "Неизвестный формат пакета для 1С")
    if not isinstance(package.get("exchange_id"), str) or not _EXCHANGE_ID.fullmatch(package["exchange_id"]):
        raise OneCError("invalid_package", "В пакете нет корректного exchange_id")
    if not isinstance(package.get("source_document_id"), str) or not _DOCUMENT_ID.fullmatch(package["source_document_id"]):
        raise OneCError("invalid_package", "В пакете нет корректного source_document_id")
    if type(package.get("revision")) is not int or package["revision"] < 1:
        raise OneCError("invalid_package", "В пакете нет корректной ревизии")
    if not isinstance(package.get("draft"), dict):
        raise OneCError("invalid_package", "В пакете нет черновика накладной")
    return package


def _clean_text(value, limit: int) -> str:
    return " ".join(str(value).split())[:limit]


def _document_result(data, exchange_id: str) -> dict:
    status = data.get("status")
    if status not in ("created", "exists"):
        raise OneCError("invalid_response", "1С вернула неизвестный статус приёма накладной")
    if data.get("exchange_id") != exchange_id:
        raise OneCError("invalid_response", "Ответ 1С относится к другому пакету")
    document = data.get("document")
    if not isinstance(document, dict):
        raise OneCError("invalid_response", "В ответе 1С нет сведений о документе")
    number = document.get("number")
    if not isinstance(number, (str, int)) or isinstance(number, bool) or not _clean_text(number, 100):
        raise OneCError("invalid_response", "В ответе 1С нет номера документа")
    result_document = {"number": _clean_text(number, 100)}
    for field in ("date", "ref"):
        value = document.get(field)
        if value is not None:
            if not isinstance(value, str):
                raise OneCError("invalid_response", f"Некорректное поле {field} в ответе 1С")
            result_document[field] = _clean_text(value, 300)
    link = document.get("link")
    if isinstance(link, str) and link.strip():
        parts = urlsplit(link.strip())
        if parts.scheme in ("http", "https") and parts.netloc and len(link.strip()) <= 1000:
            result_document["link"] = link.strip()
    return {"status": status, "exchange_id": exchange_id, "document": result_document,
            "message": _message_of(data)}


def send_invoice(package, *, settings: OneCSettings | None, client: httpx.Client | None = None) -> dict:
    """POST an approved exchange package to the 1C HTTP service.

    Returns {"status": "created"|"exists", "exchange_id", "document": {...}, "message"}.
    A retry of the same exchange_id returns status "exists" with the same document.
    """
    settings = _require_settings(settings)
    envelope = _envelope(package)
    exchange_id = envelope["exchange_id"]
    payload = json.dumps(envelope, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(payload) > MAX_PACKAGE_BYTES:
        raise OneCError("invalid_package", "Пакет для 1С слишком большой")
    url = f"{settings.url}{SERVICE_PREFIX}/invoice"
    headers = _headers(settings, {"Content-Type": "application/json; charset=utf-8", "Idempotency-Key": exchange_id})
    own = client is None
    http = client or _new_client(settings)
    try:
        try:
            with http.stream("POST", url, content=payload, headers=headers) as response:
                data = _read_json(response, MAX_INVOICE_RESPONSE_BYTES)
                status = response.status_code
        except httpx.TimeoutException:
            raise OneCError("unreachable", "1С не ответила вовремя") from None
        except httpx.HTTPError:
            raise OneCError("unreachable", "Не удалось связаться с 1С — проверьте адрес и доступность сервера") from None
    finally:
        if own:
            http.close()
    if 200 <= status < 300:
        return _document_result(data, exchange_id)
    raise _http_error(status, data, what="накладную")


def _mass(value, field: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise OneCError("invalid_catalog", f"Некорректная масса «{field}» в каталоге 1С")
    text = str(value).strip().replace(",", ".")
    if not text:
        return ""
    if not _MASS.fullmatch(text):
        raise OneCError("invalid_catalog", f"Некорректная масса «{field}» в каталоге 1С")
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise OneCError("invalid_catalog", f"Некорректная масса «{field}» в каталоге 1С") from None
    if number < 0 or number > Decimal("1000000000"):
        raise OneCError("invalid_catalog", f"Некорректная масса «{field}» в каталоге 1С")
    if number == 0:
        return ""
    return format(number.normalize(), "f")


def _catalog_item(raw) -> dict:
    if not isinstance(raw, dict):
        raise OneCError("invalid_catalog", "Каталог 1С вернул позицию неожиданного вида")
    item = {}
    for field, limit in _CATALOG_TEXT.items():
        value = raw.get(field)
        if value is None:
            value = ""
        if not isinstance(value, str) or len(value) > limit * 4:
            raise OneCError("invalid_catalog", f"Некорректное поле «{field}» в каталоге 1С")
        item[field] = _clean_text(value, limit)
    if not item["code"] or not item["name"]:
        raise OneCError("invalid_catalog", "В каталоге 1С есть позиция без кода или наименования")
    for field in ("gross_mass", "net_mass"):
        item[field] = _mass(raw.get(field), field)
    return item


def fetch_catalog(*, settings: OneCSettings | None, client: httpx.Client | None = None) -> list[dict]:
    """Read the 1C catalog through GET /hs/sysai/catalog, following next_cursor pages."""
    settings = _require_settings(settings)
    base = f"{settings.url}{SERVICE_PREFIX}/catalog"
    headers = _headers(settings)
    own = client is None
    http = client or _new_client(settings)
    items: list[dict] = []
    cursor: str | None = None
    seen: set[str] = set()
    try:
        for _ in range(MAX_CATALOG_PAGES):
            url = base if cursor is None else f"{base}?{urlencode({'cursor': cursor})}"
            try:
                with http.stream("GET", url, headers=headers) as response:
                    data = _read_json(response, MAX_CATALOG_RESPONSE_BYTES)
                    status = response.status_code
            except httpx.TimeoutException:
                raise OneCError("unreachable", "1С не ответила вовремя при выгрузке каталога") from None
            except httpx.HTTPError:
                raise OneCError("unreachable", "Не удалось связаться с 1С — проверьте адрес и доступность сервера") from None
            if not (200 <= status < 300):
                raise _http_error(status, data, what="запрос каталога")
            if data.get("status") not in (None, "ok", "success"):
                raise OneCError("invalid_response", "1С вернула неизвестный статус каталога")
            page = data.get("items")
            if not isinstance(page, list):
                raise OneCError("invalid_response", "В ответе 1С нет списка позиций каталога")
            items.extend(_catalog_item(raw) for raw in page)
            if len(items) > MAX_CATALOG_ITEMS:
                raise OneCError("invalid_catalog", "Каталог 1С слишком большой")
            following = data.get("next_cursor")
            if following in (None, ""):
                break
            if not isinstance(following, str) or len(following) > 200 or following in seen:
                raise OneCError("invalid_response", "1С вернула некорректный курсор каталога")
            seen.add(following)
            cursor = following
        else:
            raise OneCError("invalid_response", "1С вернула слишком много страниц каталога")
    finally:
        if own:
            http.close()
    if not items:
        raise OneCError("invalid_catalog", "1С вернула пустой каталог")
    return items


def catalog_to_xlsx(items: list[dict]) -> bytes:
    """Build an XLSX workbook with the columns the invoice catalog reader expects."""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Каталог"
    fields = list(_COLUMNS)

    def append_values(row):
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            # Values come from an external 1C database: keep them as text so a
            # leading "=" is never stored as an executable formula.
            if cell.data_type == "f":
                cell.data_type = "s"

    append_values(list(_COLUMNS.values()))
    for item in items:
        append_values([str(item.get(field, "")) for field in fields])
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()
