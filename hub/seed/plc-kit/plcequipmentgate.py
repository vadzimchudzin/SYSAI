"""Fresh, fail-closed bridge from a package gate to the local equipment MCP."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import hwcat
import plcchan
import plcspec

BUNDLE_ENV = "SYSAI_PLC_EQUIPMENT_CLAIM_BUNDLE"
MAX_BYTES = 4 * 1024 * 1024
ARTIFACT_LIMIT = 32 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_UNIT = re.compile(r"[A-Za-z0-9_]{1,16}\Z")
_ENVIRONMENT = {"machine_expert": "Machine Expert", "haiwell_happy": "Haiwell Happy",
                "Machine Expert": "Machine Expert", "Haiwell Happy": "Haiwell Happy"}
_SCOPE = ("unit_id", "line_id", "cabinet_id", "spec_revision", "environment", "language")


class _Blocked(ValueError):
    pass


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _digest(value):
    return _sha(json.dumps(value, ensure_ascii=True, sort_keys=True,
                           separators=(",", ":"), allow_nan=False).encode("ascii"))


def _is_digest(value):
    return isinstance(value, str) and bool(_SHA256.fullmatch(value))


def _unique_object(pairs):
    row = {}
    for key, value in pairs:
        if key in row:
            raise ValueError("duplicate JSON member")
        row[key] = value
    return row


def _load(raw):
    return json.loads(raw, object_pairs_hook=_unique_object)


def _read(path, reason):
    try:
        if not path.is_file():
            raise _Blocked(reason)
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if not 0 < len(data) <= MAX_BYTES:
            raise _Blocked(reason)
        return data
    except OSError:
        raise _Blocked(reason) from None


def _under(root, relative):
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise _Blocked("project_input_outside_project")
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise _Blocked("project_input_outside_project")
    return resolved


def _channel(value):
    return value.strip().removeprefix("!").strip().casefold()


def _match_points(spec, points):
    expected = {}
    for row in plcspec.signals(spec):
        if not row["role"].strip() or not _channel(row["channel"]) or row["dir"] not in {"in", "out"}:
            raise _Blocked("spec_signal_not_assigned")
        point = f'{row["owner"]}.{row["role"]}' if row["owner"] else row["role"]
        if point.casefold() in expected:
            raise _Blocked("duplicate_spec_point_identity")
        expected[point.casefold()] = (point, row["dir"], _channel(row["channel"]))
    if not isinstance(points, list) or sorted(row["point_id"] for row in points) != sorted(
            point[0] for point in expected.values()):
        raise _Blocked("equipment_spec_point_ids_mismatch")
    for row in points:
        _, direction, channel = expected[row["point_id"].casefold()]
        # Exact cfg/inventory point equality in the MCP binds this mapping to the
        # operator-reviewed instance, connector and terminal, not a caller-only alias.
        signal_direction = {"DI": "in", "AI": "in", "DO": "out", "AO": "out"}.get(row.get("signal"))
        if row.get("direction") != direction or signal_direction != direction:
            raise _Blocked("equipment_spec_direction_mismatch")
        if not isinstance(row.get("channel"), str) or _channel(row["channel"]) != channel:
            raise _Blocked("equipment_spec_channel_mismatch")


def _recheck_primary_artifacts(bundle, digests):
    if (not isinstance(digests, list) or not digests or not all(_is_digest(d) for d in digests)
            or digests != sorted(set(digests))):
        raise _Blocked("equipment_mcp_invalid_review")
    store = bundle.with_name(bundle.name + ".artifacts")
    if store.is_symlink() or not store.is_dir():
        raise _Blocked("equipment_primary_artifact_changed")
    for digest in digests:
        path = store / digest
        try:
            if path.is_symlink() or not path.is_file():
                raise _Blocked("equipment_primary_artifact_changed")
            with path.open("rb") as stream:
                data = stream.read(ARTIFACT_LIMIT + 1)
        except OSError:
            raise _Blocked("equipment_primary_artifact_changed") from None
        if not 0 < len(data) <= ARTIFACT_LIMIT or _sha(data) != digest:
            raise _Blocked("equipment_primary_artifact_changed")


def _equipment_server():
    sibling = Path(__file__).resolve().parent.parent / "plc-equipment"
    # Checkout and separately installed Hub tool, respectively.
    return next((path for path in (sibling / "server.py", sibling / "plc-equipment" / "server.py")
                 if path.is_file()), None)


def _review_bom(server, bundle, configuration):
    protocol = "2025-06-18"
    requests = [
        dict(jsonrpc="2.0", id=1, method="initialize", params={"protocolVersion": protocol,
             "capabilities": {}, "clientInfo": {"name": "plcequipmentgate", "version": "1"}}),
        dict(jsonrpc="2.0", method="notifications/initialized"),
        dict(jsonrpc="2.0", id=2, method="tools/call", params={"name": "plc_equipment_review_bom",
             "arguments": {"configuration": configuration}}),
    ]
    try:
        proc = subprocess.run([sys.executable, "-E", "-s", str(server), "--claim-bundle", str(bundle)],
                              cwd=server.parent, capture_output=True, timeout=15,
                              input="".join(json.dumps(row) + "\n" for row in requests).encode("ascii"))
    except (OSError, subprocess.TimeoutExpired):
        raise _Blocked("equipment_mcp_unavailable") from None
    if proc.returncode:
        raise _Blocked("equipment_mcp_failed")
    try:
        hello, answer = map(_load, proc.stdout.splitlines())
        if (hello["jsonrpc"] != "2.0" or hello["id"] != 1
                or hello["result"]["protocolVersion"] != protocol
                or hello["result"]["serverInfo"]["name"] != "plc-equipment"
                or answer["jsonrpc"] != "2.0" or answer["id"] != 2):
            raise ValueError
        if answer["result"].get("isError"):
            raise _Blocked("equipment_configuration_rejected")
        review = answer["result"]["structuredContent"]
        if not isinstance(review, dict):
            raise ValueError
        return review
    except _Blocked:
        raise
    except (ValueError, TypeError, KeyError, AttributeError):
        raise _Blocked("equipment_mcp_invalid_response") from None


def _review(project_dir, *, unit_id, line_id, cabinet_id, spec_file, spec_revision,
           environment, language, ordered_models):
    """Check one exact current cabinet. Never accepts a client receipt or review override."""
    verdict = dict(unit_id=unit_id, line_id=line_id, cabinet_id=cabinet_id,
                   spec_revision=spec_revision, approved=False, status="needs_evidence",
                   reason="equipment_input_invalid", io_completeness="unknown", binding=None)
    try:
        if (not isinstance(unit_id, str) or not _UNIT.fullmatch(unit_id)
                or not all(isinstance(v, str) and v and v == v.strip() for v in (line_id, cabinet_id))
                or not isinstance(spec_file, str) or not spec_file or not _is_digest(spec_revision)
                or environment not in _ENVIRONMENT or not isinstance(language, str) or language.upper() not in {"ST", "LD"}
                or not isinstance(ordered_models, (tuple, list)) or not ordered_models
                or not all(isinstance(m, str) and m.strip() for m in ordered_models)):
            raise _Blocked("exact_unit_configuration_required")
        expected = dict(unit_id=unit_id, line_id=line_id, cabinet_id=cabinet_id, spec_revision=spec_revision,
                        environment=_ENVIRONMENT[environment], language=language.upper())
        root = Path(project_dir).resolve(strict=True)
        spec_path = _under(root, spec_file)
        source_file = Path("_work") / "equipment" / f"{unit_id}.equipment.json"
        source_path = _under(root, source_file)
        spec_raw = _read(spec_path, "specification_unavailable")
        if _sha(spec_raw) != spec_revision:
            raise _Blocked("specification_revision_mismatch")
        source_raw = _read(source_path, "equipment_input_missing")
        spec = _load(spec_raw.decode("utf-8-sig"))
        if _models(spec.get("project", {}).get("controller")) != tuple(ordered_models):
            raise _Blocked("specification_bom_mismatch")
        source = _load(source_raw)
        if (not isinstance(source, dict) or set(source) != {"version", "configuration"}
                or type(source["version"]) is not int or source["version"] != 1):
            raise _Blocked("equipment_input_version_unsupported")
        cfg = source["configuration"]
        if not isinstance(cfg, dict) or {key: cfg.get(key) for key in _SCOPE} != expected:
            raise _Blocked("equipment_input_scope_mismatch")
        controller, modules = cfg["controller"], cfg["modules"]
        if (not isinstance(modules, list) or not all(type(m["slot"]) is int for m in modules)
                or [m["slot"] for m in modules] != sorted(m["slot"] for m in modules)):
            raise _Blocked("equipment_input_slot_order_mismatch")
        devices = [controller, *modules]
        if [row["model"].strip().casefold() for row in devices] != [m.strip().casefold() for m in ordered_models]:
            raise _Blocked("equipment_input_bom_mismatch")
        if not all(isinstance(row.get(k), str) and row[k].strip() for row in devices
                   for k in ("instance_id", "hardware_revision", "firmware")) or not isinstance(cfg.get("requirements"), dict):
            raise _Blocked("exact_equipment_inputs_required")
        points = cfg["io_points"]
        _match_points(spec, points)
        server = _equipment_server()
        if server is None:
            raise _Blocked("equipment_mcp_unavailable")
        setting = os.environ.get(BUNDLE_ENV)
        if not setting or not Path(setting).is_absolute():
            raise _Blocked("operator_claim_bundle_required")
        bundle = Path(setting).resolve()
        if bundle.is_relative_to(root):
            raise _Blocked("operator_claim_bundle_inside_project")
        bundle_sha = _sha(_read(bundle, "operator_claim_bundle_unavailable"))
        actual = _review_bom(server, bundle, cfg)
        if (any(actual.get(key) != expected[key] for key in _SCOPE)
                or actual.get("claim_bundle_revision") != bundle_sha or not _is_digest(actual.get("catalog_revision"))):
            raise _Blocked("equipment_review_binding_mismatch")
        if _under(root, spec_file) != spec_path or _under(root, source_file) != source_path or Path(setting).resolve() != bundle:
            raise _Blocked("equipment_input_changed")
        for path, digest in ((spec_path, spec_revision), (source_path, _sha(source_raw)), (bundle, bundle_sha)):
            if _sha(_read(path, "equipment_input_changed")) != digest:
                raise _Blocked("equipment_input_changed")
        io_status = actual.get("io_completeness")
        status = actual.get("status")
        approved = actual.get("approved")
        if (status not in {"compatible", "incompatible", "needs_evidence"} or type(approved) is not bool
                or approved != (status == "compatible")
                or io_status not in {"unknown", "verified_empty", "verified_nonempty"}
                or approved and io_status != ("verified_nonempty" if points else "verified_empty")):
            raise _Blocked("equipment_mcp_invalid_review")
        primary_artifacts = actual.get("primary_artifact_sha256") if approved else []
        if approved:
            actual_modules = actual.get("modules")
            if not isinstance(actual_modules, list) or len(actual_modules) != len(modules):
                raise _Blocked("equipment_mcp_invalid_review")
            for supplied, returned in zip(devices, [actual.get("controller"), *actual_modules]):
                if (not isinstance(returned, dict) or returned.get("status") != "compatible"
                        or any(returned.get(key) != value for key, value in supplied.items())):
                    raise _Blocked("equipment_review_binding_mismatch")
            checks = actual.get("physical_checks")
            if (not isinstance(checks, list) or not all(isinstance(c, dict) and c.get("status") == "pass" for c in checks)
                    or not any(c.get("check") == "io_completeness" and c.get("claim_ids") for c in checks)):
                raise _Blocked("equipment_mcp_invalid_review")
            _recheck_primary_artifacts(bundle, primary_artifacts)
        binding = dict(version=1, **expected, primary_artifact_sha256=primary_artifacts, configuration_sha256=_digest(cfg),
                       engineering_input_sha256=_sha(source_raw), catalog_revision=actual["catalog_revision"],
                       claim_bundle_revision=bundle_sha, io_completeness=io_status, status=status, approved=approved)
        return {**verdict, "status": status, "reason": "review_approved" if approved else "review_not_approved",
                "approved": approved, "io_completeness": io_status,
                "binding": {**binding, "sha256": _digest(binding)}}
    except _Blocked as exc:
        return {**verdict, "reason": str(exc)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return verdict


def _models(bom):
    if not isinstance(bom, str):
        return ()
    return tuple(part.strip().casefold() for part in hwcat._split_config(plcchan.VENDOR.sub('', bom.strip())))


def review(project_dir: str, *, binding: dict, unit: dict) -> dict:
    """Read current v2 stage binding and trusted operator review for one cabinet.

    Call inside the package readiness gate and again during its final recheck.
    Only `approved is True` with `status == "compatible"` clears this check.
    """
    invalid = dict(status="needs_evidence", approved=False, reason="equipment_stage_binding_mismatch")
    try:
        if (not isinstance(binding, dict) or type(binding.get("version")) is not int
                or binding["version"] != 2 or not isinstance(unit, dict)):
            return invalid
        identity = unit["id"]
        spec_revision = binding["spec_sha256"]
        models = _models(binding["controller"])
        if (binding["unit"] != identity or not models or _models(unit["controller"]) != models
                or unit.get("spec_revision") not in (None, "", spec_revision)
                or unit.get("language") and unit["language"].casefold() != binding["language"].casefold()):
            return invalid
        result = _review(project_dir, unit_id=identity, line_id=unit.get("line_id"),
                         cabinet_id=unit.get("cabinet_id") or unit.get("cabinet"),
                         spec_file=binding["spec_file"], spec_revision=spec_revision,
                         environment=binding["ide"], language=binding["language"], ordered_models=models)
        evidence = result.pop("binding")
        if evidence is not None:
            result.update({key: evidence[key] for key in ("configuration_sha256", "engineering_input_sha256",
                                                           "catalog_revision", "claim_bundle_revision")})
            result["binding_sha256"] = _digest(dict(stage_binding=binding, equipment=evidence))
        return result
    except (ValueError, TypeError, KeyError, AttributeError):
        return invalid


_SNAPSHOT_DIGESTS = ("configuration_sha256", "engineering_input_sha256", "catalog_revision",
                     "claim_bundle_revision", "binding_sha256")
_CATALOG_FILES = ("plc_haiwell.json", "plc_schneider.json")
_IO_SCOPE = ("unit_id", "line_id", "cabinet_id", "spec_revision")
_BOM_PREDICATES = {"physical_facts", "load_limits", "common_and_isolation", "timing",
                   "environment", "functional_safety"}


def _snapshot_artifacts(claims, cfg, catalog_revision):
    # Conservative superset of the MCP's pinned, approved BOM evidence. The
    # package rows do not carry the private list of selected artifacts. Do not
    # filter on *current* availability: that would hide a disappeared pin.
    instances = {row["instance_id"] for row in (cfg["controller"], *cfg["modules"])}
    io_scope = {k: cfg[k] for k in _IO_SCOPE}
    digests = set()
    for claim in claims:
        if claim["status"] != "approved":
            continue
        predicate, scope = claim["predicate"], claim["scope"]
        if ((predicate == "io_inventory" and scope == io_scope)
                or (predicate in _BOM_PREDICATES and scope.get("configuration") == cfg
                    and scope.get("instance_id") in instances and scope.get("catalog_revision") == catalog_revision)):
            digest = claim.get("artifact_sha256")
            if not _is_digest(digest):
                raise _Blocked("equipment_primary_artifact_changed")
            digests.add(digest)
    if not digests:
        raise _Blocked("equipment_primary_artifact_changed")
    return digests


def verify_snapshot(project_dir: str, *, reviews: list[dict]) -> bool:
    """Recheck bytes for all trusted approved review rows, without rerunning MCP.

    Caller checks the complete stage bindings and compares fresh review rows
    before calling this final check. This is not an atomic filesystem snapshot.
    """
    try:
        if not isinstance(reviews, list) or not reviews:
            return False
        seen = set()
        for row in reviews:
            if not isinstance(row, dict) or row.get("status") != "compatible" or row.get("approved") is not True:
                return False
            unit = row.get("unit")
            if (not isinstance(unit, str) or not _UNIT.fullmatch(unit) or unit in seen
                    or not all(_is_digest(row.get(k)) for k in _SNAPSHOT_DIGESTS)):
                return False
            seen.add(unit)
        root = Path(project_dir).resolve(strict=True)
        server = _equipment_server()
        setting = os.environ.get(BUNDLE_ENV)
        if not root.is_dir() or server is None or not setting or not Path(setting).is_absolute():
            return False
        bundle = Path(setting).resolve(strict=True)
        if bundle.is_relative_to(root):
            return False
        bundle_raw = _read(bundle, "operator_claim_bundle_unavailable")
        bundle_sha = _sha(bundle_raw)
        catalog = server.resolve(strict=True).parent.parent / "plc-kit" / "catalog"
        catalog_rev = _sha(":".join(_sha(_read(catalog / f, "catalog_unavailable"))
                                     for f in _CATALOG_FILES).encode("ascii"))
        bundle_doc = _load(bundle_raw)
        if (type(bundle_doc["version"]) is not int or bundle_doc["version"] != 1
                or bundle_doc["catalog_revision"] != catalog_rev or not isinstance(bundle_doc["claims"], list)):
            return False
        artifacts = set()
        for row in reviews:
            if row["claim_bundle_revision"] != bundle_sha or row["catalog_revision"] != catalog_rev:
                return False
            relative = Path("_work") / "equipment" / f"{row['unit']}.equipment.json"
            raw = _read(_under(root, relative), "equipment_input_missing")
            if _sha(raw) != row["engineering_input_sha256"]:
                return False
            source = _load(raw)
            if (set(source) != {"version", "configuration"}
                    or type(source["version"]) is not int or source["version"] != 1):
                return False
            cfg = source["configuration"]
            if cfg["unit_id"] != row["unit"] or _digest(cfg) != row["configuration_sha256"]:
                return False
            artifacts.update(_snapshot_artifacts(bundle_doc["claims"], cfg, catalog_rev))
        _recheck_primary_artifacts(bundle, sorted(artifacts))
        return os.environ.get(BUNDLE_ENV) == setting and Path(setting).resolve(strict=True) == bundle
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return False
