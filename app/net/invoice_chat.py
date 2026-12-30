"""Hosted-only tools for existing Supply attachments and draft catalog matching.

All operations use the same guarded workspace routes as the Supply cards. The
MCP has no way to upload photos, grant external OCR consent, or resolve an
ambiguous match as though it were a human choice.
"""
import json
import re

import httpx
from fastapi import HTTPException, Request

from .. import invoice_draft
from ..invoice_service import CHAT_EDIT_GUARD, DOC_ID, MAX_JSON, TOOLS, _body, _json, _media_type, _schema

_ID = {"type": "string", "pattern": f"^{DOC_ID}$"}
_POSITIVE = {"type": "integer", "minimum": 1}
_DOCUMENT = {"document_id": _ID, "revision": _POSITIVE}
_HEADER_FIELDS = set(invoice_draft.HEADER_FIELDS)
_ITEM_FIELDS = set(invoice_draft.ITEM_FIELDS) - {"material_id", "material_status"}
_VALUE = {"anyOf": [{"type": "string", "maxLength": 2000}, {"type": "integer"}, {"type": "null"}]}


def _patch_schema(fields):
    return {"type": "object", "minProperties": 1, "properties": {key: _VALUE for key in sorted(fields)},
            "additionalProperties": False}


_LINE = {"document_id": _ID, "revision": _POSITIVE, "line_number": _POSITIVE}
_CHAT_TOOLS = [
    {"name": "batch_read", "description": "Read recognition status, grouping decisions, generated document IDs and catalog status for a batch ID supplied by the attachment bridge. Does not start OCR. Use groups[].document_id with draft_read to get the revision and line numbers.",
     "inputSchema": _schema({"batch_id": _ID})},
    {"name": "catalog_status", "description": "Check whether the current Supply department has a usable local catalog workbook. Call it yourself; never ask the user whether a catalog exists.",
     "inputSchema": _schema({})},
    {"name": "draft_catalog_match", "description": "Look up up to four catalog candidates for a saved line in the current draft revision. Call it yourself for every unmatched line using document_id from batch_read or draft_list and revision and line_number from draft_read; never ask the user for document IDs, line numbers or permission to match. Always ask the user to choose in the invoice card; never confirm goods codes from chat.",
     "inputSchema": _schema(_LINE)},
    {"name": "draft_edit", "description": "Apply only explicit user corrections to an unapproved invoice: change fields (header, lines), remove lines (delete_lines) or append lines missed by recognition (add_lines, name required). Line numbers in lines and delete_lines are those of the revision you read; after a removal the following lines are renumbered. Never invent values or change totals the user did not give. No catalog selection or approval: an added line has no 1C code until the user picks one in the card, and the invoice cannot go to 1C before that. Read the card first, then use the returned revision for subsequent edits.",
     "inputSchema": {"type": "object", "required": list(_DOCUMENT), "additionalProperties": False,
                     "properties": {**_DOCUMENT, "header": _patch_schema(_HEADER_FIELDS),
                                    "lines": {"type": "array", "minItems": 1, "maxItems": 30,
                                              "items": _schema({"line_number": _POSITIVE,
                                                                "fields": _patch_schema(_ITEM_FIELDS)})},
                                    "delete_lines": {"type": "array", "minItems": 1, "maxItems": 30, "items": _POSITIVE},
                                    "add_lines": {"type": "array", "minItems": 1, "maxItems": 30,
                                                  "items": _patch_schema(_ITEM_FIELDS)}}}},
]
_TOOLS_BY_NAME = {tool["name"]: tool for tool in _CHAT_TOOLS}
_HOSTED_TOOLS = [
    {**tool, "description": "Find saved Supply invoice cards by ID, number and review status. Use next_after_document_id as after_document_id for another page. For a chat attachment use batch_read with its exact batch ID."}
    if tool["name"] == "draft_list" else tool for tool in TOOLS
] + _CHAT_TOOLS


def _valid(value, schema):
    if "anyOf" in schema:
        if value is None or type(value) is int and value.bit_length() <= 80:
            return True
        if not isinstance(value, str) or len(value) > 2000:
            return False
        try:
            value.encode("utf-8")
        except UnicodeError:
            return False
        return True
    if schema["type"] == "object":
        fields = schema["properties"]
        return (isinstance(value, dict) and len(value) >= schema.get("minProperties", 0)
                and set(schema.get("required", ())) <= value.keys() <= fields.keys()
                and all(_valid(v, fields[k]) for k, v in value.items()))
    if schema["type"] == "array":
        return (isinstance(value, list) and schema["minItems"] <= len(value) <= schema["maxItems"]
                and all(_valid(item, schema["items"]) for item in value))
    if schema["type"] == "integer":
        return type(value) is int and 1 <= value < 2**63
    if not isinstance(value, str):
        return False
    if "pattern" in schema:
        return re.fullmatch(schema["pattern"], value) is not None
    return False


async def _get(client, path, *, params=None):
    result = await client.get(path, params=params)
    return _payload(result)


def _payload(response):
    data = response.json()
    if response.is_error:
        detail = data.get("detail")
        raise HTTPException(response.status_code, detail if isinstance(detail, str) else "Invoice request rejected")
    return data


def _exact(candidate):
    reasons = candidate.get("reasons", ())
    return (candidate.get("code_status") == "unique" and
            "technical_dimension_conflict" not in reasons and
            bool({"normalized_name_exact", "exact_article", "exact_code"}.intersection(reasons)))


async def _run(client, name, args, catalog_exists):
    if name == "batch_read":
        batch = await _get(client, f"/api/invoices/batches/{args['batch_id']}")
        for group in batch.get("groups", []):
            group["document_id"] = group.get("invoice_id")
        batch["catalog"] = await _run(client, "catalog_status", {}, catalog_exists)
        return batch
    if name == "catalog_status":
        status = await _get(client, "/api/status")
        if status.get("catalog_pending"):
            return {"catalog_loaded": False, "status": "checking"}
        if status["catalog_loaded"]:
            return {"catalog_loaded": True, "status": "ready"}
        return {"catalog_loaded": False, "status": "unusable" if await catalog_exists() else "missing"}

    path = f"/api/invoices/{args['document_id']}"
    card = await _get(client, path)
    if card["revision"] != args["revision"]:
        raise HTTPException(409, "Draft revision changed. Read the card again before continuing.")
    rows = card["draft"]["items"]
    if name == "draft_edit":
        if card.get("approved_revision") is not None:
            raise HTTPException(409, "An approved invoice cannot be changed by this chat tool")
        seen = set()
        for line in args.get("lines", []):
            number = line["line_number"]
            if number in seen or number > len(rows):
                raise HTTPException(422, "Use distinct line numbers from the saved draft")
            seen.add(number)
            row, fields = rows[number - 1], line["fields"]
            if row.get("material_id") and any(key in fields and fields[key] != row.get(key) for key in ("name", "code", "unit")):
                raise HTTPException(409, "Remove the existing catalog selection in the invoice card before changing line identity")
            row.update(fields)
        deleted = args.get("delete_lines", [])
        if len(set(deleted)) != len(deleted) or any(number > len(rows) or number in seen for number in deleted):
            raise HTTPException(422, "Delete distinct line numbers from the saved draft that are not also being edited")
        added = args.get("add_lines", [])
        if any(not str(fields.get("name") or "").strip() for fields in added):
            raise HTTPException(422, "Every added line needs a name")
        card["draft"]["items"] = [row for number, row in enumerate(rows, 1) if number not in deleted] + added
        card["draft"].update(args.get("header", {}))
        return _payload(await client.put(path, json={"revision": card["revision"], "draft": card["draft"]}))

    index = args["line_number"] - 1
    if not 0 <= index < len(rows):
        raise HTTPException(422, "Line number is outside the saved draft")
    row = rows[index]
    query = (row.get("name") or "").strip() if isinstance(row.get("name"), str) else ""
    candidates = (await _get(client, "/api/catalog", params={"query": query}))["candidates"] if 0 < len(query) <= 300 else []
    exact = len(candidates) == 1 and _exact(candidates[0])
    return {"document_id": args["document_id"], "revision": card["revision"], "line_number": index + 1,
            "query": query, "candidates": candidates, "selection_required": bool(candidates),
            "status": "unique_exact" if exact else "needs_choice" if candidates else "no_match",
            "saved_catalog_code": row.get("material_id") or None}


def install(service, *, authorized, catalog_exists):
    # Delegate the original protocol methods to the existing endpoint, passing
    # a replay of the bounded, parsed request. The service middleware wrapping
    # both endpoints still authorizes the request before any body reads.
    original = next(route for route in service.routes if route.path == "/mcp" and "POST" in route.methods)
    service.routes.remove(original)

    @service.post("/mcp")
    async def chat_mcp(request: Request):
        if _media_type(request) != "application/json":
            raise HTTPException(415, "Expected application/json")
        data = await _body(request, MAX_JSON)

        async def replay():
            return {"type": "http.request", "body": data, "more_body": False}

        try:
            message = await _json(Request(request.scope, receive=replay))
        except HTTPException as exc:
            if exc.status_code == 400 and exc.detail == "Invalid JSON":
                return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            raise

        # Legacy RPC remains the authority for validation of standard methods.
        params = message.get("params") if isinstance(message, dict) else None
        name = params.get("name") if isinstance(params, dict) else None
        if (not isinstance(name, str) or name not in _TOOLS_BY_NAME or message.get("method") != "tools/call"
                or message.get("jsonrpc") != "2.0" or "id" not in message
                or type(message["id"]) not in (str, int, type(None))):
            # Use original bytes to preserve byte limit and content length.
            result = await original.endpoint(Request(request.scope, receive=replay))
            if isinstance(result, dict) and result.get("result", {}).get("tools") == TOOLS:
                result["result"]["tools"] = _HOSTED_TOOLS
            return result

        ident = message["id"]
        if isinstance(ident, str):
            try:
                valid_id = len(ident.encode("utf-8")) <= 512
            except UnicodeError:
                valid_id = False
            if not valid_id:
                return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request ID"}}
        response = {"jsonrpc": "2.0", "id": ident}
        args = params.get("arguments", {})
        if (not _valid(args, _TOOLS_BY_NAME[name]["inputSchema"])
                or (name == "draft_edit" and not ({"header", "lines", "delete_lines", "add_lines"} & args.keys()))):
            return {**response, "error": {"code": -32602, "message": "Invalid tool arguments"}}

        async def dispatch(scope, receive, send):
            internal_scope = {**scope, "sysai.invoice_authorized": authorized}
            if name == "draft_edit" and scope["method"] == "PUT":
                internal_scope["sysai.invoice_chat_edit"] = CHAT_EDIT_GUARD
            await service(internal_scope, receive, send)

        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=dispatch), base_url="http://invoice-workspace") as client:
                result = await _run(client, name, args, catalog_exists)
            content = {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}
        except HTTPException as exc:
            content = {"isError": True, "content": [{"type": "text", "text": exc.detail}]}
        return {**response, "result": content}
