"""Department-scoped invoice API for installed SYSAI agents (no browser workspace)."""
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re
from zipfile import ZipFile

from defusedxml.ElementTree import iterparse
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.routing import get_route_path

from .. import config, db, invoice_vision
from ..db import SessionLocal, User
from ..invoice_catalog import load_catalog
from ..invoice_service import _body, _create_workspace, _media_type, _write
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


def _bounded_xlsx(data):
    # Bound decompression and spreadsheet dimensions before openpyxl sees the
    # workbook. A tiny XLSX can otherwise declare billions of empty cells.
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if (len(entries) > 128 or sum(item.file_size for item in entries) > MAX_EXPANDED
                or len({item.filename for item in entries}) != len(entries)):
            raise ValueError("Catalog archive exceeds limits")
        elements = 0
        for entry in entries:
            if entry.is_dir():
                continue
            lower = entry.filename.lower()
            if not lower.endswith((".xml", ".rels", ".vml")):
                raise ValueError("Only plain catalog workbooks are supported")
            with archive.open(entry) as stream:
                parents = []
                rows = cells = 0
                for event, element in iterparse(stream, events=("start", "end"), forbid_dtd=True):
                    if event == "end":
                        parents.pop()
                        if parents:
                            parents[-1].remove(element)
                        element.clear()
                        continue
                    elements += 1
                    parents.append(element)
                    if elements > MAX_XML_ELEMENTS or len(parents) > 64:
                        raise ValueError("Catalog XML exceeds limits")
                    ns, _, local = element.tag.rpartition("}")
                    if ns != "{http://schemas.openxmlformats.org/spreadsheetml/2006/main":
                        continue
                    if local == "row":
                        rows += 1
                        cells = 0
                        if max(rows, int(element.get("r", "0"))) > MAX_ROWS:
                            raise ValueError("Catalog has too many rows")
                    if local in {"c", "dimension"}:
                        if local == "c":
                            cells += 1
                            if cells > MAX_COLUMNS:
                                raise ValueError("Catalog has too many columns")
                        for coordinate in element.get("r" if local == "c" else "ref", "").split(":"):
                            if not coordinate:
                                continue
                            match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,5})", coordinate)
                            if not match:
                                raise ValueError("Invalid catalog coordinates")
                            column = 0
                            for ch in match[1]:
                                column = column * 26 + ord(ch) - ord("A") + 1
                            if column > MAX_COLUMNS or int(match[2]) > MAX_ROWS:
                                raise ValueError("Catalog dimensions exceed limits")


def _replace_catalog(path, data, storage=None):
    try:
        _bounded_xlsx(data)
        catalog = load_catalog(BytesIO(data))
        if not any(catalog.code_status.get(row.code) != "conflicting_code" for row in catalog.records):
            raise ValueError("No usable catalog records")
    except Exception:
        raise HTTPException(422, "Expected a readable XLSX with usable catalog rows and supported dimensions") from None
    if storage:
        storage.write(storage.catalog, data, operation="write_catalog")
    else:
        try:
            _write(path, data)
        except OSError:
            raise HTTPException(503, "Catalog storage unavailable") from None
    return {"records": len(catalog.records), "issues": len(catalog.issues)}


@lru_cache(maxsize=8)
def _workspace(data_dir, tenant, ocr_unavailable_reason, engine=None):
    ocr_enabled = ocr_unavailable_reason is None
    path = Path(data_dir) / "supply-invoices" / tenant if data_dir is not None else None
    catalog = path / "catalog.xlsx" if path is not None else None
    storage = DatabaseInvoiceStorage(engine, tenant) if engine is not None else None
    service = _create_workspace(storage_dir=path, catalog_path=catalog, storage=storage,
                                ocr=invoice_vision.recognize if ocr_enabled else None,
                                ocr_sends_external=ocr_enabled,
                                ocr_unavailable_reason=ocr_unavailable_reason,
                                hosted_guard=lambda request: request.scope.get("sysai.invoice_authorized") is _AUTHORIZED)

    @service.put("/api/catalog")
    async def upload_catalog(request: Request):
        if _media_type(request) != XLSX:
            raise HTTPException(415, "Upload a raw XLSX catalog")
        return await run_in_threadpool(_replace_catalog, catalog, await _body(request, MAX_CATALOG), storage)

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
    if not (path in {"/mcp", "/api/catalog", "/api/invoices", "/api/status"} or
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
    engine = db.engine
    if use_database(engine):
        return _workspace(None, tenant, reason, engine)
    data_dir = config.DATA_DIR.resolve()
    root = data_dir / "supply-invoices"
    tenant_path = root / tenant
    if root.resolve() != root or tenant_path.resolve() != tenant_path:
        raise ValueError("Invoice storage cannot be symlinked outside its tenant directory")
    return _workspace(data_dir, tenant, reason)
