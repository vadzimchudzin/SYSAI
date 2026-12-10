"""Read-only PLC equipment MCP over newline-delimited JSON-RPC stdio."""

import argparse
import json
import sys

from contract import INPUTS, check
from equipment import EquipmentCatalog

VERSION = "1.0.0"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
DESCRIPTIONS = {
    "plc_equipment_search": "Find an exact PLC/module SKU or alias, or list unapproved prefix/family hints.",
    "plc_equipment_lookup": "Read one exact PLC/module variant and its local catalog provenance.",
    "plc_equipment_review_bom": "Check one controller and its ordered module instances. Missing critical evidence blocks approval.",
}

HANDLERS = {
    "plc_equipment_search": "search_equipment", "plc_equipment_lookup": "get_equipment",
    "plc_equipment_review_bom": "validate_configuration",
    "plc_equipment_compare_substitution": "compare_substitution",
}
DESCRIPTIONS["plc_equipment_compare_substitution"] = "Compare a proposed module replacement without changing the BOM."
TOOLS = [{"name": name, "description": DESCRIPTIONS[name], "inputSchema": schema,
          "annotations": {"readOnlyHint": True, "openWorldHint": False}}
         for name, schema in INPUTS.items()]


def dispatch(catalog, method, params):
    if method == "initialize":
        requested = params.get("protocolVersion")
        return {"protocolVersion": requested if requested in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "plc-equipment", "version": VERSION}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    name, args = params.get("name"), params.get("arguments", {})
    try:
        if not isinstance(name, str) or name not in INPUTS:
            raise ValueError("Unknown tool")
        check(args, INPUTS[name])
        data = getattr(catalog, HANDLERS[name])(**args)
    except ValueError as error:
        return {"isError": True, "content": [{"type": "text", "text": str(error)}]}
    return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
            "structuredContent": data}


def handle(catalog, msg):
    mid = msg.get("id") if isinstance(msg, dict) else None
    response = {"jsonrpc": "2.0", "id": mid}
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return {**response, "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in msg:
        return None
    method, params = msg["method"], msg.get("params", {})
    if method not in ("initialize", "ping", "tools/list", "tools/call"):
        return {**response, "error": {"code": -32601, "message": "Method not found"}}
    if not isinstance(params, dict):
        return {**response, "error": {"code": -32602, "message": "Expected object params"}}
    return {**response, "result": dispatch(catalog, method, params)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--claim-bundle", help="Trusted operator-provisioned v1 JSON snapshot")
    options = parser.parse_args()
    try:
        catalog = EquipmentCatalog(claim_bundle=options.claim_bundle)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Cannot load equipment catalog: {error}\n")
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = handle(catalog, message)
        if reply is not None:
            print(json.dumps(reply, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
