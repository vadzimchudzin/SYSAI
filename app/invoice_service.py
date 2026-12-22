"""Supplier-invoice workspace. The standalone browser app is not mounted in the cabinet.

Run locally with an absolute, dedicated storage directory outside the checkout:
    INVOICE_STORAGE=/tmp/sysai-invoices INVOICE_LOCAL_DEV=1 \
      python -m uvicorn app.invoice_service:create_from_env --factory \
      --host 127.0.0.1 --port 8085 --no-proxy-headers

Set INVOICE_CATALOG to a local .xlsx catalog file (requires openpyxl). Instead of INVOICE_LOCAL_DEV, set
INVOICE_TOKEN to a strong random secret (browser Basic user: invoice; MCP:
Bearer token). Use HTTPS outside loopback. One token is one private workspace,
not a multi-tenant login system. Install Pillow for validated photo uploads.
With INVOICE_SETTINGS_DATABASE_URL (read-only SYSAI settings) recognition is
on automatically: it uses the cabinet's OpenRouter key and vision_model, with
no enable flag or mode choice. Uploading never calls a model; OpenRouter
recognition requires separate consent for that photo. Set
INVOICE_OCR_MODE=local only for the offline Tesseract fallback (text only, no network).
An initial model proposal can become a saved, unconfirmed draft. Human review
and confirmation are required before download. PDFs and HEIC are unsupported.

The /api/invoices/batches collection accepts ordered multipart `pages` (up to
20 JPEG/PNG files, 64 MiB total). Upload has no model side effects. Optionally
supply Idempotency-Key for a retry of the same ordered photos. POST an explicit
/recognize request, then poll GET for the durable state. If grouping requires
review, POST /confirm with an ordered partition of zero-based page indices
before submitting a new recognition request. Invoice cards retain the regular
review/export flow; a retry never reprocesses a successfully saved draft.
"""
from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import hashlib
import hmac
from io import BytesIO
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore, Lock
import time
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from PIL import Image
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header

from . import config, invoice_diagnostics, invoice_draft as draftlib, one_c_connector
from .invoice_diagnostics import InvoiceDiagnosticError
from .invoice_exchange import export_exchange

MAX_PHOTO = 8 * 1024 * 1024
MAX_PAGES = 5
MAX_PAGE_BYTES = 24 * 1024 * 1024
MAX_BATCH_PAGES = 20
MAX_BATCH_BYTES = 64 * 1024 * 1024
BATCH_LIST_LIMIT = 25
_BATCH_WORKER_LIMIT = 4
_BATCH_WORKERS = BoundedSemaphore(_BATCH_WORKER_LIMIT)
_BATCH_EXECUTOR = ThreadPoolExecutor(max_workers=_BATCH_WORKER_LIMIT, thread_name_prefix="invoice-batch")
MAX_MULTIPART_OVERHEAD = 64 * 1024
MAX_OCR_TEXT = 200_000
MAX_JSON = 512 * 1024
MAX_PIXELS = 20_000_000
MAX_ITEMS = 100
MCP_DRAFT_PAGE = 25
DOC_ID = r"[0-9a-f]{32}"
# In-process ASGI marker only; request headers and JSON cannot opt into this guard.
CHAT_EDIT_GUARD = object()
PHOTO_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png"}
GENERIC = "Generic invoice draft export — not a 1C import file"
EXCHANGE_1C = "For 1C external processing — requires configuration; not a native import or .epf"
EXPORT_FORMATS = ("json", "csv", "exchange1c")
DOWNLOAD_FORMATS = (*EXPORT_FORMATS, "xlsx")
BATCH_EXPORT_FORMATS = ("csv", "xlsx", "exchange1c")
MAX_EXPORT_DOCUMENTS = 48
MAX_EXPORT_INPUT_BYTES = 16 * 1024 * 1024
MAX_EXPORT_ARCHIVE_BYTES = 8 * 1024 * 1024
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PROTOCOL = "2025-03-26"


def _authenticated(request: Request, token: str | None, local_dev: bool) -> bool:
    credentials = request.headers.get("authorization", "")
    scheme, _, supplied = credentials.partition(" ")
    if token and scheme.lower() == "bearer":
        return hmac.compare_digest(supplied.encode(), token.encode())
    if token and scheme.lower() == "basic":
        try:
            username, sep, password = base64.b64decode(supplied, validate=True).partition(b":")
            return username == b"invoice" and bool(sep) and hmac.compare_digest(password, token.encode())
        except ValueError:
            return False
    if not token and local_dev and request.client:
        if any(n in request.headers for n in ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip")):
            return False
        if request.url.hostname not in {"localhost", "127.0.0.1", "::1"}:
            return False
        try:
            return ipaddress.ip_address(request.client.host).is_loopback
        except ValueError:
            return False
    return False


async def _body(request, maximum):
    length = request.headers.get("content-length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,18}", length):
            raise HTTPException(400, "Invalid Content-Length")
        if int(length) > maximum:
            raise HTTPException(413, "Request exceeds the size limit")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > maximum:
            raise HTTPException(413, "Request exceeds the size limit")
        data.extend(chunk)
    return bytes(data)


def _media_type(request):
    return request.headers.get("content-type", "").partition(";")[0].strip().lower()


async def _json(request):
    if _media_type(request) != "application/json":
        raise HTTPException(415, "Expected application/json")
    body = await _body(request, MAX_JSON)
    try:
        return json.loads(body.decode("utf-8"), parse_constant=_bad_json)
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid JSON") from None


def _bad_json(_):
    raise ValueError("nonfinite JSON number")


def _check_photo(data, declared):
    try:
        with Image.open(BytesIO(data), formats=list(PHOTO_TYPES)) as image:
            actual = PHOTO_TYPES.get(image.format)
            if actual != declared:
                raise HTTPException(415, "Photo does not match its declared format")
            if image.width * image.height > MAX_PIXELS or getattr(image, "n_frames", 1) != 1:
                raise HTTPException(413, "Only single photos up to 20 megapixels are supported")
            image.verify()
        with Image.open(BytesIO(data), formats=list(PHOTO_TYPES)) as image:
            image.load()
    except Image.DecompressionBombError:
        raise HTTPException(413, "Photo exceeds the pixel limit") from None
    except (OSError, SyntaxError, ValueError, OverflowError):
        raise HTTPException(415, "Not a readable JPEG or PNG photo") from None


def _multipart_pages(content_type, data, *, max_pages=None, max_bytes=None, minimum=2):
    max_pages = MAX_PAGES if max_pages is None else max_pages
    max_bytes = MAX_PAGE_BYTES if max_bytes is None else max_bytes
    _, params = parse_options_header(content_type)
    boundary = params.get(b"boundary", b"")
    if not re.fullmatch(rb"[ -~]{1,70}", boundary) or boundary.endswith(b" "):
        raise HTTPException(400, "Invalid multipart boundary")
    pages = []
    headers = {}
    name, value, photo = bytearray(), bytearray(), bytearray()
    total = header_bytes = 0
    mime = None
    complete = False

    def part_begin():
        nonlocal mime
        if len(pages) >= max_pages:
            raise HTTPException(413, f"Upload at most {max_pages} pages")
        headers.clear()
        mime = None

    def header_chunk(target, chunk, start, end):
        nonlocal header_bytes
        header_bytes += end - start
        if header_bytes > MAX_MULTIPART_OVERHEAD:
            raise HTTPException(413, "Multipart headers exceed the size limit")
        target.extend(memoryview(chunk)[start:end])

    def header_end():
        key = bytes(name).lower()
        if key not in {b"content-type", b"content-disposition"} or key in headers:
            raise HTTPException(400, "Invalid multipart page headers")
        headers[key] = bytes(value)
        name.clear()
        value.clear()

    def headers_finished():
        nonlocal mime
        disposition, options = parse_options_header(headers.get(b"content-disposition", b""))
        if disposition != b"form-data" or options.get(b"name") != b"pages" or not options.get(b"filename"):
            raise HTTPException(422, "Expected ordered file parts named pages")
        mime = headers.get(b"content-type", b"").decode("latin-1").strip().lower()
        if mime not in PHOTO_TYPES.values():
            raise HTTPException(415, "Upload JPEG or PNG pages")

    def part_data(chunk, start, end):
        nonlocal total
        total += end - start
        if total > max_bytes or len(photo) + end - start > MAX_PHOTO:
            raise HTTPException(413, "Invoice pages exceed the size limit")
        photo.extend(memoryview(chunk)[start:end])

    def part_end():
        pages.append((bytes(photo), mime))
        photo.clear()

    def end():
        nonlocal complete
        complete = True

    parser = MultipartParser(boundary, {
        "on_part_begin": part_begin,
        "on_header_field": lambda chunk, start, end: header_chunk(name, chunk, start, end),
        "on_header_value": lambda chunk, start, end: header_chunk(value, chunk, start, end),
        "on_header_end": header_end, "on_headers_finished": headers_finished,
        "on_part_data": part_data, "on_part_end": part_end, "on_end": end,
    })
    try:
        parser.write(data)
    except MultipartParseError:
        raise HTTPException(400, "Malformed multipart invoice upload") from None
    if not complete:
        raise HTTPException(400, "Incomplete multipart invoice upload")
    if len(pages) < minimum:
        raise HTTPException(422, "Upload at least one page" if minimum == 1 else "Upload at least two pages")
    return pages


def _pages(card):
    return card.get("pages") or [{"page": 1, "mime": card["mime"]}]


def _original_name(page):
    return "original" if page == 1 else f"original-{page}"


def _fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path, data, *, identity=False):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(tmp, path)
            key = _catalog_file_key(os.fstat(stream.fileno())) if identity else None
        _fsync_directory(path.parent)
        return key
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _draft_fields(value):
    if not isinstance(value, dict) or set(value) - {*draftlib.HEADER_FIELDS, "items"}:
        raise HTTPException(422, "Expected an invoice draft with known header fields and items")
    rows = value.get("items", [])
    if not isinstance(rows, list) or len(rows) > MAX_ITEMS:
        raise HTTPException(422, f"Expected up to {MAX_ITEMS} invoice lines")

    def fields(obj, allowed):
        if not isinstance(obj, dict) or set(obj) - set(allowed):
            raise HTTPException(422, "Unknown or malformed invoice fields")
        for val in obj.values():
            if val is None or type(val) is int and val.bit_length() <= 80:
                continue
            if not isinstance(val, str) or len(val) > 2000:
                raise HTTPException(422, "Use text, exact integers, or null for draft fields")
            try:
                val.encode("utf-8")
            except UnicodeError:
                raise HTTPException(422, "Invalid text encoding") from None
        return obj

    return {**fields({k: v for k, v in value.items() if k != "items"}, draftlib.HEADER_FIELDS),
            "items": [fields(row, draftlib.ITEM_FIELDS) for row in rows]}


def _recognition_result(result, *, strict=False):
    # Local OCR provides text; model providers may additionally include a raw reply and a proposed draft.
    text = result.get("raw_reply") or (result.get("text") or "").strip()
    if strict and len(text) > MAX_OCR_TEXT:
        raise InvoiceDiagnosticError("invalid_draft", "Combined OCR text exceeds the size limit")
    text = text[:MAX_OCR_TEXT]
    engine = (result.get("engine") or "recognition")[:100]
    all_warnings = result.get("warnings", [])
    warnings = [str(w)[:500] for w in all_warnings[:20]]
    if strict and (len(all_warnings) > 20 or any(len(str(w)) > 500 for w in all_warnings[:20])):
        warnings.append("Часть предупреждений сокращена. Проверьте все страницы оригинала.")
    for value in [text, engine, *warnings]:
        value.encode("utf-8")
    quality = {k: result[k] for k in ("word_count", "low_confidence_words", "rotation_degrees")
               if type(result.get(k)) is int and 0 <= result[k] <= 200_000}
    suggestion = None
    if result.get("draft") is not None:
        try:
            fields = result["draft"]
            if strict and (not isinstance(fields, dict) or not isinstance(fields.get("items"), list)
                           or any(not isinstance(row, dict) for row in fields["items"])):
                raise ValueError("Malformed combined draft")
            claim = {key: fields[key] for key in draftlib.HEADER_FIELDS if key in fields}
            # Never import model-generated catalog selections, validation, or confirmation flags.
            item_fields = set(draftlib.ITEM_FIELDS) - {"material_id", "material_status"}
            claim["items"] = [{key: row[key] for key in item_fields if key in row} for row in fields.get("items", [])]
            candidate = _draft_fields(claim)
            # Prefer the validator's canonical date/decimal strings where it
            # can parse them. Keep unreadable/invalid source input so the
            # reviewer can see and correct positional validation errors.
            normalized = draftlib.validate_draft(candidate)
            for key in ("date", "subtotal", "vat", "total"):
                if candidate.get(key) is not None and normalized[key] is not None:
                    candidate[key] = normalized[key]
            for item, normalized_item in zip(candidate["items"], normalized["items"]):
                for key in ("quantity", "unit_price", "subtotal", "vat_rate", "vat", "total"):
                    if item.get(key) is not None and normalized_item[key] is not None:
                        item[key] = normalized_item[key]
            if len(json.dumps(candidate, ensure_ascii=False).encode("utf-8")) > MAX_JSON // 2:
                raise ValueError("model draft exceeds the size limit")
            values = [value for key, value in candidate.items() if key != "items"]
            values += [value for item in candidate["items"] for value in item.values()]
            if any(value is not None and str(value).strip() for value in values):
                suggestion = candidate
        except (AttributeError, ValueError, KeyError, TypeError, HTTPException):
            if strict:
                raise InvoiceDiagnosticError("malformed_result", "Invalid combined draft") from None
            warnings.append("Не удалось разобрать предложенные поля. Сверьтесь с оригиналом и заполните вручную.")
    validation = draftlib.validate_draft(suggestion) if suggestion is not None else None
    return {"ocr_text": text, "ocr_engine": engine, "ocr_warnings": warnings, "ocr_quality": quality,
            "ocr_suggestion": suggestion, "ocr_validation": validation, "ocr_error": None,
            "ocr_status": "draft_ready" if suggestion is not None else "text_ready" if text else "empty"}


def _blocking_issues(validation):
    return {(issue["path"], issue["code"]) for issue in (validation or {}).get("issues", [])
            if issue["severity"] == "error"}


def _photo_filename(mime):
    return "original.jpeg" if mime == "image/jpeg" else "original.png"


def _local_page_results(pages, runner):
    result = {"pages": [], "warnings": []}
    for number, (data, mime) in enumerate(pages, 1):
        page = runner(data, mime, _photo_filename(mime))
        result["pages"].append({"page": number, "text": page.get("text")})
        result["warnings"].extend(f"Страница {number}: {w}" for w in page.get("warnings", []))
        result["engine"] = page.get("engine")
    return result


def _incomplete_pages(result, pages, page_indices, page_metadata, prior):
    draft = result.get("draft")
    rows = draft.get("items") if isinstance(draft, dict) else None
    sources = result.get("item_source_pages")
    if (not isinstance(rows, list) or not isinstance(sources, list) or len(sources) != len(rows)
            or any(type(i) is not int or not 1 <= i <= len(pages) for i in sources)):
        return [], prior  # A retry without attribution cannot clear already-observed omissions.
    by_index = {entry["page_index"]: entry for entry in page_metadata
                if isinstance(entry, dict) and type(entry.get("page_index")) is int}
    warnings, deficits = [], {}
    earlier_ledgers = set()
    for i, page in enumerate(pages, 1):
        extracted = sources.count(i)
        metadata = by_index.get(page_indices[i - 1], {}) if i <= len(page_indices) else {}
        start = metadata.get("first_item_number")
        anchored = (metadata.get("role") in ("appendix", "continuation")
                    and type(start) is int and 1 <= start <= 10000)
        ordinals = page.get("printed_item_ordinals")
        # Count only explicitly observed row starts on this physical page. Never
        # extrapolate across missing ordinals, numbering restarts, or totals.
        if (isinstance(ordinals, list) and 0 < len(ordinals) <= MAX_ITEMS
                and all(type(n) is int and 1 <= n <= 10000 for n in ordinals)
                and len(set(ordinals)) == len(ordinals)):
            observed = len(ordinals)
            ledger = frozenset(ordinals)
            # A continued table may repeat its headings, and OCR need not read every
            # ordinal. Reject only an entire ledger already corroborated on an earlier
            # page when all of its ordinals precede this page's classified first row.
            if anchored and extracted and ledger in earlier_ledgers and max(ledger) < start:
                raise InvoiceDiagnosticError("invalid_page_coverage", "Repeated row ordinals contradict the classified page")
            if (metadata.get("role") in ("main", "appendix", "continuation")
                    and type(start) is int and start == min(ledger) and extracted >= observed):
                earlier_ledgers.add(ledger)
        else:
            observed = 0
        lower_bound = max(observed, int(anchored), prior.get(str(i), 0))
        if lower_bound <= extracted:
            continue
        deficits[str(i)] = lower_bound
        if lower_bound == 1 and anchored and not observed:
            warnings.append(f"Страница {i}: распознавание неполное — видна товарная позиция № {start}, "
                            "но строки не извлечены. Сверьте с оригиналом.")
        else:
            warnings.append(f"Страница {i}: распознавание неполное — видно не менее {lower_bound} "
                            f"товарных строк, извлечено {extracted}. Сверьте с оригиналом.")
    return warnings, deficits


def _group_recognition_result(result, count, *, require_draft, page_indices=(), page_metadata=(),
                              prior_incomplete=None):
    pages = result.get("pages")
    if (not isinstance(pages, list) or len(pages) != count
            or any(not isinstance(page, dict) or type(page.get("page")) is not int or page["page"] != i
                   or not isinstance(page.get("text"), str) or not page["text"].strip()
                   for i, page in enumerate(pages, 1))):
        raise InvoiceDiagnosticError("invalid_page_coverage", "Recognition did not return every invoice page")
    if require_draft and not isinstance(result.get("draft"), dict):
        raise InvoiceDiagnosticError("invalid_draft", "Recognition did not return an invoice draft")
    text = "\n\n".join(f"Страница {i} / {count}\n{page['text'].strip()}" for i, page in enumerate(pages, 1))
    warnings, deficits = _incomplete_pages(result, pages, page_indices, page_metadata, prior_incomplete or {})
    if deficits and not warnings:
        warnings = ["Распознавание остаётся неполным: не удалось проверить товарные строки по страницам."]
    checked = _recognition_result({**result, "raw_reply": None, "text": text,
                                   "warnings": [*warnings, *result.get("warnings", [])]}, strict=True)
    if deficits:
        checked.update(ocr_error="extraction_incomplete", ocr_incomplete_pages=deficits,
                       ocr_diagnostic=invoice_diagnostics.diagnostic("incomplete_rows"))
    elif prior_incomplete:
        checked["ocr_incomplete_pages"] = {}
    return checked


def _schema(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_DOC = {"type": "string", "pattern": f"^{DOC_ID}$"}
TOOLS = [
    {"name": "catalog_lookup", "description": "Find up to four read-only catalog candidates; not an automatic match.",
     "inputSchema": _schema({"query": {"type": "string", "minLength": 1, "maxLength": 300}})},
    {"name": "draft_list", "description": "Find saved Supply invoice cards by ID, number and review status. Use next_after_document_id as after_document_id for another page. Upload, recognition, editing and approval require the Supply UI.",
     "inputSchema": {"type": "object", "properties": {"after_document_id": _DOC}, "required": [], "additionalProperties": False}},
    {"name": "draft_read", "description": "Read a saved invoice review card by document ID.",
     "inputSchema": _schema({"document_id": _DOC})},
    {"name": "draft_validate", "description": "Validate the current saved invoice without modifying or approving it.",
     "inputSchema": _schema({"document_id": _DOC})},
    {"name": "draft_export", "description": "Return an approved revision as generic JSON/CSV, or as a versioned JSON package for separately configured 1C external processing. The package requires a verified catalog selection for each line and is not a native import or .epf.",
     "inputSchema": _schema({"document_id": _DOC, "revision": {"type": "integer", "minimum": 1},
                             "format": {"enum": list(EXPORT_FORMATS)}})},
]


def create_app(*, storage_dir: str | Path, catalog_path: str | Path | None,
               token: str | None = None, local_dev: bool = False,
               ocr: Callable[[bytes, str, str], dict] | None = None,
               ocr_sends_external: bool = False,
               ocr_pages: Callable[[list[tuple[bytes, str]]], dict] | None = None,
               classify_batch: Callable[[list[tuple[bytes, str]]], dict] | None = None,
               recheck_pages: Callable[[list[tuple[bytes, str]], dict], dict] | None = None,
               one_c: one_c_connector.OneCSettings | Callable[[], one_c_connector.OneCSettings] | None = None) -> FastAPI:
    """Build the app with an explicit storage directory; OCR is off unless injected."""
    root = Path(storage_dir).resolve()
    repo = Path(__file__).resolve().parents[1]
    if root == repo or repo in root.parents or root in repo.parents:
        raise ValueError("Use a dedicated invoice storage directory outside the repository")
    return _create_workspace(storage_dir=root, catalog_path=catalog_path, token=token, local_dev=local_dev,
                             ocr=ocr, ocr_sends_external=ocr_sends_external, ocr_pages=ocr_pages,
                             classify_batch=classify_batch, recheck_pages=recheck_pages, one_c=one_c)


def _create_workspace(*, storage_dir, catalog_path, token=None, local_dev=False, ocr=None,
                      ocr_sends_external=False, hosted_guard=None, ocr_pages=None, ocr_unavailable_reason=None,
                      classify_batch=None, recheck_pages=None, storage=None, catalog_reader=None, one_c=None):
    if storage is None:
        root = Path(storage_dir).resolve()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.stat().st_mode & 0o077 or root.stat().st_uid != os.getuid():
            raise ValueError("Invoice storage must be owned by this process and private (mode 0700)")
        catalog = Path(catalog_path).resolve() if catalog_path is not None else None
    else:
        root, catalog = storage.root, storage.catalog
    reader = catalog_reader if catalog_reader is not None else _CatalogReader(catalog, storage)
    read_catalog_codes = reader.codes

    def exists(path):
        return storage.exists(path) if storage else path.is_file()

    def read_file(path):
        return storage.read(path) if storage else path.read_bytes()

    def write_file(path, data, *, claims=(), operation="write"):
        if storage:
            storage.write(path, data, claims=claims, operation=operation)
        else:
            _write(path, data)

    def encode(record):
        return json.dumps(record, ensure_ascii=False, allow_nan=False).encode("utf-8")
    app = FastAPI(title="Invoice Workspace", docs_url=None, redoc_url=None, openapi_url=None)
    page = (Path(__file__).parent / "templates" / "invoice_workspace.html").read_text(encoding="utf-8") if hosted_guard is None else None

    @app.middleware("http")
    async def protect(request, call_next):
        origin = request.headers.get("origin")
        expected = f"{request.url.scheme}://{request.url.netloc}"
        if (origin is not None and origin != expected) or request.headers.get("sec-fetch-site") == "cross-site":
            response = JSONResponse({"detail": "Cross-site invoice access denied"}, status_code=403)
        elif not (hosted_guard(request) if hosted_guard is not None else _authenticated(request, token, local_dev)):
            challenge = 'Basic realm="Invoice workspace"' if request.url.path == "/" else 'Bearer realm="Invoice workspace"'
            response = JSONResponse({"detail": "Invoice authentication required"}, status_code=401,
                                    headers={"WWW-Authenticate": challenge})
        else:
            response = await call_next(request)
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})
        return response

    def directory(doc_id):
        if not isinstance(doc_id, str) or not re.fullmatch(DOC_ID, doc_id):
            raise HTTPException(404, "Invoice not found")
        path = root / doc_id
        if not exists(path / "card.json"):
            raise HTTPException(404, "Invoice not found")
        return path

    def read(folder):
        return json.loads(read_file(folder / "card.json"))

    def write(folder, card, *claims, memory=()):
        if memory and storage:
            # A failed hosted save must not teach a selection.
            storage.write(folder / "card.json", encode(card), claims=claims, operation="write_card", memory=memory)
        else:
            write_file(folder / "card.json", encode(card), claims=claims, operation="write_card")
        if memory and not storage:
            # Filesystem card is authoritative; publish memory only after the
            # card was durable. Each memory entry is individually atomic.
            for path, data in memory:
                try:
                    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    _write(path, data)
                except OSError:
                    # An optional memory-write failure must not turn a saved
                    # human edit into a failed revision or suggest overwrites.
                    return False
        return True

    @contextmanager
    def locked(folder, *, nonblocking=False):
        if storage:
            with storage.locked(folder, nonblocking=nonblocking) as owner:
                yield owner
            return
        fd = os.open(folder / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            except BlockingIOError:
                raise HTTPException(409, "Invoice is busy. Try again after the current operation finishes.") from None
            yield

    def one_c_settings():
        if one_c is not None:
            value = one_c() if callable(one_c) else one_c
            if isinstance(value, one_c_connector.OneCSettings):
                return value
        try:
            url = one_c_connector.normalize_base_url(config.one_c_url())
        except ValueError:
            url = ""
        return one_c_connector.OneCSettings(url=url, token=(config.one_c_token() or "").strip())

    def one_c_http_error(error):
        if error.code == "not_configured":
            return HTTPException(503, error.message)
        if error.code == "unreachable":
            return HTTPException(504, error.message)
        return HTTPException(502, error.message)

    def record_one_c(doc_id, result):
        try:
            folder = directory(doc_id)
            with locked(folder, nonblocking=True) as owner:
                card = read(folder)
                card["exchange_1c"] = result
                write(folder, card, owner)
        except HTTPException:
            pass  # The send result still travels back in the HTTP response.

    def review_status(card, validation):
        approved = card["approved_revision"] == card["revision"]
        blocking = any(issue["severity"] == "error" for issue in validation["issues"])
        return "approved" if approved and not blocking else "needs_review"

    def readiness(card, validation):
        status = review_status(card, validation)
        return {"review_status": status,
                "exchange1c_ready": status == "approved" and has_exchange_matches(validation)}

    def current_validation(card):
        validation = validate_current(card["draft"])
        return {"revision": card["revision"], **validation, **readiness(card, validation)}

    def read_memory(paths):
        try:
            if storage:
                contents = storage.read_catalog_memory(paths)
            else:
                contents = {}
                for path in paths:
                    try:
                        contents[path] = read_file(path)
                    except FileNotFoundError:
                        pass
        except (HTTPException, OSError):
            return {}
        result = {}
        for path, payload in contents.items():
            try:
                result[path] = json.loads(payload)
            except (ValueError, UnicodeError):
                continue
        return result

    def catalog_matching(card):
        # A derived read-only view of the current saved rows, not draft input.
        # Recompute against the tenant's current catalog: a failed/cold load
        # can recover on card reload without repeating paid recognition, and
        # edited/reordered rows cannot inherit stale suggestions.
        from .invoice_catalog_memory import memory_path, recalled_match, source_key

        items = card["draft"]["items"]
        if not items or card.get("ocr_suggestion") is None:
            return {"status": "not_run", "rows": []}
        try:
            snapshot = reader.matching_catalog()
        except HTTPException:
            return {"status": "unavailable", "rows": []}
        keys = [source_key(card["draft"], item) if not item.get("material_id") else None for item in items]
        entries = read_memory({memory_path(root, key) for key in keys if key is not None})
        rows = []
        for line, (item, key) in enumerate(zip(items, keys), 1):
            value = item.get("name")
            query = "" if value is None else str(value)
            memory = entries.get(memory_path(root, key)) if key is not None else None
            match = recalled_match(snapshot, item, memory, card["id"]) if memory is not None else None
            if match is None:
                match = snapshot.invoice_row_match(query)
            row = {"line": line, "query": query, **match}
            selected = item.get("material_id")
            if selected:
                record = snapshot.code_records.get(str(selected).strip())
                if record is not None:
                    row["selected"] = {"code": record.code, "article": record.article, "name": record.name,
                                       "unit": record.unit, "gross_mass": record.gross_mass,
                                       "net_mass": record.net_mass}
            rows.append(row)
        return {"status": "ready", "rows": rows}

    def visible_ocr_status(card):
        status = card["ocr_status"]
        active_mode = "openrouter" if ocr_sends_external else "local"
        run_mode = card.get("ocr_run_mode", "local")
        if status in {"unavailable", "ready"} or (ocr and run_mode != active_mode):
            status = "ready" if ocr else "unavailable"
        return status

    def view(card):
        status = visible_ocr_status(card)
        validation = validate_current(card["draft"])
        settings_1c = one_c_settings()
        return {**card, "pages": _pages(card), "ocr_status": status, "ocr_enabled": ocr is not None,
                "ocr_mode": ("openrouter" if ocr_sends_external else "local") if ocr else None,
                "validation": validation, "catalog_matching": catalog_matching(card),
                **({"ocr_unavailable_reason": ocr_unavailable_reason} if ocr_unavailable_reason else {}),
                "catalog_configured": catalog is not None,
                "one_c": {"configured": settings_1c.configured, "url": settings_1c.url},
                **readiness(card, validation)}

    def require_revision(card, revision):
        if type(revision) is not int or revision != card["revision"]:
            raise HTTPException(409, "Draft revision changed. Reload the saved card before continuing.")

    def checked_query(query):
        query = query.strip() if isinstance(query, str) else ""
        if not query or len(query) > 300:
            raise HTTPException(422, "Enter a catalog query of 1–300 characters")
        try:
            query.encode("utf-8")
        except UnicodeError:
            raise HTTPException(422, "Invalid catalog query") from None
        return query

    def match_issues(draft):
        selected = []
        for index, item in enumerate(draft["items"]):
            if draftlib.material_selection_issue(item) is None and item.get("material_status") == "confirmed":
                selected.append((index, item["material_id"]))
        if not selected:
            return []
        try:
            usable = read_catalog_codes()
        except HTTPException:
            usable = None
        return [(index, "catalog_unavailable" if usable is None else "catalog_code_unknown_or_conflicting")
                for index, code in selected if usable is None or code not in usable]

    def validate_current(draft):
        result = draftlib.validate_draft(draft)
        for index, code in match_issues(draft):
            result["items"][index]["material_id"] = None
            result["issues"].append({"path": f"items[{index}].material_id", "severity": "error", "code": code})
        return result

    def check_matches_for_save(draft):
        for index, item in enumerate(draft["items"], 1):
            problem = draftlib.material_selection_issue(item)
            if problem:
                raise HTTPException(422, f"Line {index}: choose a catalog code explicitly or clear the selection ({problem[1]})")
        issues = match_issues(draft)
        if issues:
            index, code = issues[0]
            if code == "catalog_unavailable":
                raise HTTPException(503, "Catalog unavailable. Restore it or clear the catalog selection.")
            raise HTTPException(422, f"Line {index + 1}: catalog code is unknown or conflicting")

    def has_exchange_matches(validation):
        return bool(validation["items"]) and all(item["material_status"] == "confirmed" and item["material_id"]
                                                 for item in validation["items"])

    def export(card, revision, fmt):
        require_revision(card, revision)
        if fmt not in DOWNLOAD_FORMATS:
            raise HTTPException(422, "Export format must be json, csv, xlsx or exchange1c")
        if card["approved_revision"] != card["revision"]:
            raise HTTPException(409, "Approve this saved revision before exporting")
        validation = validate_current(card["draft"])
        if review_status(card, validation) != "approved":
            raise HTTPException(409, "Saved approval cannot be used. Check the draft and catalog selections before exporting.")
        if fmt == "exchange1c" and not has_exchange_matches(validation):
            raise HTTPException(422, "Select a valid catalog code for every line before downloading the 1C processing package.")
        draft = draftlib.confirm_draft(card["draft"], confirmed=True)
        if fmt == "exchange1c":
            doc_id = card["id"]
            try:
                content = export_exchange(draft, document_id=doc_id, revision=revision)
            except ValueError:
                raise HTTPException(422, "This invoice does not meet the 1C processing package requirements.") from None
            return {"filename": f"invoice-{doc_id}-r{revision}-exchange1c.json", "format": fmt,
                    "media_type": "application/json", "description": EXCHANGE_1C, "content": content}
        if fmt == "xlsx":
            try:
                content = draftlib.export_xlsx(draft)
            except (ValueError, UnicodeError):
                raise HTTPException(422, "A draft field cannot be represented in Excel. Try CSV instead.") from None
            return {"filename": f"invoice-{card['id']}-generic.xlsx", "format": fmt,
                    "media_type": XLSX_MEDIA_TYPE, "description": GENERIC, "content": content}
        mime = "application/json" if fmt == "json" else "text/csv"
        return {"filename": f"invoice-{card['id']}-generic.{fmt}", "format": fmt, "media_type": mime,
                "description": GENERIC, "content": (draftlib.export_json(draft) if fmt == "json"
                                                     else draftlib.export_csv(draft))}

    def workspace():
        nonce = secrets.token_urlsafe(24)
        return HTMLResponse(page.replace("__INVOICE_NONCE__", nonce), headers={"Content-Security-Policy":
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "img-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"})

    if page is not None:
        app.add_api_route("/", workspace, methods=["GET"])
    else:
        @app.get("/api/status")
        def hosted_status():
            state = reader.status()
            return {"available": True, "catalog_loaded": state == "ready", "ocr_enabled": ocr is not None,
                    **({"catalog_pending": True} if state == "checking" else {}),
                    "ocr_mode": "openrouter" if ocr else None,
                    **({"ocr_unavailable_reason": ocr_unavailable_reason} if ocr_unavailable_reason else {})}

    def invoice_folders(after="", limit=None):
        if storage:
            yield from storage.folders(after=after, limit=limit)
            return
        for folder in sorted(root.iterdir()):
            if re.fullmatch(DOC_ID, folder.name) and (folder / "card.json").is_file():
                yield folder

    def invoice_summary(folder, *, include_header=False):
        card = read(folder)
        draft = card["draft"]
        summary = {"id": card["id"], "review_status": review_status(card, validate_current(draft)),
                   "number": draft.get("number")}
        if include_header:
            summary.update({field: draft[field] for field in ("supplier", "total", "currency") if field in draft})
        return summary

    @app.get("/api/invoices")
    def list_invoices():
        return {"invoices": [invoice_summary(folder, include_header=True) for folder in invoice_folders()]}

    def list_mcp_drafts(after):
        result = []
        for folder in invoice_folders(after, MCP_DRAFT_PAGE + 1):
            if folder.name <= after:
                continue
            if len(result) == MCP_DRAFT_PAGE:
                return {"invoices": result, "next_after_document_id": result[-1]["id"]}
            result.append(invoice_summary(folder))
        return {"invoices": result, "next_after_document_id": None}

    def blank_card(doc_id, mimes):
        return {"id": doc_id, "mime": mimes[0], "revision": 1, "approved_revision": None,
                "pages": [{"page": i, "mime": mime} for i, mime in enumerate(mimes, 1)],
                "ocr_status": "ready" if ocr else "unavailable", "ocr_text": "", "ocr_engine": None, "ocr_warnings": [], "ocr_quality": {},
                "ocr_suggestion": None, "ocr_validation": None, "ocr_error": None,
                "draft": {"items": []}}

    def store_pages(pages):
        for data, mime in pages:
            _check_photo(data, mime)
        doc_id = secrets.token_hex(16)
        folder = root / doc_id
        card = blank_card(doc_id, [mime for _, mime in pages])
        if storage:
            originals = ((folder / _original_name(i), data) for i, (data, _) in enumerate(pages, 1))
            if not storage.publish(folder / "card.json", encode(card), originals, operation="publish_card"):
                raise HTTPException(503, "Invoice storage unavailable")
            return view(card)
        try:
            folder.mkdir(mode=0o700)
        except OSError:
            raise HTTPException(503, "Invoice storage unavailable") from None
        try:
            for i, (data, _) in enumerate(pages, 1):
                _write(folder / _original_name(i), data)
            # card.json is the visibility marker. Publish it only after every original is durable.
            write(folder, card)
        except OSError:
            shutil.rmtree(folder, ignore_errors=True)
            raise HTTPException(503, "Invoice storage unavailable") from None
        return view(card)

    @app.post("/api/invoices", status_code=201)
    async def upload(request: Request):
        mime = _media_type(request)
        if mime not in PHOTO_TYPES.values():
            raise HTTPException(415, "Upload a JPEG or PNG photo")
        return await run_in_threadpool(store_pages, [(await _body(request, MAX_PHOTO), mime)])

    def store_multipart(content_type, data):
        return store_pages(_multipart_pages(content_type, data))

    @app.post("/api/invoices/pages", status_code=201)
    async def upload_pages(request: Request):
        if _media_type(request) != "multipart/form-data":
            raise HTTPException(415, "Upload ordered pages as multipart/form-data")
        data = await _body(request, MAX_PAGE_BYTES + MAX_MULTIPART_OVERHEAD)
        return await run_in_threadpool(store_multipart, request.headers["content-type"], data)

    # Batch manifests are independent of invoice cards. The manifest lock is
    # held from admission until the background task finishes, including across
    # processes. A process exit releases the lock, but cannot grant new consent.
    batch_root = root / "batches"

    def batch_storage(*, create=False):
        if storage:
            return True
        try:
            if create:
                batch_root.mkdir(mode=0o700, exist_ok=True)
            if batch_root.is_symlink():
                raise HTTPException(503, "Batch storage must be private")
            info = batch_root.stat()
            if not batch_root.is_dir() or info.st_mode & 0o077 or info.st_uid != os.getuid():
                raise HTTPException(503, "Batch storage must be private")
            if create:
                _fsync_directory(root)
        except FileNotFoundError:
            if create:
                raise HTTPException(503, "Invoice batch storage unavailable") from None
            return False
        except OSError:
            raise HTTPException(503, "Invoice batch storage unavailable") from None
        return True

    def batch_directory(batch_id):
        if not re.fullmatch(DOC_ID, batch_id) or not batch_storage():
            raise HTTPException(404, "Invoice batch not found")
        folder = batch_root / batch_id
        if not exists(folder / "batch.json"):
            raise HTTPException(404, "Invoice batch not found")
        return folder

    class BatchManifestUnavailable(HTTPException):
        def __init__(self):
            super().__init__(503, "Invoice batch manifest unavailable")

    def batch_read(folder):
        try:
            batch = json.loads(read_file(folder / "batch.json"))
        except (ValueError, OSError, RecursionError):
            raise BatchManifestUnavailable() from None
        if (not isinstance(batch, dict) or batch.get("batch_id") != folder.name
                or batch.get("status") not in ("uploaded", "running", "needs_confirmation", "partial", "failed", "completed")
                or not isinstance(batch.get("upload_digest"), str)
                or any(not isinstance(batch.get(key), list) for key in ("pages", "groups", "duplicates", "uncertain"))
                or any(not isinstance(group, dict) or "status" not in group for group in batch["groups"])):
            raise BatchManifestUnavailable()
        return batch

    def batch_write(folder, batch, *claims):
        write_file(folder / "batch.json", encode(batch), claims=claims, operation="write_batch")

    def batch_view(batch):
        return {k: v for k, v in batch.items() if k != "upload_digest"}

    def read_batch_state(folder):
        batch = batch_read(folder)
        if batch["status"] != "running":
            return batch_view(batch)
        try:
            with locked(folder, nonblocking=True) as owner:
                batch = batch_read(folder)
                if batch["status"] == "running":
                    batch["status"] = "partial" if any(g["status"] == "completed" for g in batch["groups"]) else "failed"
                    batch["error"] = "interrupted"
                    for group in batch["groups"]:
                        if group["status"] == "running":
                            group.update(status="failed", error="interrupted")
                    batch_write(folder, batch, owner)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
        return batch_view(batch)

    def store_batch(content_type, data, key):
        originals = _multipart_pages(content_type, data, max_pages=MAX_BATCH_PAGES, max_bytes=MAX_BATCH_BYTES, minimum=1)
        hashes = [hashlib.sha256(photo).hexdigest() for photo, _ in originals]
        digest = hashlib.sha256(json.dumps(list(zip(hashes, [mime for _, mime in originals]))).encode()).hexdigest()
        batch_id = hashlib.sha256(("invoice-batch-upload:" + key).encode()).hexdigest()[:32] if key else secrets.token_hex(16)
        folder = batch_root / batch_id

        def existing():
            if batch_read(folder)["upload_digest"] != digest:
                raise HTTPException(409, "This upload key already belongs to another batch")
            return read_batch_state(folder)

        if batch_storage() and (exists(folder / "batch.json") if storage else folder.exists()):
            return existing()
        for photo, mime in originals:
            _check_photo(photo, mime)
        batch_storage(create=True)
        batch = {"batch_id": batch_id, "status": "uploaded", "error": None, "upload_digest": digest,
                 "pages": [{"page_index": i, "mime": mime, "size": len(photo)} for i, (photo, mime) in enumerate(originals)],
                 "groups": [], "duplicates": [], "uncertain": [], "requires_review": False}
        if storage:
            blob_files = ((folder / _original_name(i), photo) for i, (photo, _) in enumerate(originals, 1))
            if not storage.publish(folder / "batch.json", encode(batch), blob_files, operation="publish_batch"):
                return existing()
            return batch_view(batch)
        stage = None
        try:
            stage = Path(tempfile.mkdtemp(prefix=".upload-", dir=batch_root))
            for i, (photo, _) in enumerate(originals, 1):
                _write(stage / _original_name(i), photo)
            batch_write(stage, batch)
            try:
                # Published folders are nonempty: rename cannot overwrite an
                # already-published batch with the same idempotency key.
                stage.rename(folder)
            except OSError:
                if folder.exists():
                    return existing()
                raise
            _fsync_directory(batch_root)
        except OSError:
            raise HTTPException(503, "Invoice batch storage unavailable") from None
        finally:
            if stage is not None:
                shutil.rmtree(stage, ignore_errors=True)
        return batch_view(batch)

    @app.post("/api/invoices/batches", status_code=201)
    async def upload_batch(request: Request):
        if _media_type(request) != "multipart/form-data":
            raise HTTPException(415, "Upload batch photos as multipart/form-data")
        key = request.headers.get("idempotency-key")
        if key is not None and not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key):
            raise HTTPException(422, "Invalid batch idempotency key")
        data = await _body(request, MAX_BATCH_BYTES + MAX_MULTIPART_OVERHEAD)
        return await run_in_threadpool(store_batch, request.headers["content-type"], data, key)

    @app.get("/api/invoices/batches")
    def list_batches(after_batch_id: str = ""):
        if after_batch_id and not re.fullmatch(DOC_ID, after_batch_id):
            raise HTTPException(422, "Invalid batch cursor")
        if not batch_storage():
            return {"batches": [], "next_after_batch_id": None}
        dirs = (storage.folders(batches=True, after=after_batch_id) if storage else
                sorted(p for p in batch_root.iterdir() if re.fullmatch(DOC_ID, p.name)
                       and p.name > after_batch_id and (p / "batch.json").is_file()))
        batches = []
        for folder in dirs:
            try:
                batch = read_batch_state(folder)
            except BatchManifestUnavailable:
                # Leave the damaged record and its originals intact for recovery.
                continue
            if len(batches) == BATCH_LIST_LIMIT:
                return {"batches": batches, "next_after_batch_id": batches[-1]["batch_id"]}
            batches.append(batch)
        return {"batches": batches, "next_after_batch_id": None}

    @app.get("/api/invoices/batches/{batch_id}")
    def get_batch(batch_id: str):
        return read_batch_state(batch_directory(batch_id))

    @app.get("/api/invoices/batches/{batch_id}/original/{page_index}")
    def get_batch_original(batch_id: str, page_index: int):
        folder = batch_directory(batch_id)
        pages = batch_read(folder)["pages"]
        if not 0 <= page_index < len(pages):
            raise HTTPException(404, "Invoice batch page not found")
        return Response(read_file(folder / _original_name(page_index + 1)), media_type=pages[page_index]["mime"])

    def validate_batch_group(indices, pages):
        if (type(indices) is not list or not indices
                or any(type(i) is not int or not 0 <= i < len(pages) for i in indices)
                or len(set(indices)) != len(indices)):
            raise ValueError("Every group must contain distinct valid page indices")

    def supported_batch_group(indices, pages):
        return len(indices) <= MAX_PAGES and sum(pages[i]["size"] for i in indices) <= MAX_PAGE_BYTES

    def pending_group(indices, *, identity=None, needs_review=False, **metadata):
        return {"page_indices": indices, "identity": identity, "requires_review": needs_review,
                "status": "pending", "invoice_id": None, "error": None, **metadata}

    def checked_classification(result, pages):
        # The engine validates its full model schema; the storage boundary
        # independently verifies that no original is silently lost or reused.
        if (type(result) is not dict or type(result.get("requires_review")) is not bool
                or any(type(result.get(k)) is not list or len(result[k]) > len(pages)
                       for k in ("groups", "duplicates", "uncertain"))):
            raise ValueError("Invalid batch partition")
        seen, grouped, groups, duplicates, uncertain = set(), set(), [], [], []

        def add(indices):
            validate_batch_group(indices, pages)
            if seen.intersection(indices):
                raise ValueError("Overlapping batch partition")
            seen.update(indices)

        for entry in result["groups"]:
            indices = entry["page_indices"]
            add(indices)
            grouped.update(indices)
            if type(entry.get("requires_review")) is not bool:
                raise ValueError("Missing batch group review status")
            fits = supported_batch_group(indices, pages)
            group = pending_group(indices, identity=entry.get("identity"),
                                  needs_review=entry["requires_review"] or not fits,
                                  confidence=entry.get("confidence"), page_metadata=entry.get("page_metadata", []))
            if not fits:
                group["error"] = "group_exceeds_limits"
            groups.append(group)
        for entry in result["uncertain"]:
            index, reason = entry["page_index"], entry["reason"]
            add([index])
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("Missing uncertain page reason")
            uncertain.append({"page_index": index, "reason": reason[:500]})
        canonical_pages = grouped | {entry["page_index"] for entry in uncertain}
        for entry in result["duplicates"]:
            index, canonical = entry["page_index"], entry["duplicate_of"]
            add([index])
            if type(canonical) is not int or canonical == index or canonical not in canonical_pages:
                raise ValueError("Invalid duplicate source")
            duplicates.append({"page_index": index, "duplicate_of": canonical})
        if len(seen) != len(pages):
            raise ValueError("Incomplete batch partition")
        review = result["requires_review"] or bool(uncertain) or any(g["requires_review"] for g in groups)
        fields = {"groups": groups, "duplicates": duplicates, "uncertain": uncertain, "requires_review": review}
        if len(json.dumps(fields, ensure_ascii=False, allow_nan=False).encode("utf-8")) > MAX_JSON:
            raise ValueError("Batch partition exceeds the size limit")
        return fields

    def confirm_batch_groups(batch_id, body):
        if type(body) is not dict or set(body) != {"groups"} or type(body["groups"]) is not list or not body["groups"]:
            raise HTTPException(422, "Provide nonempty confirmed group page lists")
        folder = batch_directory(batch_id)
        with locked(folder, nonblocking=True) as owner:
            batch = batch_read(folder)
            if (batch["status"] == "uploaded" and batch["groups"]
                    and body["groups"] == [g["page_indices"] for g in batch["groups"]]
                    and all(type(i) is int for group in body["groups"] for i in group)):
                return batch_view(batch)
            if batch["status"] != "needs_confirmation":
                raise HTTPException(409, "This batch is not awaiting grouping confirmation")
            groups = body["groups"]
            pages = batch["pages"]
            assigned = set()
            try:
                for group in groups:
                    validate_batch_group(group, pages)
                    if not supported_batch_group(group, pages):
                        raise ValueError(f"An invoice can contain at most {MAX_PAGES} pages and {MAX_PAGE_BYTES // (1024 * 1024)} MiB")
                    if assigned.intersection(group):
                        raise ValueError("A page may belong to only one invoice")
                    assigned.update(group)
                omitted = set(range(len(pages))) - assigned
                duplicates = [pair for pair in batch["duplicates"] if pair["page_index"] in omitted]
                if ({pair["page_index"] for pair in duplicates} != omitted
                        or any(pair["duplicate_of"] not in assigned for pair in duplicates)):
                    raise ValueError("Assign every nonduplicate page to an invoice")
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            proposed = {tuple(g["page_indices"]): g.get("identity") for g in batch["groups"]}
            batch.update(status="uploaded", groups=[pending_group(g, identity=proposed.get(tuple(g))) for g in groups],
                         duplicates=duplicates, requires_review=False, uncertain=[], error=None)
            batch_write(folder, batch, owner)
            return batch_view(batch)

    @app.post("/api/invoices/batches/{batch_id}/confirm")
    async def confirm_batch(batch_id: str, request: Request):
        return await run_in_threadpool(confirm_batch_groups, batch_id, await _json(request))

    def materialize_batch_invoice(folder, batch, group, owner):
        doc_id = group["invoice_id"]
        invoice = root / doc_id
        indices = group["page_indices"]
        card = blank_card(doc_id, [batch["pages"][index]["mime"] for index in indices])
        if storage:
            links = ((invoice / _original_name(number), folder / _original_name(index + 1))
                     for number, index in enumerate(indices, 1))
            storage.publish(invoice / "card.json", encode(card), (), links=links, claims=(owner,),
                            operation="materialize_card")
            return
        if (invoice / "card.json").is_file():
            return
        invoice.mkdir(mode=0o700, exist_ok=True)
        for number, index in enumerate(indices, 1):
            source = folder / _original_name(index + 1)
            target = invoice / _original_name(number)
            try:
                # Both live in the same private workspace. Originals are
                # immutable, so no second upload or duplicate copy is needed.
                os.link(source, target)
            except FileExistsError:
                if not os.path.samefile(source, target):
                    raise
        write(invoice, card)
        _fsync_directory(root)

    def batch_failure(exc, fallback):
        if isinstance(exc, HTTPException):
            return {401: "authorization_changed", 403: "authorization_changed", 429: "budget_exceeded",
                    503: "recognition_unavailable"}.get(exc.status_code, fallback)
        return fallback

    def process_batch(folder, batch, claim, owner, classifier, runner, group_runner, rechecker):
        try:
            if not batch["groups"]:
                try:
                    originals = [(read_file(folder / _original_name(i + 1)), page["mime"])
                                 for i, page in enumerate(batch["pages"])]
                    if storage:
                        storage.ensure(owner)
                    result = classifier(originals)
                    batch.update(checked_classification(result, batch["pages"]))
                    del originals
                except Exception as exc:
                    batch.update(status="failed", error=batch_failure(exc, "classification_failed"))
                    batch_write(folder, batch, owner)
                    return
                if batch["requires_review"]:
                    batch.update(status="needs_confirmation")
                    batch_write(folder, batch, owner)
                    return
                batch_write(folder, batch, owner)
            for group in batch["groups"]:
                if group["status"] == "completed":
                    continue
                group.update(status="running", error=None, invoice_id=group["invoice_id"] or secrets.token_hex(16))
                group.pop("error_diagnostic", None)
                # Persist the identity before writing the card. A crash before
                # the result checkpoint retries the same card, not a new one.
                batch_write(folder, batch, owner)
                try:
                    materialize_batch_invoice(folder, batch, group, owner)
                    card = recognize_card(group["invoice_id"], False, runner, group_runner, require_draft=True,
                                          rechecker=rechecker, parent_claim=owner, page_indices=group["page_indices"],
                                          page_metadata=group.get("page_metadata") or ())
                    incomplete = card.get("ocr_error") == "extraction_incomplete"
                    success = card["ocr_status"] == "draft_ready" and not incomplete
                    group.update(status="completed" if success else "failed", error=(None if success else
                                 "extraction_incomplete" if incomplete else "extraction_failed"))
                    if not success and card.get("ocr_diagnostic"):
                        group["error_diagnostic"] = card["ocr_diagnostic"]
                except Exception as exc:
                    group.update(status="failed", error=batch_failure(exc, "extraction_failed"))
                    if group["error"] == "extraction_failed":
                        group["error_diagnostic"] = invoice_diagnostics.from_exception(exc)
                batch_write(folder, batch, owner)
                if group["error"] in {"authorization_changed", "budget_exceeded", "recognition_unavailable"}:
                    # Avoid spending further work when access, budget or the
                    # configured gateway must first be restored.
                    break
            completed = sum(g["status"] == "completed" for g in batch["groups"])
            batch.update(status=("completed" if completed == len(batch["groups"]) else "partial" if completed else "failed"),
                         error=next((g["error"] for g in batch["groups"] if g["error"]), None))
            batch_write(folder, batch, owner)
        except HTTPException:
            if not storage:
                raise
            # An expired or unavailable database claim must not checkpoint
            # stale results. A later reader/retry recovers persisted state.
        finally:
            claim.__exit__(None, None, None)
            _BATCH_WORKERS.release()

    @app.post("/api/invoices/batches/{batch_id}/recognize", status_code=202)
    async def recognize_batch(batch_id: str, request: Request):
        body = await _json(request)
        if (type(body) is not dict or set(body) - {"recognize", "allow_external"}
                or body.get("recognize") is not True):
            raise HTTPException(422, "Explicit recognition request required")
        if ocr_sends_external and body.get("allow_external") is not True:
            raise HTTPException(422, "Explicit permission to send batch photos to OpenRouter is required")
        if hosted_guard is None:
            classifier, runner, group_runner, rechecker = classify_batch, ocr, ocr_pages, recheck_pages
        else:
            classifier = request.scope.get("sysai.invoice_batch_classifier") if ocr else None
            runner = request.scope.get("sysai.invoice_recognizer") if ocr else None
            group_runner = request.scope.get("sysai.invoice_pages_recognizer") if ocr else None
            rechecker = request.scope.get("sysai.invoice_pages_rechecker") if ocr else None
        return await run_in_threadpool(admit_batch, batch_id, classifier, runner, group_runner, rechecker)

    def admit_batch(batch_id, classifier, runner, group_runner, rechecker):
        folder = batch_directory(batch_id)
        batch = batch_read(folder)
        terminal = {"completed", "needs_confirmation"}
        if batch["status"] in terminal:
            return JSONResponse(batch_view(batch))
        claim = locked(folder, nonblocking=True)
        handed_off = acquired_slot = entered = False
        try:
            try:
                owner = claim.__enter__()
                entered = True
            except HTTPException as exc:
                batch = batch_read(folder)
                if exc.status_code == 409:
                    if batch["status"] == "running":
                        return JSONResponse(batch_view(batch), status_code=202)
                    if batch["status"] in terminal:
                        return JSONResponse(batch_view(batch))
                raise
            batch = batch_read(folder)
            if batch["status"] in terminal:
                return JSONResponse(batch_view(batch))
            if runner is None or (classifier is None and not batch["groups"]):
                raise HTTPException(503, ocr_unavailable_reason or "Batch recognition unavailable")
            if not _BATCH_WORKERS.acquire(blocking=False):
                raise HTTPException(503, "Batch recognition is busy. Please try again later")
            acquired_slot = True
            batch.update(status="running", error=None)
            batch_write(folder, batch, owner)
            response = JSONResponse(batch_view(batch), status_code=202)
            # Admit work independently of response consumption. A disconnected
            # desktop cannot leave a claim stranded or a job unfired.
            _BATCH_EXECUTOR.submit(process_batch, folder, batch, claim, owner, classifier, runner, group_runner, rechecker)
            handed_off = True
            return response
        finally:
            if not handed_off:
                if entered:
                    claim.__exit__(None, None, None)
                if acquired_slot:
                    _BATCH_WORKERS.release()

    @app.get("/api/invoices/{doc_id}")
    def get_card(doc_id: str):
        return view(read(directory(doc_id)))

    @app.get("/api/invoices/{doc_id}/original")
    def get_original(doc_id: str):
        return get_original_page(doc_id, 1)

    @app.get("/api/invoices/{doc_id}/original/{page}")
    def get_original_page(doc_id: str, page: int):
        folder = directory(doc_id)
        pages = _pages(read(folder))
        if not 1 <= page <= len(pages):
            raise HTTPException(404, "Invoice page not found")
        return Response(read_file(folder / _original_name(page)), media_type=pages[page - 1]["mime"])

    @app.post("/api/invoices/{doc_id}/recognize")
    async def recognize(doc_id: str, request: Request):
        body = await _json(request)
        if (not isinstance(body, dict) or set(body) - {"recognize", "allow_external", "preserve_draft"}
                or body.get("recognize") is not True or type(body.get("preserve_draft", False)) is not bool):
            raise HTTPException(422, "Explicit recognition request required")
        if ocr_sends_external and body.get("allow_external") is not True:
            raise HTTPException(422, "Explicit permission to send this photo to OpenRouter is required")
        runner = ocr if hosted_guard is None else request.scope.get("sysai.invoice_recognizer") if ocr else None
        group_runner = ocr_pages if hosted_guard is None else request.scope.get("sysai.invoice_pages_recognizer") if ocr else None
        return await run_in_threadpool(recognize_card, doc_id, body.get("preserve_draft", False), runner, group_runner)

    def recognize_card(doc_id, preserve_draft, runner, group_runner, require_draft=False, rechecker=None,
                       parent_claim=None, page_indices=(), page_metadata=()):
        folder = directory(doc_id)
        with locked(folder, nonblocking=True) as owner:
            card = read(folder)
            pages = _pages(card)
            if runner is None or (len(pages) > 1 and ocr_sends_external and group_runner is None):
                raise HTTPException(503, ocr_unavailable_reason or "OCR unavailable. Enter fields manually.")
            was_incomplete = card.get("ocr_error") == "extraction_incomplete"
            if (not (require_draft and was_incomplete) and
                    visible_ocr_status(card) in (("draft_ready",) if require_draft else ("text_ready", "draft_ready", "empty"))):
                if require_draft and (card.get("ocr_recheck") or {}).get("status") == "attempting":
                    card["ocr_recheck"]["status"] = "interrupted"
                    write(folder, card, owner, parent_claim)
                return view(card)
            card["ocr_run_mode"] = "openrouter" if ocr_sends_external else "local"
            failure_reason = "original_unreadable"
            try:
                originals = [(read_file(folder / _original_name(page["page"])), page["mime"]) for page in pages]
                failure_reason = "recognition_failed"
                if storage:
                    storage.ensure(owner, parent_claim)
                if len(originals) == 1:
                    data, mime = originals[0]
                    recognized = runner(data, mime, _photo_filename(mime))
                    failure_reason = "invalid_draft"
                    result = _recognition_result(recognized, strict=require_draft)
                else:
                    recognized = group_runner(originals) if group_runner else _local_page_results(originals, runner)
                    failure_reason = "invalid_draft"
                    result = _group_recognition_result(recognized, len(pages), require_draft=ocr_sends_external,
                                                       page_indices=page_indices, page_metadata=page_metadata,
                                                       prior_incomplete=card.get("ocr_incomplete_pages"))
                incomplete = result["ocr_error"] == "extraction_incomplete"
                if require_draft and result["ocr_status"] != "draft_ready" and not incomplete:
                    raise ValueError("Recognition did not return an invoice draft")
                blank = card["revision"] == 1 and card["draft"] == {"items": []}
                replace_partial = (was_incomplete and not incomplete and card.get("approved_revision") is None
                                   and card.get("ocr_prefilled_revision") == card["revision"])
                card.pop("ocr_diagnostic", None)
                card.update(result)
                if ((ocr_sends_external or require_draft) and not preserve_draft and (blank or replace_partial)
                        and card["ocr_suggestion"] is not None):
                    revision = card["revision"] + 1
                    card.update(draft=card["ocr_suggestion"], revision=revision, approved_revision=None,
                                ocr_prefilled_revision=revision)
            except Exception as exc:
                if hosted_guard is not None and isinstance(exc, HTTPException):
                    raise
                # Keep an earlier useful partial result if its retry cannot be read.
                card["ocr_diagnostic"] = invoice_diagnostics.from_exception(exc, failure_reason)
                if was_incomplete:
                    write(folder, card, owner, parent_claim)
                    return view(card)
                # Do not expose provider error bodies, credentials, or input image/text.
                card.update(ocr_text="", ocr_engine=None, ocr_warnings=[], ocr_quality={}, ocr_suggestion=None,
                            ocr_validation=None, ocr_error="openrouter_failed" if ocr_sends_external else "local_failed",
                            ocr_status="failed")
            if (ocr_sends_external and require_draft and rechecker
                    and card.get("ocr_error") != "extraction_incomplete" and _blocking_issues(card.get("ocr_validation"))):
                card["ocr_original_suggestion"] = card["ocr_suggestion"]
                card["ocr_original_validation"] = card["ocr_validation"]
                card["ocr_recheck"] = {"status": "attempting"}
                write(folder, card, owner, parent_claim)  # Persist before any external call, including across worker restarts.
                try:
                    if storage:
                        storage.ensure(owner, parent_claim)
                    corrected = rechecker(originals, recognized)
                    changes = corrected.get("recheck", {}).get("changes")
                    if corrected is not recognized and changes and corrected.get("reviewed") is False:
                        candidate = (_recognition_result(corrected, strict=True) if len(pages) == 1 else
                                     _group_recognition_result(corrected, len(pages), require_draft=True))
                        if (candidate["ocr_status"] == "draft_ready"
                                and _blocking_issues(candidate["ocr_validation"]) < _blocking_issues(card["ocr_validation"])):
                            card.update(candidate)
                            if card.get("ocr_prefilled_revision") == card["revision"] and card["approved_revision"] is None:
                                revision = card["revision"] + 1
                                card.update(draft=card["ocr_suggestion"], revision=revision, approved_revision=None,
                                            ocr_prefilled_revision=revision)
                            card["ocr_recheck"] = {"status": "applied", "changes": changes}
                    if card["ocr_recheck"]["status"] == "attempting":
                        card["ocr_recheck"]["status"] = "no_improvement"
                except Exception:
                    card["ocr_recheck"]["status"] = "failed"
            write(folder, card, owner, parent_claim)
            return view(card)

    def update(doc_id, body, approving, *, require_unapproved=False):
        expected = {"revision", "confirmed" if approving else "draft"}
        if not isinstance(body, dict) or set(body) != expected:
            raise HTTPException(422, f"Expected fields: {', '.join(sorted(expected))}")
        folder = directory(doc_id)
        with locked(folder) as owner:
            card = read(folder)
            require_revision(card, body["revision"])
            memory = ()
            if approving:
                if body["confirmed"] is not True:
                    raise HTTPException(422, "Explicit human confirmation required")
                if any(issue["severity"] == "error" for issue in validate_current(card["draft"])["issues"]):
                    raise HTTPException(422, "Fix blocking validation issues before approving")
                card["approved_revision"] = card["revision"]
            else:
                # Approval does not bump the revision. Recheck while holding
                # the same document lock as the human approval endpoint.
                if require_unapproved and card["approved_revision"] is not None:
                    raise HTTPException(409, "An approved invoice cannot be changed by this chat tool")
                next_draft = _draft_fields(body["draft"])
                check_matches_for_save(next_draft)
                if not require_unapproved and any(row.get("material_status") == "confirmed" for row in next_draft["items"]):
                    from .invoice_catalog_memory import confirmed_choices, memory_path

                    try:
                        snapshot = reader.matching_catalog()
                    except HTTPException:
                        pass  # Existing draft validation remains authoritative.
                    else:
                        choices = confirmed_choices(snapshot, card["draft"], next_draft, doc_id, card["revision"] + 1)
                        memory = tuple((memory_path(root, key), encode(value)) for key, value in choices.items())
                card.update(draft=next_draft, revision=card["revision"] + 1, approved_revision=None)
            stored = write(folder, card, owner, memory=memory)
            result = view(card)
            if not stored:
                result["catalog_memory_warning"] = "selection_not_remembered"
            return result

    @app.put("/api/invoices/{doc_id}")
    async def save(doc_id: str, request: Request):
        guarded = hosted_guard is not None and request.scope.get("sysai.invoice_chat_edit") is CHAT_EDIT_GUARD
        return await run_in_threadpool(update, doc_id, await _json(request), False, require_unapproved=guarded)

    @app.post("/api/invoices/{doc_id}/approve")
    async def approve(doc_id: str, request: Request):
        return await run_in_threadpool(update, doc_id, await _json(request), True)

    @app.get("/api/invoices/{doc_id}/validate")
    def validate(doc_id: str):
        card = read(directory(doc_id))
        return current_validation(card)

    @app.get("/api/invoices/{doc_id}/export")
    def download(doc_id: str, revision: int, format: str):
        file = export(read(directory(doc_id)), revision, format)
        return Response(file["content"], media_type=file["media_type"],
                        headers={"Content-Disposition": f'attachment; filename="{file["filename"]}"',
                                 "X-Invoice-Export-Type": ("exchange1c-requires-setup" if format == "exchange1c"
                                                           else "generic-not-1c")})

    def send_to_one_c(doc_id, payload):
        if type(payload) is not dict or set(payload) != {"revision"} or type(payload["revision"]) is not int:
            raise HTTPException(422, "Expected revision")
        folder = directory(doc_id)
        card = read(folder)
        # Same gate as the exchange1c download: only an approved saved revision with confirmed codes.
        file = export(card, payload["revision"], "exchange1c")
        try:
            envelope = json.loads(file["content"])
        except (TypeError, ValueError):
            raise HTTPException(503, "Не удалось собрать пакет для 1С") from None
        exchange_id = envelope.get("exchange_id") if isinstance(envelope, dict) else None
        try:
            sent = one_c_connector.send_invoice(envelope, settings=one_c_settings())
        except one_c_connector.OneCError as exc:
            record_one_c(doc_id, {"status": "failed", "exchange_id": exchange_id, "revision": payload["revision"],
                                  "code": exc.code, "message": exc.message, "at": int(time.time())})
            raise one_c_http_error(exc) from None
        result = {"status": sent["status"], "exchange_id": exchange_id, "revision": payload["revision"],
                  "document": sent["document"], "message": sent.get("message", ""), "at": int(time.time())}
        record_one_c(doc_id, result)
        viewed = view(read(folder))
        viewed["exchange_1c"] = result
        return viewed

    @app.post("/api/invoices/{doc_id}/send-1c")
    async def send_one_c(doc_id: str, request: Request):
        return await run_in_threadpool(send_to_one_c, doc_id, await _json(request))

    def sync_catalog_from_one_c():
        if catalog is None:
            raise HTTPException(503, "Каталог не настроен")
        settings = one_c_settings()
        try:
            items = one_c_connector.fetch_catalog(settings=settings)
        except one_c_connector.OneCError as exc:
            raise one_c_http_error(exc) from None
        try:
            data = one_c_connector.catalog_to_xlsx(items)
        except Exception:
            raise HTTPException(503, "Не удалось собрать XLSX каталога из ответа 1С") from None
        if len(data) > one_c_connector.MAX_CATALOG_XLSX_BYTES:
            raise HTTPException(413, "Каталог 1С слишком большой")
        from .invoice_catalog import catalog_import_summary
        from .net.invoices import _bounded_xlsx

        try:
            _bounded_xlsx(data)
            summary = catalog_import_summary(BytesIO(data))
        except Exception:
            raise HTTPException(422, "Каталог из 1С не читается как XLSX") from None
        try:
            if storage:
                key = storage.write(storage.catalog, data, operation="write_catalog", validated_catalog=True)
            else:
                key = _write(catalog, data, identity=reader is not None)
        except OSError:
            raise HTTPException(503, "Catalog storage unavailable") from None
        reader.published(key)
        return {"status": "ok", "items": len(items), "summary": summary,
                "one_c": {"configured": settings.configured, "url": settings.url}}

    @app.post("/api/catalog/1c")
    async def sync_catalog_one_c():
        return await run_in_threadpool(sync_catalog_from_one_c)

    def export_documents(payload):
        if type(payload) is not dict or set(payload) != {"document_ids", "format"}:
            raise HTTPException(422, "Expected document_ids and format")
        ids, fmt = payload["document_ids"], payload["format"]
        if (fmt not in BATCH_EXPORT_FORMATS or type(ids) is not list or not 1 <= len(ids) <= MAX_EXPORT_DOCUMENTS
                or any(type(doc_id) is not str or not re.fullmatch(DOC_ID, doc_id) for doc_id in ids)
                or len(set(ids)) != len(ids)):
            raise HTTPException(422, "Select unique invoice IDs and a supported ZIP export format")
        written, skipped, total = [], [], 0
        stream = BytesIO()
        with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
            for doc_id in ids:
                try:
                    card = read(directory(doc_id))
                    # Export only an approved saved snapshot, using the same gate as individual downloads.
                    file = export(card, card["revision"], fmt)
                except HTTPException as exc:
                    if exc.status_code == 404:
                        reason = "not_available"
                    elif exc.status_code == 409:
                        reason = "needs_review"
                    elif exc.status_code == 422:
                        reason = "exchange_requirements" if fmt == "exchange1c" else "excel_unsupported"
                    else:
                        raise
                    skipped.append({"id": doc_id, "reason": reason})
                    continue
                data = file["content"]
                if isinstance(data, str):
                    data = data.encode("utf-8")
                total += len(data)
                if total > MAX_EXPORT_INPUT_BYTES:
                    raise HTTPException(413, "ZIP export is too large. Export fewer invoices.")
                archive.writestr(file["filename"], data)
                if stream.tell() > MAX_EXPORT_ARCHIVE_BYTES:
                    raise HTTPException(413, "ZIP export is too large. Export fewer invoices.")
                written.append({"id": doc_id, "revision": card["revision"]})
        if stream.tell() > MAX_EXPORT_ARCHIVE_BYTES:
            raise HTTPException(413, "ZIP export is too large. Export fewer invoices.")
        return {"exported": written, "skipped": skipped,
                "archive_base64": base64.b64encode(stream.getvalue()).decode("ascii") if written else None}

    @app.post("/api/invoices/exports")
    async def download_documents(request: Request):
        payload = await _json(request)
        return await run_in_threadpool(export_documents, payload)

    async def lookup(query):
        from .invoice_catalog import search_candidates

        query = checked_query(query)
        snapshot = await reader.snapshot()
        return await run_in_threadpool(search_candidates, snapshot[0], query, limit=4)

    @app.get("/api/catalog")
    async def search_catalog(query: str):
        return {"candidates": await lookup(query)}

    async def rpc(message):
        ident = message.get("id") if isinstance(message, dict) else None

        def reply(key, payload):
            return {"jsonrpc": "2.0", "id": ident, key: payload}

        def error(code, text):
            return reply("error", {"code": code, "message": text})

        if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                or not isinstance(method := message.get("method"), str)
                or type(ident) not in (str, int, type(None))):
            ident = None
            return error(-32600, "Invalid Request")
        if isinstance(ident, str):
            try:
                if len(ident.encode("utf-8")) > 512:
                    raise ValueError
            except ValueError:
                ident = None
                return error(-32600, "Invalid Request ID")
        if "id" not in message:
            return None
        params = message.get("params", {})
        if not isinstance(params, dict):
            return error(-32602, "Invalid params")
        if method == "initialize":
            return reply("result", {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                                    "serverInfo": {"name": "invoice-workspace", "version": "0.1.0"}})
        if method == "ping":
            return reply("result", {})
        if method == "tools/list":
            return reply("result", {"tools": TOOLS})
        if method != "tools/call":
            return error(-32601, "Method not found")
        name, args = params.get("name"), params.get("arguments", {})
        tool = next((t for t in TOOLS if t["name"] == name), None)
        if tool is None or not isinstance(args, dict):
            return error(-32602, "Unknown tool or invalid arguments")
        schema = tool["inputSchema"]
        if set(args) - set(schema["properties"]) or set(schema["required"]) - set(args):
            return error(-32602, "Missing or extra arguments")
        for key in ("document_id", "after_document_id"):
            if key in args and (not isinstance(args[key], str) or not re.fullmatch(DOC_ID, args[key])):
                return error(-32602, f"Invalid {key}")
        if name == "draft_export" and (type(args["revision"]) is not int or args["revision"] < 1
                                        or args["format"] not in EXPORT_FORMATS):
            return error(-32602, "Invalid revision or export format")
        try:
            if name == "catalog_lookup":
                result = {"candidates": await lookup(args["query"])}
            elif name == "draft_list":
                result = await run_in_threadpool(list_mcp_drafts, args.get("after_document_id", ""))
            else:
                def draft_result():
                    card = read(directory(args["document_id"]))
                    if name == "draft_read":
                        return view(card)
                    if name == "draft_validate":
                        return current_validation(card)
                    return export(card, args["revision"], args["format"])

                result = await run_in_threadpool(draft_result)
            return reply("result", {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]})
        except HTTPException as exc:
            return reply("result", {"isError": True, "content": [{"type": "text", "text": exc.detail}]})

    @app.post("/mcp")
    async def mcp(request: Request):
        try:
            message = await _json(request)
        except HTTPException as exc:
            if exc.status_code != 400 or exc.detail != "Invalid JSON":
                raise
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        result = await rpc(message)
        return Response(status_code=202) if result is None else result

    app.state.catalog_reader = reader
    return app


# Parsing large workbooks is CPU- and memory-heavy. Keep it outside both the
# event loop and the request worker pool, with at most one parse running and a
# bounded queue. No DB connection is held while parsing.
_CATALOG_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="invoice-catalog")
_CATALOG_SLOTS = BoundedSemaphore(8)


def _catalog_file_key(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class _CatalogChanged(Exception):
    pass


class _CatalogReader:
    def __init__(self, path, storage):
        self.path = path
        self.storage = storage
        self.lock = Lock()
        self.key = self.future = self.validated_file = None

    def _version(self):
        if self.storage:
            return self.storage.catalog_version()
        try:
            return _catalog_file_key(self.path.stat()) if self.path is not None else None
        except FileNotFoundError:
            return None
        except OSError:
            raise HTTPException(503, "Catalog storage unavailable") from None

    def published(self, key):
        # Filesystem uploads carry the identity of the very inode published by
        # that upload, not a stat of a path another upload may have replaced.
        if key is None:
            return
        if not self.storage:
            with self.lock:
                self.validated_file = key
        self._warm(key)

    def _load(self, expected):
        from .invoice_catalog import load_catalog

        def parse(workbook):
            try:
                catalog = load_catalog(workbook)
            except Exception:
                return None
            codes = frozenset(record.code for record in catalog.records
                              if catalog.code_status.get(record.code) != "conflicting_code")
            return catalog, codes

        try:
            if self.storage:
                return parse(BytesIO(self.storage.catalog_source(expected)))
            with self.path.open("rb") as file:
                if _catalog_file_key(os.fstat(file.fileno())) != expected:
                    raise _CatalogChanged
                result = parse(file)
                if _catalog_file_key(os.fstat(file.fileno())) != expected:
                    raise _CatalogChanged
                return result
        except FileNotFoundError:
            raise _CatalogChanged from None
        except OSError:
            raise HTTPException(503, "Catalog storage unavailable") from None

    def _warm(self, key):
        # Read the version before entering this short bookkeeping lock. No
        # file, I/O, parsing or waiting is performed while holding it.
        with self.lock:
            if self.key == key and self.future is not None:
                if not self.future.done() or self.future.exception() is None:
                    return self.future
            if not _CATALOG_SLOTS.acquire(blocking=False):
                return None
            try:
                future = _CATALOG_POOL.submit(self._load, key)
            except BaseException:
                _CATALOG_SLOTS.release()
                raise
            future.add_done_callback(lambda _: _CATALOG_SLOTS.release())
            self.key, self.future = key, future
            return future

    def status(self):
        key = self._version()
        if key is None:
            return "missing"
        known = key == self.validated_file or (self.storage and self.storage.catalog_version_validated(key))
        future = self._warm(key)
        # A validated version is ready without waiting for its optional warmup.
        if future is not None and future.done():
            try:
                snapshot = future.result()
                return "ready" if snapshot is not None and snapshot[1] else "unusable"
            except _CatalogChanged:
                return "checking"
            except (HTTPException, OSError):
                if not known:
                    return "checking"
        return "ready" if known else "checking"

    def _pending(self):
        return self._pending_version(self._version())

    def _pending_version(self, key):
        if key is None:
            raise HTTPException(503, "Catalog unavailable. Configure the local catalog file.")
        future = self._warm(key)
        if future is None:
            raise HTTPException(503, "Catalog is being prepared. Retry shortly.")
        return future

    @staticmethod
    def _require(snapshot):
        if snapshot is None:
            raise HTTPException(503, "Catalog could not be loaded. Check the local .xlsx configuration.")
        return snapshot

    def codes(self):
        for _ in range(2):
            try:
                return self._require(self._pending().result())[1]
            except _CatalogChanged:
                pass
        raise HTTPException(503, "Catalog changed. Retry shortly.")

    def matching_catalog(self):
        for _ in range(2):
            try:
                version = self._version()
                snapshot = self._require(self._pending_version(version).result())
                if version == self._version():
                    return snapshot[0]
            except _CatalogChanged:
                pass
        raise HTTPException(503, "Catalog changed. Retry shortly.")

    async def snapshot(self):
        for _ in range(2):
            try:
                future = await run_in_threadpool(self._pending)
                # One disconnected client must not cancel another client's
                # shared queued load.
                return self._require(await asyncio.shield(asyncio.wrap_future(future)))
            except _CatalogChanged:
                pass
        raise HTTPException(503, "Catalog changed. Retry shortly.")


# Existing llm.chat logs paid usage to the main database by default. Isolate
# cabinet reads in a subprocess, force a read-only DB connection, and disable
# spend writes there (not in the main app or this service process).
_VISION_CHILD = """
import json, sys
from app import invoice_vision, llm
llm.record_cost = lambda model, usage: None
if sys.argv[1] in ("pages", "classify"):
    stream = sys.stdin.buffer
    pages = [(stream.read(size), mime) for size, mime in json.loads(sys.argv[2])]
    if sys.argv[1] == "classify":
        from app.invoice_batch import classify_invoice_batch
        result = classify_invoice_batch(pages)
    else:
        result = invoice_vision.recognize_pages(pages)
else:
    result = invoice_vision.recognize(sys.stdin.buffer.read(), sys.argv[1], sys.argv[2])
sys.stdout.write(json.dumps(result, ensure_ascii=False, allow_nan=False))
"""


def _readonly_settings_url(url):
    parts = urlsplit(url)
    query = parse_qs(parts.query, keep_blank_values=True)
    if parts.scheme == "sqlite":
        # SQLite's file: URI setting rejects writes at the engine level.
        if (not url.startswith("sqlite:///file:/") or parts.netloc or parts.fragment
                or query != {"mode": ["ro"], "uri": ["true"]}):
            raise ValueError("SQLite invoice settings require sqlite:///file:/absolute/path?mode=ro&uri=true")
        return url
    if parts.scheme in {"postgres", "postgresql", "postgresql+psycopg"} and parts.netloc and not parts.fragment:
        query["options"] = ["-c default_transaction_read_only=on"]
        return urlunsplit(parts._replace(query=urlencode(query, doseq=True)))
    raise ValueError("Set INVOICE_SETTINGS_DATABASE_URL to a read-only cabinet settings database URL")


def _configured_vision(url, api_key, *, grouped=False, classify=False):
    database = _readonly_settings_url(url)

    def run(data, *args):
        with tempfile.TemporaryDirectory(prefix="invoice-vision-") as scratch:
            env = {"PATH": os.defpath, "DATA_DIR": scratch, "DATABASE_URL": database,
                   "OPENROUTER_API_KEY": api_key, "OPENROUTER_BASE_URL": "https://openrouter.ai/api/v1",
                   "PYTHONIOENCODING": "utf-8"}
            completed = subprocess.run([sys.executable, "-c", _VISION_CHILD, *args],
                                       input=data, env=env, cwd=Path(__file__).resolve().parents[1],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=200, check=True)
            return json.loads(completed.stdout)

    def recognize_pages(pages):
        layout = json.dumps([(len(data), mime) for data, mime in pages])
        return run(b"".join(data for data, _ in pages), "classify" if classify else "pages", layout)

    return recognize_pages if grouped or classify else run


def create_from_env():
    mode = os.getenv("INVOICE_OCR_MODE", "").strip().lower()
    settings_url = os.getenv("INVOICE_SETTINGS_DATABASE_URL", "").strip()
    if not mode:
        mode = ("openrouter" if settings_url
                else "local" if os.getenv("INVOICE_LOCAL_OCR") == "1" else "off")
    if mode not in {"off", "openrouter", "local"}:
        raise ValueError("INVOICE_OCR_MODE must be off, openrouter, or local")
    ocr = ocr_pages = classify_batch = None
    if mode == "openrouter":
        key = os.getenv("OPENROUTER_API_KEY", "").strip()
        ocr = _configured_vision(settings_url, key)
        ocr_pages = _configured_vision(settings_url, key, grouped=True)
        classify_batch = _configured_vision(settings_url, key, classify=True)
    elif mode == "local":
        from .invoice_ocr import recognize
        ocr = recognize
    return create_app(storage_dir=os.environ["INVOICE_STORAGE"], catalog_path=os.getenv("INVOICE_CATALOG") or None,
                      token=os.getenv("INVOICE_TOKEN") or None, local_dev=os.getenv("INVOICE_LOCAL_DEV") == "1",
                      ocr=ocr, ocr_sends_external=mode == "openrouter", ocr_pages=ocr_pages, classify_batch=classify_batch)
