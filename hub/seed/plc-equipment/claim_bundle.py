"""Read an operator-provisioned snapshot; never accept claims via MCP arguments."""
import hashlib
import json
from pathlib import Path
import re

from contract import CONFIGURATION, COVERAGE, FACTS, NOT_APPLICABLE, QUOTE, IO_INVENTORY, IO_SCOPE, check, obj

LIMIT = 4 * 1024 * 1024
ARTIFACT_LIMIT = 32 * 1024 * 1024
PREDICATES = {"electrical", "bus", "power", "safety", "channel_requirements_and_reserve",
              "wiring_and_address_mapping", "physical_facts", "substitution_cost", "io_inventory"}
PREDICATES.update(COVERAGE)
FIELDS = {"claim_id", "predicate", "status", "value", "scope", "artifact", "artifact_sha256",
          "locator", "publisher", "reviewer", "document_revision", "trust"}


def has_provenance(entry):
    return (all(isinstance(entry.get(k), str) and entry[k].strip()
                for k in FIELDS - {"scope", "value"})
            and entry["trust"] == "reviewed_primary"
            and bool(re.fullmatch(r"[0-9a-f]{64}", entry["artifact_sha256"])))


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON member: {key}")
        result[key] = value
    return result


def load_bundle(path, catalog_revision):
    with Path(path).open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Claim bundle exceeds size limit")
    bundle = json.loads(raw, object_pairs_hook=unique_object)
    if (not isinstance(bundle, dict) or set(bundle) != {"version", "catalog_revision", "claims"}
            or type(bundle["version"]) is not int or bundle["version"] != 1
            or bundle["catalog_revision"] != catalog_revision or not isinstance(bundle["claims"], list)):
        raise ValueError("Expected v1 claim bundle for the running catalog revision")
    seen = set()
    for entry in bundle["claims"]:
        if not isinstance(entry, dict) or set(entry) != FIELDS:
            raise ValueError("Invalid claim fields")
        if not has_provenance(entry):
            raise ValueError("Invalid claim text")
        if (entry["claim_id"] in seen or entry["predicate"] not in PREDICATES
                or entry["status"] not in {"approved", "draft", "conflicted", "superseded"}):
            raise ValueError("Invalid claim identity, status, trust or provenance")
        predicate = entry["predicate"]
        if predicate == "io_inventory":
            check(entry["value"], IO_INVENTORY, predicate)
            check(entry["scope"], IO_SCOPE, "io_inventory.scope")
            seen.add(entry["claim_id"])
            continue
        if predicate == "physical_facts":
            check(entry["value"], FACTS, "physical_facts")
        elif predicate in COVERAGE:
            check(entry["value"], NOT_APPLICABLE, predicate)
        elif predicate == "substitution_cost":
            check(entry["value"], obj(original=QUOTE, proposed=QUOTE), "substitution_cost")
        elif type(entry["value"]) is not bool:
            raise ValueError("Legacy claim must be boolean")
        seen.add(entry["claim_id"])
        scope = entry["scope"]
        names = {"configuration", "catalog_revision", "instance_id"}
        comparison = entry["predicate"] in {"channel_requirements_and_reserve", "wiring_and_address_mapping", "substitution_cost"}
        if comparison:
            names.add("original_configuration")
        if not isinstance(scope, dict) or set(scope) != names or scope["catalog_revision"] != catalog_revision:
            raise ValueError("Invalid claim scope")
        for key in ("configuration", "original_configuration") if comparison else ("configuration",):
            cfg = scope[key]
            check(cfg, CONFIGURATION, key)
            equipment = [cfg["controller"], *cfg["modules"]]
            if sum(i["instance_id"] == scope["instance_id"] for i in equipment) != 1:
                raise ValueError("Claim must select one instance")
            if any(not {"hardware_revision", "firmware"} <= i.keys() for i in equipment):
                raise ValueError("Claims require exact hardware revision and firmware on every instance")
    return bundle["claims"], hashlib.sha256(raw).hexdigest()


def pinned_digests(bundle_path, claims):
    """Check the operator's local immutable artifact store at snapshot load time."""
    bundle = Path(bundle_path)
    directory = bundle.with_name(bundle.name + ".artifacts")
    if directory.is_symlink() or not directory.is_dir():
        return frozenset()
    verified = set()
    for digest in {row["artifact_sha256"] for row in claims if row["status"] in {"approved", "conflicted"}}:
        source = directory / digest
        try:
            if source.is_symlink() or not source.is_file():
                continue
            with source.open("rb") as stream:
                raw = stream.read(ARTIFACT_LIMIT + 1)
        except OSError:
            continue
        if 0 < len(raw) <= ARTIFACT_LIMIT and hashlib.sha256(raw).hexdigest() == digest:
            verified.add(digest)
    return frozenset(verified)
