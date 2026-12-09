"""Read-only projection of plc-kit's local catalog, not an engineering approval source."""

from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from physical import evaluate, io_completeness
from claim_bundle import has_provenance, load_bundle, pinned_digests
from contract import CONFIGURATION, COVERAGE, IO_INVENTORY, IO_SCOPE_FIELDS, NOT_APPLICABLE, TEXT, check

CATALOG = Path(__file__).resolve().parent.parent / "plc-kit" / "catalog"
FILES = ("plc_haiwell.json", "plc_schneider.json")
CRITICAL = ("electrical", "bus", "power", "safety")


def key(text):
    # Do not strip internal punctuation or map lookalikes: either may change an SKU.
    return text.strip().lower()


class EquipmentCatalog:
    def __init__(self, catalog_dir=CATALOG, *, claims=(), claim_bundle=None):
        self._models = defaultdict(list)
        self._aliases = defaultdict(list)
        self._families = defaultdict(list)
        self._claims = deepcopy(tuple(claims))
        candidate_raw = Path(__file__).with_name("manufacturer_candidates.json").read_bytes()
        candidate_data = json.loads(candidate_raw)
        candidates = {r["sku"]: r for r in candidate_data["records"]}
        self.manufacturer_candidate_revision = hashlib.sha256(candidate_raw).hexdigest()
        digests = []
        for filename in FILES:
            raw = (catalog_dir / filename).read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            digests.append(sha)
            data = json.loads(raw)
            for section, kind in (("cpus", "plc"), ("modules", "module")):
                for index, row in enumerate(data[section]):
                    model, vendor = row["model"], data["vendor"]
                    aliases = [f"{vendor} {model}", *row.get("aliases", [])]
                    card = {
                        "variant_id": f"{vendor.lower()}:{model}", "model": model, "vendor": vendor,
                        "kind": kind, "environment": "Machine Expert" if filename == "plc_schneider.json" else "Haiwell Happy",
                        "aliases": aliases,
                        "hardware_revision": None, "region": None,
                        "status": "grouped_variant" if "/" in model else "catalog_reference",
                        "approved": False, "claims": [], "source_gaps": list(CRITICAL),
                        "provenance": {"artifact": f"plc-kit/catalog/{filename}", "sha256": sha,
                                       "locator": f"/{section}/{index}", "source": data["source"],
                                       "row_source": row.get("source"), "status": "unreviewed"},
                        "reference_facts": {k: v for k, v in row.items() if k not in {"model", "aliases"}},
                    }
                    candidate = candidates.get(model)
                    if candidate and vendor in {"Schneider Electric", "Haiwell"}:
                        source = candidate_data["sources"][candidate["source"]]
                        card["manufacturer_candidates"] = [
                            {"predicate": field, "value": value, "scope": {"sku": model},
                             "status": "pending_engineering_review", "source": source,
                             "locator": candidate["locator"]}
                            for field, value in candidate["claims"].items()]
                        card["manufacturer_candidate_gaps"] = candidate["unknown"]
                        card["manufacturer_candidate_revision"] = self.manufacturer_candidate_revision
                    self._models[key(model)].append(card)
                    for alias in dict.fromkeys(map(key, aliases)):
                        self._aliases[alias].append(card)
                    if row.get("family"):
                        self._families[key(row["family"])].append(card)
        self.revision = hashlib.sha256(":".join(digests).encode()).hexdigest()
        self.claim_bundle_revision = None
        self._pinned_digests = frozenset()
        if claim_bundle is not None:
            if self._claims:
                raise ValueError("Use either a claim bundle or injected claims, not both")
            self._claims, self.claim_bundle_revision = load_bundle(claim_bundle, self.revision)
            self._pinned_digests = pinned_digests(claim_bundle, self._claims)

    def get_equipment(self, model):
        check(model, TEXT, "model")
        lookup = key(model)
        cards = self._models.get(lookup, [])
        aliases = self._aliases.get(lookup, [])
        candidates = list({c["variant_id"]: c for c in cards + aliases}.values())
        status = ("ambiguous" if len(candidates) > 1 or any(
            c["status"] == "grouped_variant" for c in candidates) else "exact" if cards else
                  "alias" if aliases else "unknown")
        return {"catalog_revision": self.revision, "claim_bundle_revision": self.claim_bundle_revision, "status": status, "reason_code": {"unknown": "unknown_sku", "ambiguous": "ambiguous_sku"}.get(status), "card":
                deepcopy(candidates[0]) if status in ("exact", "alias") else None,
                "candidate_ids": [c["variant_id"] for c in candidates]}

    def search_equipment(self, query):
        result = self.get_equipment(query)
        lookup = key(query)
        if result["status"] != "unknown":
            return {**result, "hints": []}
        by_id = {c["variant_id"]: c for c in self._families.get(lookup, [])}
        for model, cards in self._models.items():
            if len(lookup) >= 3 and model.startswith(lookup):
                by_id.update((c["variant_id"], c) for c in cards)
        hints = [{"model": c["model"], "variant_id": c["variant_id"], "kind": c["kind"],
                  "approved": False} for _, c in sorted(by_id.items())]
        return {**result, "status": "family_hint" if hints else "unknown", "hints": hints[:50]}

    def _is_pinned(self, record):
        return has_provenance(record) and record["artifact_sha256"] in self._pinned_digests

    def _facts(self, context, predicate):
        records = [c for c in self._claims if c["scope"] == context and c["predicate"] == predicate
                   and c["status"] in ("approved", "conflicted") and has_provenance(c)]
        values = {json.dumps(c["value"], sort_keys=True) for c in records}
        blocked = any(c["status"] == "conflicted" for c in records) or len(values) > 1
        return (records[0]["value"] if not blocked and any(map(self._is_pinned, records)) else None), blocked, [
            c["claim_id"] for c in records]

    def _evidence(self, context, predicate):
        # Claims are server-side reviewed records only; the MCP caller supplies no evidence.
        applicable = [c for c in self._claims if c["scope"] == context and c["predicate"] == predicate
                      and c["status"] in ("approved", "conflicted")]
        values = {json.dumps(c["value"], sort_keys=True, allow_nan=False) for c in applicable}
        conflict = len(values) > 1 or any(c["status"] == "conflicted" for c in applicable)
        reviewed = [c for c in applicable if self._is_pinned(c)]
        passed = not conflict and bool(reviewed) and all(c["value"] is True for c in applicable)
        rejected = not conflict and bool(reviewed) and all(c["value"] is False for c in applicable)
        status = "conflict" if conflict else "pass" if passed else "incompatible" if rejected else "unknown"
        reason = {"conflict": "applicable_evidence_conflicts", "pass": "reviewed_scope_match",
                  "incompatible": "reviewed_constraint_failed", "unknown": "critical_evidence_not_established"}[status]
        return {"check": predicate, "status": status, "reason": reason,
                "basis": "reviewed_claim", "claim_ids": [c["claim_id"] for c in applicable],
                "evidence": deepcopy([{k: c.get(k) for k in ("claim_id", "artifact", "locator",
                    "publisher", "reviewer", "trust", "status", "value", "artifact_sha256", "document_revision")} for c in applicable])}

    def validate_configuration(self, configuration):
        check(configuration, CONFIGURATION, "configuration")
        cfg = configuration
        controller, modules = cfg["controller"], cfg["modules"]
        ids = Counter(key(x["instance_id"]) for x in [controller, *modules])
        slots = Counter(x["slot"] for x in modules)
        results = []
        facts = {}
        fact_conflicts = []
        for position, item in enumerate([controller, *modules]):
            lookup = self.get_equipment(item["model"])
            card = lookup["card"]
            checks = []

            def incompatible(name, reason):
                checks.append({"check": name, "status": "incompatible", "reason": reason, "claim_ids": []})

            if ids[key(item["instance_id"])] > 1:
                incompatible("identity", "duplicate_instance_id")
            if position and slots[item["slot"]] > 1:
                incompatible("slot", "duplicate_module_slot")
            if not card:
                checks.append({"check": "identity", "status": "unknown", "reason": lookup["reason_code"],
                               "claim_ids": []})
            elif card["kind"] != ("module" if position else "plc"):
                incompatible("component_kind", "wrong_component_kind")
            elif not position and card["environment"] != cfg["environment"]:
                incompatible("environment", "controller_environment_mismatch")
            if not position and cfg["environment"] == "Haiwell Happy" and cfg["language"] == "ST":
                incompatible("language", "haiwell_happy_ld_only")
            context = {"configuration": cfg, "instance_id": item["instance_id"],
                       "catalog_revision": self.revision}
            fact, conflict, claim_ids = self._facts(context, "physical_facts")
            if fact is not None:
                from contract import FACTS
                check(fact, FACTS, "physical_facts")
                facts[item["instance_id"]] = fact
            if conflict:
                fact_conflicts.append({"check": f"{item['instance_id']}.physical_facts", "status": "conflict",
                                       "reason": "applicable_evidence_conflicts", "claim_ids": claim_ids})
            if "requirements" in cfg:
                if not {"hardware_revision", "firmware"} <= item.keys():
                    checks.append({"check": "exact_device_revision", "status": "unknown",
                                   "reason": "hardware_revision_and_firmware_required", "claim_ids": []})
                for constraint in COVERAGE:
                    decision, disputed, sources = self._facts(context, constraint)
                    if decision is not None:
                        check(decision, NOT_APPLICABLE, constraint)
                    checks.append({"check": constraint, "basis": "reviewed_applicability",
                                   "status": "conflict" if disputed else "pass" if decision else "unknown",
                                   "reason": "applicable_evidence_conflicts" if disputed else
                                   "reviewed_not_applicable" if decision else "constraint_not_established",
                                   "claim_ids": sources, "decision": decision})
            if "requirements" not in cfg:
                checks.extend(self._evidence(context, field) for field in CRITICAL)
            statuses = {c["status"] for c in checks}
            status = ("incompatible" if statuses.intersection({"conflict", "incompatible"}) else
                      "needs_evidence" if "unknown" in statuses else "compatible")
            results.append({**item, "status": status if "requirements" in cfg or status == "incompatible" else "needs_evidence", "catalog_match": lookup["status"],
                            "variant_id": card["variant_id"] if card else None, "card": card, "checks": checks})
        inventory, disputed, sources = None, False, []
        # Only a separately provisioned operator snapshot can attest to project scope or zero I/O.
        if self.claim_bundle_revision is not None and all(field in cfg for field in IO_SCOPE_FIELDS):
            inventory, disputed, sources = self._facts({field: cfg[field] for field in IO_SCOPE_FIELDS}, "io_inventory")
        if inventory is not None:
            check(inventory, IO_INVENTORY, "io_inventory")
        completeness, io_status, reason = io_completeness(cfg, inventory)
        io_check = {"check": "io_completeness", "status": "conflict" if disputed else io_status,
                    "reason": "applicable_evidence_conflicts" if disputed else reason,
                    "basis": "reviewed_inventory_reconciliation", "claim_ids": sources}
        physical_checks = [io_check, *fact_conflicts] + [{"check": field, "status": state,
                            "reason": "computed_physical_check", "basis": "computed", "claim_ids": []}
                           for field, state in evaluate(cfg, facts)]
        statuses = {x["status"] for x in results} | {c["status"] for c in physical_checks}
        if "conflict" in statuses:
            statuses.add("incompatible")
        if "unknown" in statuses:
            statuses.add("needs_evidence")
        status = ("incompatible" if "incompatible" in statuses else
                  "needs_evidence" if "needs_evidence" in statuses else "compatible")
        evidence_digests = []
        if status == "compatible":
            instances = {item["instance_id"] for item in [controller, *modules]}
            scope = {field: cfg[field] for field in IO_SCOPE_FIELDS}
            evidence_digests = sorted({c["artifact_sha256"] for c in self._claims
                if c["status"] == "approved" and self._is_pinned(c) and (
                    c["predicate"] == "io_inventory" and c["scope"] == scope or
                    c["predicate"] in (*COVERAGE, "physical_facts") and c["scope"].get("configuration") == cfg
                    and c["scope"].get("instance_id") in instances and c["scope"].get("catalog_revision") == self.revision)})
        return {"catalog_revision": self.revision, "claim_bundle_revision": self.claim_bundle_revision, "line_id": cfg["line_id"],
                "cabinet_id": cfg["cabinet_id"], "unit_id": cfg.get("unit_id"), "spec_revision": cfg.get("spec_revision"),
                "environment": cfg["environment"],
                "language": cfg["language"], "status": status,
                "approved": status == "compatible", "primary_artifact_sha256": evidence_digests, "io_completeness": completeness, "physical_checks": physical_checks, "controller": results[0], "modules": results[1:],
                "replacement_recommendations": []}

    def compare_substitution(self, configuration, instance_id, candidate_model,
                             candidate_hardware_revision=None, candidate_firmware=None):
        check(instance_id, TEXT, "instance_id")
        check(candidate_model, TEXT, "candidate_model")
        original = self.validate_configuration(configuration)
        targets = [m for m in original["modules"] if m["instance_id"] == instance_id]
        proposed = None
        gaps = []
        comparison_checks = []
        if len(targets) != 1:
            gaps.append("unique_target_module_required")
        elif candidate_hardware_revision is None or candidate_firmware is None:
            gaps.append("exact_candidate_revision_and_firmware_required")
        else:
            check(candidate_hardware_revision, TEXT, "candidate_hardware_revision")
            check(candidate_firmware, TEXT, "candidate_firmware")
            draft = deepcopy(configuration)
            for module in draft["modules"]:
                if module["instance_id"] == instance_id:
                    module.update(model=candidate_model, hardware_revision=candidate_hardware_revision,
                                  firmware=candidate_firmware)
            proposed = self.validate_configuration(draft)
            context = {"configuration": draft, "original_configuration": configuration,
                       "instance_id": instance_id, "catalog_revision": self.revision}
            comparison_checks = [self._evidence(context, predicate)
                                 for predicate in ("channel_requirements_and_reserve", "wiring_and_address_mapping")]
            gaps.extend(check["check"] for check in comparison_checks if check["status"] != "pass")
            if not configuration.get("requirements"):
                gaps.append("physical_requirements")
            for label, review in (("original", original), ("proposed", proposed)):
                gaps.extend(f"{label}.{c['check']}" for c in review["physical_checks"] if c["status"] != "pass")
                for item in [review["controller"], *review["modules"]]:
                    gaps.extend(f"{label}.{item['instance_id']}.{c['check']}" for c in item["checks"]
                                if c["status"] != "pass")
        eligible = proposed is not None and original["approved"] and proposed["approved"] and not gaps
        cost_status = "unknown"
        cost = None
        if eligible:
            quote, _, _ = self._facts(context, "substitution_cost")
            if quote:
                from datetime import datetime
                before, after = quote["original"], quote["proposed"]
                try:
                    stamp = datetime.fromisoformat(before["timestamp"])
                    comparable = (before["currency"] == after["currency"] and
                                  before["timestamp"] == after["timestamp"] and stamp.utcoffset() is not None)
                except ValueError:
                    comparable = False
                if comparable:
                    cost_status = "comparable"
                    cost = {"currency": before["currency"], "timestamp": before["timestamp"],
                            "delta_minor": before["total_minor"] - after["total_minor"]}
        return {"catalog_revision": self.revision, "claim_bundle_revision": self.claim_bundle_revision, "instance_id": instance_id,
                "candidate": self.get_equipment(candidate_model),
                "candidate_hardware_revision": candidate_hardware_revision, "candidate_firmware": candidate_firmware, "original_review": original,
                "proposed_review": proposed, "eligible": eligible,
                "status": "eligible" if eligible else "blocked", "comparison_checks": comparison_checks,
                "evidence_gaps": gaps, "cost_status": cost_status, "cost_comparison": cost, "savings_claim": None}
