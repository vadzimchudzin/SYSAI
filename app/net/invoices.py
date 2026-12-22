"""Department-scoped invoice API for SYSAI agents and read-only catalog discovery."""
import json
import re
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from weakref import WeakValueDictionary
from xml.parsers.expat import ParserCreate
from zipfile import ZipFile

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.routing import get_route_path

from .. import config, db, invoice_vision
from ..db import Department, SessionLocal, User
from ..invoice_catalog import catalog_import_summary
from ..invoice_service import _CatalogReader, _body, _create_workspace, _media_type, _write
from ..invoice_storage import DatabaseInvoiceStorage, invoice_tenant, use_database
from . import access, agents, departments, enabled, gateway, invoice_chat

PREFIX = "/agents/api/supply"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_CATALOG = 8 * 1024 * 1024
MAX_EXPANDED = 80 * 1024 * 1024
MAX_ROWS, MAX_COLUMNS, MAX_XML_ELEMENTS = 50_000, 48, 2_400_000
_AUTHORIZED = object()
_UNCACHED = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _tenant(request):
    if not enabled():
        return 404, None, None
    scheme, _, raw = request.headers.get("authorization", "").partition(" ")
    ctx = agents.authenticate(raw.strip(), request.client.host if request.client else "") if scheme.lower() == "bearer" else None
    if ctx is None:
        return 401, None, None
    # Match agent provisioning: approved superusers may own a department's
    # agent without joining it, but each bearer still has a single department.
    with SessionLocal() as session:
        user = session.get(User, ctx.user_id)
        if user is not None and user.status == "approved" and user.role == "superuser":
            department = departments.active(session, ctx.department_id)
        else:
            department = departments.membership(session, user)
        if (department is None or department.id != ctx.department_id or
                "invoices" not in departments.workspace(department)["capabilities"]):
            return 403, None, None
        tenant = invoice_tenant(department.id, department.created_at)
        if tenant is None:
            return 403, None, None
        return 200, tenant, ctx


_SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_ROW_TAG, _CELL_TAG, _DIMENSION_TAG = (_SHEET_NS + tag for tag in ("row", "c", "dimension"))
_COORDINATE = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,5})")


def _reject_catalog_xml(*_args):
    raise ValueError("Catalog XML cannot contain a DTD or entity declaration")


def _bounded_xlsx(data):
    # Check decompression, XML complexity and spreadsheet dimensions before
    # openpyxl allocates cells. Expat callbacks avoid building any XML tree.
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if (len(entries) > 128 or sum(item.file_size for item in entries) > MAX_EXPANDED
                or len({item.filename for item in entries}) != len(entries)):
            raise ValueError("Catalog archive exceeds limits")
        elements = 0
        for entry in entries:
            if entry.is_dir():
                continue
            if not entry.filename.lower().endswith((".xml", ".rels", ".vml")):
                raise ValueError("Only plain catalog workbooks are supported")
            depth = rows = cells = 0

            def start(tag, attributes):
                nonlocal elements, depth, rows, cells
                elements += 1
                depth += 1
                if elements > MAX_XML_ELEMENTS or depth > 64:
                    raise ValueError("Catalog XML exceeds limits")
                if tag == _ROW_TAG:
                    rows += 1
                    cells = 0
                    if max(rows, int(attributes.get("r", "0"))) > MAX_ROWS:
                        raise ValueError("Catalog has too many rows")
                elif tag == _CELL_TAG or tag == _DIMENSION_TAG:
                    is_cell = tag == _CELL_TAG
                    if is_cell:
                        cells += 1
                        if cells > MAX_COLUMNS:
                            raise ValueError("Catalog has too many columns")
                    for coordinate in attributes.get("r" if is_cell else "ref", "").split(":"):
                        if not coordinate:
                            continue
                        match = _COORDINATE.fullmatch(coordinate)
                        if not match:
                            raise ValueError("Invalid catalog coordinates")
                        column = 0
                        for ch in match[1]:
                            column = 26 * column + ord(ch) - 64
                        if column > MAX_COLUMNS or int(match[2]) > MAX_ROWS:
                            raise ValueError("Catalog dimensions exceed limits")

            def end(_tag):
                nonlocal depth
                depth -= 1

            parser = ParserCreate(namespace_separator="}")
            parser.StartElementHandler = start
            parser.EndElementHandler = end
            parser.StartDoctypeDeclHandler = _reject_catalog_xml
            parser.EntityDeclHandler = _reject_catalog_xml
            parser.UnparsedEntityDeclHandler = _reject_catalog_xml
            parser.ExternalEntityRefHandler = _reject_catalog_xml
            with archive.open(entry) as stream:
                while chunk := stream.read(64 * 1024):
                    parser.Parse(chunk, False)
                parser.Parse(b"", True)


def _replace_catalog(path, data, storage=None, reader=None):
    try:
        _bounded_xlsx(data)
        summary = catalog_import_summary(BytesIO(data))
    except Exception:
        raise HTTPException(422, "Expected a readable XLSX with usable catalog rows and supported dimensions") from None
    if storage:
        key = storage.write(storage.catalog, data, operation="write_catalog", validated_catalog=True)
    else:
        try:
            key = _write(path, data, identity=reader is not None)
        except OSError:
            raise HTTPException(503, "Catalog storage unavailable") from None
    if reader is not None:
        reader.published(key)
    return summary


_catalog_readers = WeakValueDictionary()
_catalog_readers_lock = Lock()


def _shared_catalog_reader(data_dir, tenant, engine, catalog, storage):
    # OCR options can differ across agents or the Hub. They must not create a
    # second catalog index for the same tenant and backend.
    key = (data_dir, tenant, engine)
    with _catalog_readers_lock:
        reader = _catalog_readers.get(key)
        if reader is None:
            path = catalog.resolve() if catalog is not None else None
            _catalog_readers[key] = reader = _CatalogReader(path, storage)
        return reader


@lru_cache(maxsize=8)
def _workspace(data_dir, tenant, ocr_unavailable_reason, engine=None):
    ocr_enabled = ocr_unavailable_reason is None
    path = Path(data_dir) / "supply-invoices" / tenant if data_dir is not None else None
    catalog = path / "catalog.xlsx" if path is not None else None
    storage = DatabaseInvoiceStorage(engine, tenant) if engine is not None else None
    reader = _shared_catalog_reader(data_dir, tenant, engine, catalog, storage)
    service = _create_workspace(storage_dir=path, catalog_path=catalog, storage=storage, catalog_reader=reader,
                                ocr=invoice_vision.recognize if ocr_enabled else None,
                                ocr_sends_external=ocr_enabled,
                                ocr_unavailable_reason=ocr_unavailable_reason,
                                hosted_guard=lambda request: request.scope.get("sysai.invoice_authorized") is _AUTHORIZED)

    @service.put("/api/catalog")
    async def upload_catalog(request: Request):
        if _media_type(request) != XLSX:
            raise HTTPException(415, "Upload a raw XLSX catalog")
        return await run_in_threadpool(_replace_catalog, catalog, await _body(request, MAX_CATALOG), storage, service.state.catalog_reader)

    async def catalog_exists():
        if storage:
            return await run_in_threadpool(storage.exists, storage.catalog)
        return bool(catalog and await run_in_threadpool(catalog.is_file))

    invoice_chat.install(service, authorized=_AUTHORIZED, catalog_exists=catalog_exists)
    return service


async def hosted_invoices(scope, receive, send):
    """Authorize before request-body reads, then dispatch to the private tenant API."""
    if scope["type"] != "http":
        await send({"type": "websocket.close", "code": 1008})
        return
    path = get_route_path(scope)
    if not (path in {"/mcp", "/api/catalog", "/api/catalog/1c", "/api/invoices", "/api/status"} or
            path.startswith("/api/invoices/")):
        await JSONResponse({"detail": "Not found"}, 404, headers=_UNCACHED)(scope, receive, send)
        return
    request = Request(scope)
    try:
        status, tenant, ctx = await run_in_threadpool(_tenant, request)
    except SQLAlchemyError:
        await JSONResponse({"detail": "Invoice storage unavailable"}, 503, headers=_UNCACHED)(scope, receive, send)
        return
    if status != 200:
        headers = {**_UNCACHED, **({"WWW-Authenticate": "Bearer"} if status == 401 else {})}
        detail = {401: "Valid SYSAI agent bearer required", 403: "Supply department access required", 404: "Not found"}
        await JSONResponse({"detail": detail[status]}, status, headers=headers)(scope, receive, send)
        return
    app = scope.get("app")
    if tenant in getattr(getattr(app, "state", None), "invoice_legacy_blocked", ()):
        await JSONResponse({"detail": "Saved invoices require a storage migration. Contact the server administrator."},
                           503, headers=_UNCACHED)(scope, receive, send)
        return
    try:
        service = await run_in_threadpool(_configured_workspace, tenant, ctx)
    except (OSError, ValueError):
        await JSONResponse({"detail": "Invoice storage unavailable"}, 503, headers=_UNCACHED)(scope, receive, send)
        return
    wrapped = {**scope, "sysai.invoice_authorized": _AUTHORIZED}
    if path.endswith("/recognize"):
        wrapped["sysai.invoice_recognizer"] = lambda data, mime, filename: _recognize(request, tenant, data, mime, filename)
        wrapped["sysai.invoice_batch_classifier"] = lambda pages: _classify_batch(request, tenant, pages)
        wrapped["sysai.invoice_pages_recognizer"] = lambda pages: invoice_vision.recognize_pages(
            pages, chat=_recognition_chat(request, tenant), model=gateway.model_for("vision"))
        wrapped["sysai.invoice_pages_rechecker"] = lambda pages, result: invoice_vision.recheck_pages(
            pages, result, chat=_recognition_chat(request, tenant), model=gateway.model_for("vision"))
    await service(wrapped, receive, send)


class LegacyInvoiceMCP:
    """Exact compatibility alias; dispatch through the same tenant guard."""

    async def __call__(self, scope, receive, send):
        path = scope.get("root_path", "").rstrip("/") + "/mcp"
        await hosted_invoices({**scope, "path": path, "raw_path": path.encode("utf-8")}, receive, send)


def _recognize(request, tenant, data, mime, filename):
    return invoice_vision.recognize(data, mime, filename, chat=_recognition_chat(request, tenant),
                                    model=gateway.model_for("vision"))


def _classify_batch(request, tenant, pages):
    from ..invoice_batch import classify_invoice_batch

    return classify_invoice_batch(pages, chat=_recognition_chat(request, tenant), model=gateway.model_for("vision"))


def _recognition_chat(request, tenant):
    def chat(model, messages, *, temperature, max_tokens, timeout):
        # A batch may outlive the request or do several Vision calls. Recheck
        # the bearer, current membership and unchanged tenant at transmission.
        status, current, ctx = _tenant(request)
        if status != 200 or current != tenant:
            raise HTTPException(status if status != 200 else 403, "Invoice authorization no longer valid")
        try:
            return gateway.private_invoice_vision(ctx, model, messages, max_tokens=max_tokens, timeout=timeout)
        except gateway.GatewayError as exc:
            if exc.code == "budget_exceeded":
                raise HTTPException(429, "Invoice recognition budget has been reached") from None
            if exc.code == "model_not_allowed":
                raise HTTPException(403, "Agent access does not allow Vision") from None
            if exc.code == "no_key":
                raise HTTPException(503, exc.message) from None
            raise

    return chat


def _configured_workspace(tenant, ctx):
    reason = None
    if "vision" not in access.rules_for(ctx.agent_id)["models"]["tiers"]:
        reason = "Agent access does not allow Vision"
    elif not gateway.model_for("vision"):
        reason = "Select an image-capable invoice recognition model in SYSAI settings"
    elif not str(config.openrouter_key() or "").strip():
        reason = gateway.INVOICE_VISION_NO_KEY
    return _tenant_workspace(tenant, reason)


def _tenant_workspace(tenant, reason):
    engine = db.engine
    if use_database(engine):
        return _workspace(None, tenant, reason, engine)
    data_dir = config.DATA_DIR.resolve()
    root = data_dir / "supply-invoices"
    tenant_path = root / tenant
    if root.resolve() != root or tenant_path.resolve() != tenant_path:
        raise ValueError("Invoice storage cannot be symlinked outside its tenant directory")
    return _workspace(data_dir, tenant, reason)


def _catalog_department(department):
    if department is None or "invoices" not in departments.workspace(department)["capabilities"]:
        return None
    tenant = invoice_tenant(department.id, department.created_at)
    return (department.id, department.name, tenant) if tenant else None


def hub_catalog_department(user_id, department_id=None):
    """Only an approved superuser can explicitly select a different tenant."""
    with SessionLocal() as session:
        user = session.get(User, user_id)
        if user is None or user.status != "approved":
            return None
        if user.role == "superuser":
            return _catalog_department(departments.active(session, department_id))
        if department_id is None:
            return _catalog_department(departments.membership(session, user))
        return None


def hub_catalog_departments(user_id):
    """Return selectable department names and IDs, not storage keys."""
    with SessionLocal() as session:
        user = session.get(User, user_id)
        if user is None or user.status != "approved" or user.role != "superuser":
            return []
        active = session.query(Department).filter_by(active=True).order_by(Department.name, Department.id)
        return [(entry[0], entry[1]) for row in active if (entry := _catalog_department(row))]


async def hub_catalog_call(tenant, tool, query=None):
    """Invoke only the existing read-only catalog tools in-process. No bearer is minted."""
    if tool not in ("catalog_status", "catalog_lookup"):
        raise ValueError("Not a Hub catalog tool")
    service = await run_in_threadpool(_tenant_workspace, tenant, "OCR is not available in the Hub")

    async def dispatch(scope, receive, send):
        await service({**scope, "sysai.invoice_authorized": _AUTHORIZED}, receive, send)

    arguments = {"query": query} if tool == "catalog_lookup" else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=dispatch),
                                 base_url="http://invoice-workspace") as client:
        response = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                   "params": {"name": tool, "arguments": arguments}})
    response.raise_for_status()
    result = response.json()["result"]
    if result.get("isError"):
        return None
    return json.loads(result["content"][0]["text"])
