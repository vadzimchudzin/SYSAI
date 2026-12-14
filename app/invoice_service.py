"""Supplier-invoice workspace. The standalone browser app is not mounted in the cabinet.

Run locally with an absolute, dedicated storage directory outside the checkout:
    INVOICE_STORAGE=/tmp/sysai-invoices INVOICE_LOCAL_DEV=1 \
      python -m uvicorn app.invoice_service:create_from_env --factory \
      --host 127.0.0.1 --port 8085 --no-proxy-headers

Set INVOICE_CATALOG to a local .xlsx catalog file (requires openpyxl). Instead of INVOICE_LOCAL_DEV, set
INVOICE_TOKEN to a strong random secret (browser Basic user: invoice; MCP:
Bearer token). Use HTTPS outside loopback. One token is one private workspace,
not a multi-tenant login system. Install Pillow for validated photo uploads.
Set INVOICE_OCR_ENABLED=1 to enable the configured OpenRouter vision adapter.
Uploading never calls a model. OpenRouter recognition requires separate consent
for that photo and INVOICE_SETTINGS_DATABASE_URL (read-only). Set
INVOICE_OCR_MODE=local instead to use Tesseract (text only, no network).
An initial model proposal can become a saved, unconfirmed draft. Human review
and confirmation are required before download. PDFs and HEIC are unsupported.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
import fcntl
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
from threading import Lock
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from PIL import Image
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header

from . import invoice_draft as draftlib
from .invoice_exchange import export_exchange

MAX_PHOTO = 8 * 1024 * 1024
MAX_PAGES = 5
MAX_PAGE_BYTES = 24 * 1024 * 1024
MAX_MULTIPART_OVERHEAD = 64 * 1024
MAX_OCR_TEXT = 200_000
MAX_JSON = 512 * 1024
MAX_PIXELS = 20_000_000
MAX_ITEMS = 100
MCP_DRAFT_PAGE = 25
DOC_ID = r"[0-9a-f]{32}"
PHOTO_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png"}
GENERIC = "Generic invoice draft export — not a 1C import file"
EXCHANGE_1C = "For 1C external processing — requires configuration; not a native import or .epf"
EXPORT_FORMATS = ("json", "csv", "exchange1c")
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


def _multipart_pages(content_type, data):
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
        if len(pages) >= MAX_PAGES:
            raise HTTPException(413, f"Upload at most {MAX_PAGES} pages")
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
        if total > MAX_PAGE_BYTES or len(photo) + end - start > MAX_PHOTO:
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
    if len(pages) < 2:
        raise HTTPException(422, "Upload at least two pages")
    return pages


def _pages(card):
    return card.get("pages") or [{"page": 1, "mime": card["mime"]}]


def _original_name(page):
    return "original" if page == 1 else f"original-{page}"


def _write(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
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
        raise ValueError("Combined OCR text exceeds the size limit")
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
        except (AttributeError, ValueError, KeyError, TypeError, HTTPException) as exc:
            if strict:
                raise ValueError("Invalid combined draft") from exc
            warnings.append("Не удалось разобрать предложенные поля. Сверьтесь с оригиналом и заполните вручную.")
    validation = draftlib.validate_draft(suggestion) if suggestion is not None else None
    return {"ocr_text": text, "ocr_engine": engine, "ocr_warnings": warnings, "ocr_quality": quality,
            "ocr_suggestion": suggestion, "ocr_validation": validation, "ocr_error": None,
            "ocr_status": "draft_ready" if suggestion is not None else "text_ready" if text else "empty"}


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


def _group_recognition_result(result, count, *, require_draft):
    pages = result.get("pages")
    if (not isinstance(pages, list) or len(pages) != count
            or any(not isinstance(page, dict) or type(page.get("page")) is not int or page["page"] != i
                   or not isinstance(page.get("text"), str) or not page["text"].strip()
                   for i, page in enumerate(pages, 1))
            or require_draft and not isinstance(result.get("draft"), dict)):
        raise ValueError("Recognition did not return every invoice page")
    text = "\n\n".join(f"Страница {i} / {count}\n{page['text'].strip()}" for i, page in enumerate(pages, 1))
    return _recognition_result({**result, "raw_reply": None, "text": text}, strict=True)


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
               ocr_pages: Callable[[list[tuple[bytes, str]]], dict] | None = None) -> FastAPI:
    """Build the app with an explicit storage directory; OCR is off unless injected."""
    root = Path(storage_dir).resolve()
    repo = Path(__file__).resolve().parents[1]
    if root == repo or repo in root.parents or root in repo.parents:
        raise ValueError("Use a dedicated invoice storage directory outside the repository")
    return _create_workspace(storage_dir=root, catalog_path=catalog_path, token=token, local_dev=local_dev,
                             ocr=ocr, ocr_sends_external=ocr_sends_external, ocr_pages=ocr_pages)


def _create_workspace(*, storage_dir, catalog_path, token=None, local_dev=False, ocr=None,
                      ocr_sends_external=False, hosted_guard=None, ocr_pages=None, ocr_unavailable_reason=None):
    root = Path(storage_dir).resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077 or root.stat().st_uid != os.getuid():
        raise ValueError("Invoice storage must be owned by this process and private (mode 0700)")
    catalog = Path(catalog_path).resolve() if catalog_path is not None else None
    read_catalog, read_catalog_codes = _catalog_reader(catalog)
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
        if not (path / "card.json").is_file():
            raise HTTPException(404, "Invoice not found")
        return path

    def read(folder):
        return json.loads((folder / "card.json").read_bytes())

    def write(folder, card):
        _write(folder / "card.json", json.dumps(card, ensure_ascii=False, allow_nan=False).encode("utf-8"))

    @contextmanager
    def locked(folder, *, nonblocking=False):
        fd = os.open(folder / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            except BlockingIOError:
                raise HTTPException(409, "Invoice is busy. Try again after the current operation finishes.") from None
            yield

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

    def view(card):
        status = card["ocr_status"]
        active_mode = "openrouter" if ocr_sends_external else "local"
        run_mode = card.get("ocr_run_mode", "local")
        if status in {"unavailable", "ready"} or (ocr and run_mode != active_mode):
            status = "ready" if ocr else "unavailable"
        validation = validate_current(card["draft"])
        return {**card, "pages": _pages(card), "ocr_status": status, "ocr_enabled": ocr is not None,
                "ocr_mode": active_mode if ocr else None, "validation": validation,
                **({"ocr_unavailable_reason": ocr_unavailable_reason} if ocr_unavailable_reason else {}),
                "catalog_configured": catalog is not None, **readiness(card, validation)}

    def require_revision(card, revision):
        if type(revision) is not int or revision != card["revision"]:
            raise HTTPException(409, "Draft revision changed. Reload the saved card before continuing.")

    def lookup(query):
        query = query.strip() if isinstance(query, str) else ""
        if not query or len(query) > 300:
            raise HTTPException(422, "Enter a catalog query of 1–300 characters")
        try:
            query.encode("utf-8")
        except UnicodeError:
            raise HTTPException(422, "Invalid catalog query") from None
        if catalog is None or not catalog.is_file():
            raise HTTPException(503, "Catalog unavailable. Configure the local catalog file.")
        return read_catalog(query)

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
        if fmt not in EXPORT_FORMATS:
            raise HTTPException(422, "Export format must be json, csv or exchange1c")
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
            try:
                catalog_loaded = bool(read_catalog_codes())
            except HTTPException:
                catalog_loaded = False
            return {"available": True, "catalog_loaded": catalog_loaded, "ocr_enabled": ocr is not None,
                    "ocr_mode": "openrouter" if ocr else None,
                    **({"ocr_unavailable_reason": ocr_unavailable_reason} if ocr_unavailable_reason else {})}

    def invoice_folders():
        for folder in sorted(root.iterdir()):
            if re.fullmatch(DOC_ID, folder.name) and (folder / "card.json").is_file():
                yield folder

    def invoice_summary(folder):
        card = read(folder)
        return {"id": card["id"], "review_status": review_status(card, validate_current(card["draft"])),
                "number": card["draft"].get("number")}

    @app.get("/api/invoices")
    def list_invoices():
        return {"invoices": [invoice_summary(folder) for folder in invoice_folders()]}

    def list_mcp_drafts(after):
        result = []
        for folder in invoice_folders():
            if folder.name <= after:
                continue
            if len(result) == MCP_DRAFT_PAGE:
                return {"invoices": result, "next_after_document_id": result[-1]["id"]}
            result.append(invoice_summary(folder))
        return {"invoices": result, "next_after_document_id": None}

    def store_pages(pages):
        for data, mime in pages:
            _check_photo(data, mime)
        doc_id = secrets.token_hex(16)
        folder = root / doc_id
        card = {"id": doc_id, "mime": pages[0][1], "revision": 1, "approved_revision": None,
                "pages": [{"page": i, "mime": mime} for i, (_, mime) in enumerate(pages, 1)],
                "ocr_status": "ready" if ocr else "unavailable", "ocr_text": "", "ocr_engine": None, "ocr_warnings": [], "ocr_quality": {},
                "ocr_suggestion": None, "ocr_validation": None, "ocr_error": None,
                "draft": {"items": []}}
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
        return Response((folder / _original_name(page)).read_bytes(), media_type=pages[page - 1]["mime"])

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

    def recognize_card(doc_id, preserve_draft, runner, group_runner):
        folder = directory(doc_id)
        with locked(folder, nonblocking=True):
            card = read(folder)
            pages = _pages(card)
            if runner is None or (len(pages) > 1 and ocr_sends_external and group_runner is None):
                raise HTTPException(503, ocr_unavailable_reason or "OCR unavailable. Enter fields manually.")
            if view(card)["ocr_status"] in ("text_ready", "draft_ready", "empty"):
                return view(card)
            card["ocr_run_mode"] = "openrouter" if ocr_sends_external else "local"
            try:
                if len(pages) == 1:
                    mime = card["mime"]
                    result = _recognition_result(runner((folder / _original_name(1)).read_bytes(), mime, _photo_filename(mime)))
                else:
                    originals = [((folder / _original_name(page["page"])).read_bytes(), page["mime"]) for page in pages]
                    recognized = group_runner(originals) if group_runner else _local_page_results(originals, runner)
                    result = _group_recognition_result(recognized, len(pages), require_draft=ocr_sends_external)
                card.update(result)
                if (ocr_sends_external and not preserve_draft and card["revision"] == 1
                        and card["draft"] == {"items": []} and card["ocr_suggestion"] is not None):
                    card.update(draft=card["ocr_suggestion"], revision=2, approved_revision=None, ocr_prefilled_revision=2)
            except Exception as exc:
                if hosted_guard is not None and isinstance(exc, HTTPException):
                    raise
                # Do not expose provider error bodies, credentials, or input image/text.
                card.update(ocr_text="", ocr_engine=None, ocr_warnings=[], ocr_quality={}, ocr_suggestion=None,
                            ocr_validation=None, ocr_error="openrouter_failed" if ocr_sends_external else "local_failed",
                            ocr_status="failed")
            write(folder, card)
            return view(card)

    def update(doc_id, body, approving):
        expected = {"revision", "confirmed" if approving else "draft"}
        if not isinstance(body, dict) or set(body) != expected:
            raise HTTPException(422, f"Expected fields: {', '.join(sorted(expected))}")
        folder = directory(doc_id)
        with locked(folder):
            card = read(folder)
            require_revision(card, body["revision"])
            if approving:
                if body["confirmed"] is not True:
                    raise HTTPException(422, "Explicit human confirmation required")
                if any(issue["severity"] == "error" for issue in validate_current(card["draft"])["issues"]):
                    raise HTTPException(422, "Fix blocking validation issues before approving")
                card["approved_revision"] = card["revision"]
            else:
                next_draft = _draft_fields(body["draft"])
                check_matches_for_save(next_draft)
                card.update(draft=next_draft, revision=card["revision"] + 1, approved_revision=None)
            write(folder, card)
            return view(card)

    @app.put("/api/invoices/{doc_id}")
    async def save(doc_id: str, request: Request):
        return await run_in_threadpool(update, doc_id, await _json(request), False)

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

    @app.get("/api/catalog")
    def search_catalog(query: str):
        return {"candidates": lookup(query)}

    def rpc(message):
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
                result = {"candidates": lookup(args["query"])}
            elif name == "draft_list":
                result = list_mcp_drafts(args.get("after_document_id", ""))
            else:
                card = read(directory(args["document_id"]))
                if name == "draft_read":
                    result = view(card)
                elif name == "draft_validate":
                    result = current_validation(card)
                else:
                    result = export(card, args["revision"], args["format"])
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
        result = await run_in_threadpool(rpc, message)
        return Response(status_code=202) if result is None else result

    return app


def _catalog_reader(path):
    lock = Lock()
    cached_key, cached, valid_codes = None, None, frozenset()

    def current():
        from .invoice_catalog import load_catalog
        nonlocal cached_key, cached, valid_codes
        with lock:
            try:
                if path is None:
                    raise FileNotFoundError
                stat = path.stat()
                key = stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
                if key != cached_key:
                    cached = load_catalog(path)
                    valid_codes = frozenset(record.code for record in cached.records
                                            if cached.code_status.get(record.code) != "conflicting_code")
                    cached_key = key
                return cached, valid_codes
            except Exception:
                raise HTTPException(503, "Catalog could not be loaded. Check the local .xlsx configuration.") from None

    def read(query):
        from .invoice_catalog import search_candidates
        return search_candidates(current()[0], query, limit=4)

    return read, lambda: current()[1]


# Existing llm.chat logs paid usage to the main database by default. Isolate
# cabinet reads in a subprocess, force a read-only DB connection, and disable
# spend writes there (not in the main app or this service process).
_VISION_CHILD = """
import json, sys
from app import invoice_vision, llm
llm.record_cost = lambda model, usage: None
if sys.argv[1] == "pages":
    stream = sys.stdin.buffer
    pages = [(stream.read(size), mime) for size, mime in json.loads(sys.argv[2])]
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


def _configured_vision(url, api_key, *, grouped=False):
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
        return run(b"".join(data for data, _ in pages), "pages", layout)

    return recognize_pages if grouped else run


def create_from_env():
    mode = os.getenv("INVOICE_OCR_MODE", "").strip().lower()
    if not mode:
        mode = ("openrouter" if os.getenv("INVOICE_OCR_ENABLED") == "1"
                else "local" if os.getenv("INVOICE_LOCAL_OCR") == "1" else "off")
    if mode not in {"off", "openrouter", "local"}:
        raise ValueError("INVOICE_OCR_MODE must be off, openrouter, or local")
    ocr = ocr_pages = None
    if mode == "openrouter":
        url = os.getenv("INVOICE_SETTINGS_DATABASE_URL", "").strip()
        key = os.getenv("OPENROUTER_API_KEY", "").strip()
        ocr = _configured_vision(url, key)
        ocr_pages = _configured_vision(url, key, grouped=True)
    elif mode == "local":
        from .invoice_ocr import recognize
        ocr = recognize
    return create_app(storage_dir=os.environ["INVOICE_STORAGE"], catalog_path=os.getenv("INVOICE_CATALOG") or None,
                      token=os.getenv("INVOICE_TOKEN") or None, local_dev=os.getenv("INVOICE_LOCAL_DEV") == "1",
                      ocr=ocr, ocr_sends_external=mode == "openrouter", ocr_pages=ocr_pages)
