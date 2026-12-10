"""Local equipment MCP contract tests, including stdio process discovery."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

SEED = Path(__file__).resolve().parents[1] / "hub" / "seed" / "plc-equipment"
with patch.object(sys, "path", [str(SEED), *sys.path]):
    from equipment import EquipmentCatalog


def configuration():
    return {"line_id": "L1", "cabinet_id": "C1", "environment": "Machine Expert", "language": "ST",
            "controller": {"model": "TM241C24R", "instance_id": "cpu"},
            "modules": [{"model": "TM3DI32K", "instance_id": "m1", "slot": 1},
                        {"model": "TM3DI32K", "instance_id": "m2", "slot": 2}]}


def pin_artifact(bundle, raw):
    store = bundle.with_name(bundle.name + ".artifacts")
    store.mkdir(exist_ok=True)
    digest = hashlib.sha256(raw).hexdigest()
    (store / digest).write_bytes(raw)
    return digest


class EquipmentTests(unittest.TestCase):
    def setUp(self):
        self.catalog = EquipmentCatalog()

    def test_identity_and_provenance(self):
        exact = self.catalog.get_equipment(" tm3di32k ")
        self.assertEqual(exact["status"], "exact")
        card = exact["card"]
        alias = self.catalog.get_equipment(f"{card['vendor']} TM3DI32K")
        self.assertEqual(alias["status"], "alias")
        self.assertEqual(alias["card"], card)
        artifact = card["provenance"]
        self.assertEqual(len(artifact["sha256"]), 64)
        self.assertTrue(artifact["locator"].startswith("/modules/"))
        self.assertFalse(card["approved"])
        hints = self.catalog.search_equipment("M241")
        self.assertEqual(hints["status"], "family_hint")
        self.assertIsNone(hints["card"])
        self.assertTrue(hints["hints"] and not any(h["approved"] for h in hints["hints"]))
        for model in ("TM3DI32K-UNKNOWN", "TM3-DI32K", "M241", "cMT3072XH"):
            self.assertEqual(self.catalog.get_equipment(model)["status"], "unknown")

    def test_manufacturer_candidates_are_not_configuration_evidence(self):
        for sku in ("TM241CE40T", "TM3DI32K", "TM3DI16", "T60S0T", "H40DI"):
            card = self.catalog.get_equipment(sku)["card"]
            self.assertTrue(card["manufacturer_candidates"], sku)
            self.assertTrue(card["manufacturer_candidate_gaps"], sku)
            self.assertFalse(card["approved"], sku)
            for claim in card["manufacturer_candidates"]:
                self.assertEqual(claim["status"], "pending_engineering_review")
                self.assertEqual(claim["scope"], {"sku": sku})
                self.assertEqual(len(claim["source"]["sha256"]), 64)
        result = self.catalog.compare_substitution(configuration(), "m1", "TM3DI16")
        self.assertFalse(result["eligible"])

    def test_unknown_vs_known_and_repeated_instances(self):
        cfg = configuration()
        result = self.catalog.validate_configuration(cfg)
        self.assertEqual(result["status"], "needs_evidence")
        self.assertFalse(result["approved"])
        self.assertEqual(result["replacement_recommendations"], [])
        self.assertEqual([(x["instance_id"], x["slot"], x["catalog_match"]) for x in result["modules"]],
                         [("m1", 1, "exact"), ("m2", 2, "exact")])
        for item in [result["controller"], *result["modules"]]:
            self.assertEqual({x["check"] for x in item["checks"] if x["status"] == "unknown"},
                             {"electrical", "bus", "power", "safety"})
        cfg["modules"][1]["model"] = "TM3DI32K-UNKNOWN"
        result = self.catalog.validate_configuration(cfg)
        self.assertEqual(result["modules"][1]["catalog_match"], "unknown")
        self.assertIsNone(result["modules"][1]["variant_id"])
        self.assertEqual(result["modules"][0]["catalog_match"], "exact")

    def test_happy_st_and_duplicate_slot(self):
        cfg = configuration()
        cfg.update(environment="Haiwell Happy", language="ST")
        cfg["controller"]["model"] = "C10S2R"
        cfg["modules"][1]["slot"] = 1
        result = self.catalog.validate_configuration(cfg)
        self.assertEqual(result["status"], "incompatible")
        self.assertIn("haiwell_happy_ld_only", [c["reason"] for c in result["controller"]["checks"]])
        self.assertTrue(all(m["status"] == "incompatible" for m in result["modules"]))
        cfg.update(language="LD", modules=[])
        self.assertEqual(self.catalog.validate_configuration(cfg)["status"], "needs_evidence")

    def test_conflicting_evidence_is_scoped(self):
        cfg = configuration()
        scope = {"configuration": copy.deepcopy(cfg), "catalog_revision": self.catalog.revision,
                 "instance_id": "m1"}
        claims = [dict(scope=scope, claim_id=f"synthetic-{i}", predicate="bus",
                       status=status, value=value) for i, (status, value) in enumerate(
                           [("approved", "A"), ("approved", "B"), ("draft", "C")])]
        catalog = EquipmentCatalog(claims=claims)
        result = catalog.validate_configuration(cfg)
        self.assertEqual(result["status"], "incompatible")
        self.assertEqual(result["modules"][1]["status"], "needs_evidence")
        conflict = next(c for c in result["modules"][0]["checks"] if c["check"] == "bus")
        self.assertEqual(conflict["status"], "conflict")
        self.assertEqual(conflict["claim_ids"], ["synthetic-0", "synthetic-1"])
        cfg["line_id"] = "L2"
        self.assertEqual(catalog.validate_configuration(cfg)["status"], "needs_evidence")

    def test_synthetic_12_plus_4_and_missing_critical_claims(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, vendor, program, prefix in (
                ("plc_haiwell.json", "Synthetic A", "Haiwell Happy", "SA"),
                ("plc_schneider.json", "Synthetic B", "Machine Expert", "SB"),
            ):
                (root / name).write_text(json.dumps(dict(vendor=vendor, program=program,
                    source="Synthetic test data", cpus=[{"model": prefix + "CPU"}],
                    modules=[{"model": prefix + "32", "di": 32}, {"model": prefix + "16", "di": 16}])))
            cfg = configuration()
            cfg["controller"].update(model="SBCPU", hardware_revision="cpu-r", firmware="cpu-f")
            cfg["modules"] = [dict(model="SB32", instance_id="io", slot=1,
                                   hardware_revision="original-r", firmware="original-f")]
            candidate = dict(candidate_hardware_revision="candidate-r", candidate_firmware="candidate-f")
            terminals = [f"T{i}" for i in range(12)]
            group = dict(group_id="G", signal="DO", output_type="transistor", polarity="sink",
                         voltage_mv=24000, connector="C", terminals=terminals)
            segment = dict(segment="local", interface="synthetic-bus", max_modules=2)
            cfg["requirements"] = dict(placements=[
                dict(instance_id="cpu", segment="local", groups=[], safety_class="standard"),
                dict(instance_id="io", segment="local", groups=[dict(group, active=12, reserve=4)],
                     safety_class="standard")], rails=[dict(rail="24V", ma=500)], segments=[segment])
            point_attributes = {k: v for k, v in group.items() if k != "terminals"}
            cfg.update(unit_id="unit-a", spec_revision="spec-42", io_points=[
                dict(point_attributes, point_id=f"Q{i}", instance_id="io", terminal=t, state="active")
                for i, t in enumerate(terminals)])
            draft = copy.deepcopy(cfg)
            draft["modules"][0].update(model="SB16", hardware_revision="candidate-r", firmware="candidate-f")
            revision = EquipmentCatalog(root).revision
            claims = []
            bundle = root / "reviewed.json"
            raw = b"Synthetic independently reviewed artifact bytes"
            digest = pin_artifact(bundle, raw)
            provenance = dict(artifact="fixture:independent-reviewed-source", artifact_sha256=digest,
                              locator="sheet 1", publisher="Fixture publisher", reviewer="Fixture reviewer",
                              document_revision="1", trust="reviewed_primary")

            def add(predicate, value, scope):
                claims.append(dict(provenance, claim_id=f"claim-{len(claims)}", predicate=predicate,
                                   status="approved", value=copy.deepcopy(value), scope=copy.deepcopy(scope)))

            def catalog(records):
                bundle.write_text(json.dumps(dict(version=1, catalog_revision=revision, claims=records)))
                return EquipmentCatalog(root, claim_bundle=bundle)

            def compare(records, configuration=cfg, **identity):
                return catalog(records).compare_substitution(configuration, "io", "SB16", **(identity or candidate))

            for config, count in ((cfg, 32), (draft, 16)):
                for instance in ("cpu", "io"):
                    fact = dict(groups=[] if instance == "cpu" else [dict(group, capacity=count, terminals=[f"T{i}" for i in range(count)])],
                                draw=[dict(rail="24V", ma=100)], bus_interfaces=["synthetic-bus"],
                                segments=[segment] if instance == "cpu" else [], safety_class="standard")
                    add("physical_facts", fact, dict(configuration=config, instance_id=instance, catalog_revision=revision))
            for claim in list(claims):
                for constraint in ("load_limits", "common_and_isolation", "timing", "environment", "functional_safety"):
                    add(constraint, dict(decision="not_applicable", rationale="Synthetic test only"), claim["scope"])
            inventory_scope = {k: cfg[k] for k in ("unit_id", "line_id", "cabinet_id", "spec_revision")}
            reviewed_points = [dict(point_id=f"Q{i}", instance_id="io", group_id="G", terminal=f"T{i}",
                                    state="active", signal="DO", output_type="transistor", polarity="sink",
                                    voltage_mv=24000, connector="C") for i in range(12)]
            add("io_inventory", dict(points=reviewed_points,
                                     reserves=[dict(instance_id="io", group_id="G", reserve=4)]), inventory_scope)
            inventory_claim = claims[-1]
            comparison_scope = dict(configuration=draft, original_configuration=cfg, instance_id="io", catalog_revision=revision)
            add("channel_requirements_and_reserve", True, comparison_scope)
            add("wiring_and_address_mapping", True, comparison_scope)
            before = copy.deepcopy(cfg)
            result = compare(claims)
            self.assertTrue(result["eligible"])
            self.assertEqual(result["cost_status"], "unknown")
            self.assertIsNone(result["savings_claim"])
            self.assertEqual(cfg, before)
            for i, missing in enumerate(claims):
                missing_result = compare(claims[:i] + claims[i + 1:])
                self.assertFalse(missing_result["eligible"], missing)

            negatives = {
                "capacity": lambda f: f["groups"][0].update(capacity=15),
                "voltage": lambda f: f["groups"][0].update(voltage_mv=12000),
                "polarity": lambda f: f["groups"][0].update(polarity="source"),
                "technology": lambda f: f["groups"][0].update(output_type="relay"),
                "connector": lambda f: f["groups"][0].update(connector="other"),
                "map": lambda f: f["groups"][0]["terminals"].__setitem__(11, "WRONG"),
                "bus": lambda f: f.update(bus_interfaces=["other"]),
                "power": lambda f: f["draw"][0].update(ma=401),
                "safety": lambda f: f.update(safety_class="other"),
            }
            for label, change in negatives.items():
                revised = copy.deepcopy(claims)
                change(revised[3]["value"])
                outcome = compare(revised)
                self.assertFalse(outcome["eligible"], label)
                self.assertEqual(outcome["proposed_review"]["status"], "incompatible", label)
            revised = copy.deepcopy(claims)
            revised[2]["value"]["segments"][0]["max_modules"] = 0
            self.assertFalse(compare(revised)["eligible"])
            self.assertEqual(result["original_review"]["io_completeness"], "verified_nonempty")
            self.assertEqual(result["proposed_review"]["io_completeness"], "verified_nonempty")
            self.assertEqual([c["status"] for c in result["comparison_checks"]], ["pass", "pass"])
            self.assertEqual(result["proposed_review"]["modules"][0]["hardware_revision"], "candidate-r")
            self.assertEqual(result["proposed_review"]["modules"][0]["firmware"], "candidate-f")
            for missing_field in candidate:
                with self.subTest(missing_candidate_field=missing_field):
                    supplied = {k: v for k, v in candidate.items() if k != missing_field}
                    partial = catalog(claims).compare_substitution(cfg, "io", "SB16", **supplied)
                    self.assertIsNone(partial["proposed_review"])
                    self.assertEqual(partial["evidence_gaps"], ["exact_candidate_revision_and_firmware_required"])
            for changed_field in candidate:
                with self.subTest(changed_candidate_field=changed_field):
                    stale = compare(claims, **dict(candidate, **{changed_field: "different"}))
                    self.assertFalse(stale["eligible"])
                    self.assertEqual([c["status"] for c in stale["comparison_checks"]], ["unknown", "unknown"])
            missing_identity = catalog(claims).compare_substitution(cfg, "io", "SB16")
            self.assertFalse(missing_identity["eligible"])
            self.assertIsNone(missing_identity["proposed_review"])
            wrong_identity = compare(claims, candidate_hardware_revision="original-r", candidate_firmware="original-f")
            self.assertFalse(wrong_identity["eligible"])
            self.assertEqual([c["status"] for c in wrong_identity["comparison_checks"]], ["unknown", "unknown"])

            changes = {
                "one missing point": lambda c: c["io_points"].pop(),
                "all points omitted": lambda c: c.pop("io_points"),
                "inactive": lambda c: c["io_points"][0].update(state="inactive"),
                "wrong terminal": lambda c: c["io_points"][0].update(terminal="T99"),
                "wrong polarity": lambda c: c["io_points"][0].update(polarity="source"),
                "wrong type": lambda c: c["io_points"][0].update(output_type="relay"),
                "zero active": lambda c: c["requirements"]["placements"][1]["groups"][0].update(active=0),
                "lower reserve": lambda c: c["requirements"]["placements"][1]["groups"][0].update(reserve=3),
                "stale spec": lambda c: c.update(spec_revision="spec-41"),
            }
            for label, change in changes.items():
                bad = copy.deepcopy(cfg)
                change(bad)
                review = catalog(claims).validate_configuration(bad)
                self.assertFalse(review["approved"], label)
                self.assertEqual(review["io_completeness"], "unknown", label)
                if label not in {"all points omitted", "stale spec"}:
                    self.assertEqual(review["status"], "incompatible", label)
                self.assertFalse(compare(claims, bad)["eligible"], label)

            # A second unit can use the same line, cabinet, spec revision, and instance IDs.
            # It cannot borrow unit A's inventory and can independently prove a real zero-I/O BOM.
            second = copy.deepcopy(cfg)
            second.update(unit_id="unit-b", io_points=[], modules=[])
            second["requirements"]["placements"].pop()
            self.assertEqual(catalog(claims).validate_configuration(second)["io_completeness"], "unknown")
            for claim in list(claims):
                scope = claim["scope"]
                if scope.get("configuration") == cfg and scope.get("instance_id") == "cpu":
                    add(claim["predicate"], claim["value"], dict(scope, configuration=second))
            zero_scope = dict(inventory_scope, unit_id="unit-b")
            no_inventory = catalog(claims).validate_configuration(second)
            self.assertEqual(no_inventory["status"], "needs_evidence")
            self.assertFalse(no_inventory["approved"])
            bare_claim = dict(inventory_claim, scope=zero_scope, value=dict(points=[], reserves=[]))
            untrusted = EquipmentCatalog(root, claims=[*claims, bare_claim]).validate_configuration(second)
            self.assertEqual(untrusted["io_completeness"], "unknown")
            self.assertFalse(untrusted["approved"])
            add("io_inventory", dict(points=[], reserves=[]), zero_scope)
            both = catalog(claims)
            self.assertTrue(both.validate_configuration(second)["approved"])
            self.assertEqual(both.validate_configuration(second)["io_completeness"], "verified_empty")
            self.assertEqual(both.validate_configuration(cfg)["io_completeness"], "verified_nonempty")
            erased = copy.deepcopy(cfg)
            erased["io_points"] = []
            erased["requirements"]["placements"][1]["groups"] = []
            self.assertEqual(both.validate_configuration(erased)["status"], "incompatible")
            reduced = copy.deepcopy(cfg)
            reduced["io_points"].pop()
            reduced_group = reduced["requirements"]["placements"][1]["groups"][0]
            reduced_group["active"] -= 1
            reduced_group["terminals"].pop()
            self.assertEqual(both.validate_configuration(reduced)["status"], "incompatible")

            add("substitution_cost", dict(original=dict(currency="EUR", total_minor=10000, timestamp="2026-01-01T00:00:00Z"),
                                          proposed=dict(currency="EUR", total_minor=7000, timestamp="2026-01-01T00:00:00Z")),
                comparison_scope)
            self.assertEqual(compare(claims)["cost_comparison"]["delta_minor"], 3000)
            unpinned_quote = copy.deepcopy(claims)
            unpinned_quote[-1]["artifact_sha256"] = "b" * 64
            priced = compare(unpinned_quote)
            self.assertTrue(priced["eligible"])
            self.assertEqual(priced["cost_status"], "unknown")
            self.assertIsNone(priced["cost_comparison"])
            self.assertIsNone(compare(claims)["savings_claim"])
            self.assertEqual(compare(claims, erased)["cost_status"], "unknown")

            for wrong_bytes in (None, b"wrong bytes"):
                with self.subTest(wrong_artifact=wrong_bytes):
                    source = bundle.with_name(bundle.name + ".artifacts") / digest
                    if wrong_bytes is None:
                        source.unlink()
                    else:
                        source.write_bytes(wrong_bytes)
                    unpinned = compare(claims)
                    self.assertFalse(unpinned["eligible"])
                    self.assertEqual(unpinned["cost_status"], "unknown")
                    self.assertEqual(unpinned["original_review"]["io_completeness"], "unknown")
                    self.assertEqual(unpinned["original_review"]["status"], "needs_evidence")
                    self.assertTrue(all(c["status"] == "unknown" for c in unpinned["comparison_checks"]))
                    self.assertTrue(all(c["status"] == "unknown" for item in (
                        unpinned["original_review"]["controller"], *unpinned["original_review"]["modules"])
                        for c in item["checks"]))
            pin_artifact(bundle, raw)
            add("io_inventory", dict(points=[], reserves=[]), inventory_scope)
            disputed = catalog(claims).validate_configuration(cfg)
            self.assertEqual(disputed["status"], "incompatible")
            self.assertEqual(disputed["io_completeness"], "unknown")
            self.assertEqual(disputed["physical_checks"][0]["status"], "conflict")
            self.assertTrue(catalog(claims).validate_configuration(second)["approved"])

    def test_four_boolean_claims_cannot_approve_without_requirements(self):
        cfg = configuration()
        claims = [dict(claim_id=f"{item['instance_id']}-{field}", predicate=field, value=True,
                       status="approved", trust="reviewed_primary", artifact="synthetic:manual",
                       locator="section", publisher="Synthetic", reviewer="Fixture reviewer",
                       scope=dict(configuration=cfg, instance_id=item["instance_id"],
                                  catalog_revision=self.catalog.revision))
                  for item in [cfg["controller"], *cfg["modules"]]
                  for field in ("electrical", "bus", "power", "safety")]
        review = EquipmentCatalog(claims=claims).validate_configuration(cfg)
        self.assertFalse(review["approved"])
        self.assertEqual(review["status"], "needs_evidence")
        self.assertEqual(review["controller"]["status"], "needs_evidence")
        self.assertTrue(all(c["basis"] == "reviewed_claim" and c["status"] == "unknown"
                            for c in review["controller"]["checks"]))
        self.assertEqual(review["physical_checks"][0]["status"], "unknown")

    def test_audit_regressions(self):
        self.assertEqual(self.catalog.get_equipment("B20M0R/T")["reason_code"], "ambiguous_sku")
        for model in ("B20M0T", "H40DI-e", "T60S0P-e", "T60SOP-e"):
            self.assertEqual(self.catalog.get_equipment(model)["reason_code"], "unknown_sku")
        cfg = configuration()
        cfg["modules"][0]["quantity"] = 0
        with self.assertRaises(ValueError):
            self.catalog.validate_configuration(cfg)
        cfg["controller"]["model"] = "TM241CE40T"
        cfg["modules"] = [dict(model=model, slot=i, instance_id=f"io{i}") for i, model in
                          enumerate(["TM3DI16"] * 8 + ["TM3XTRA1", "TM3XTRA1", "TM3XREC1"], 1)]
        result = self.catalog.validate_configuration(cfg)
        self.assertFalse(result["approved"])
        self.assertEqual(len(result["modules"]), 11)
        self.assertTrue(all(any(c["check"] == "bus" and c["status"] == "unknown" for c in m["checks"])
                            for m in result["modules"]))

    def test_local_bundle_and_exact_firmware_scope(self):
        from tempfile import TemporaryDirectory

        cfg = configuration()
        for item in [cfg["controller"], *cfg["modules"]]:
            item.update(hardware_revision="synthetic-r1", firmware="synthetic-f1")
        revision = self.catalog.revision
        claim = dict(claim_id="local-1", predicate="electrical", value=True, status="approved",
                     artifact="synthetic:manual", artifact_sha256="a" * 64, locator="p. 1",
                     document_revision="1", reviewer="Reviewer", publisher="Publisher",
                     trust="reviewed_primary", scope=dict(configuration=cfg, instance_id="cpu",
                                                           catalog_revision=revision))
        bundle = dict(version=1, catalog_revision=revision, claims=[claim])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "reviewed.json"
            claim["artifact_sha256"] = pin_artifact(path, b"Synthetic electrical manual")
            path.write_text(json.dumps(bundle))
            catalog = EquipmentCatalog(claim_bundle=path)
            review = catalog.validate_configuration(cfg)
            self.assertEqual(len(review["claim_bundle_revision"]), 64)
            self.assertEqual(review["controller"]["checks"][0]["status"], "pass")
            cfg["controller"]["firmware"] = "changed"
            self.assertEqual(catalog.validate_configuration(cfg)["controller"]["checks"][0]["status"], "unknown")
            bundle["claims"].append(claim)
            path.write_text(json.dumps(bundle))
            with self.assertRaises(ValueError):
                EquipmentCatalog(claim_bundle=path)

    def test_io_inventory_startup_rejects_malformed_or_untrusted_payloads(self):
        from tempfile import TemporaryDirectory

        revision = self.catalog.revision
        record = dict(claim_id="inventory", predicate="io_inventory", status="approved",
                      value=dict(points=[], reserves=[]),
                      scope=dict(unit_id="U1", line_id="L1", cabinet_id="C1", spec_revision="r2"),
                      artifact="fixture:drawings", artifact_sha256="a" * 64, locator="sheet 2",
                      publisher="Fixture publisher", reviewer="Fixture reviewer",
                      document_revision="r2", trust="reviewed_primary")
        invalid = {
            "missing reserves": lambda r: r["value"].pop("reserves"),
            "non-array points": lambda r: r["value"].update(points=None),
            "incomplete point": lambda r: r["value"].update(points=[dict(point_id="I1")]),
            "negative reserve": lambda r: r["value"].update(reserves=[dict(instance_id="cpu", group_id="G", reserve=-1)]),
            "partial unit scope": lambda r: r["scope"].pop("unit_id"),
            "BOM copied into scope": lambda r: r["scope"].update(configuration=configuration()),
            "unreviewed issuer": lambda r: r.update(trust="unreviewed"),
            "invalid digest": lambda r: r.update(artifact_sha256="z" * 64),
            "missing reviewer": lambda r: r.update(reviewer="  "),
        }
        with TemporaryDirectory() as directory:
            bundle = Path(directory) / "bundle.json"
            snapshot = dict(version=1, catalog_revision=revision, claims=[record])
            for label, mutate in invalid.items():
                with self.subTest(label=label):
                    broken = copy.deepcopy(snapshot)
                    mutate(broken["claims"][0])
                    bundle.write_text(json.dumps(broken))
                    with self.assertRaises(ValueError):
                        EquipmentCatalog(claim_bundle=bundle)
            bundle.write_text(json.dumps(snapshot).replace('"unit_id": "U1"', '"unit_id": "U0", "unit_id": "U1"'))
            result = subprocess.run([sys.executable, str(SEED / "server.py"), "--claim-bundle", str(bundle)],
                                    input="", text=True, capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertIn("Duplicate JSON member: unit_id", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_io_inventory_status_scope_and_argument_boundary(self):
        from tempfile import TemporaryDirectory

        # Empty actual mappings must not become verified from draft, superseded, or foreign evidence.
        cfg = configuration()
        cfg.update(unit_id="U1", spec_revision="r2", io_points=[],
                   requirements=dict(placements=[], rails=[], segments=[]))
        cfg["modules"] = []
        cfg["requirements"]["placements"] = [dict(instance_id="cpu", segment="S", groups=[], safety_class="standard")]
        scope = {k: cfg[k] for k in ("unit_id", "line_id", "cabinet_id", "spec_revision")}
        provenance = dict(claim_id="inventory", predicate="io_inventory", status="approved",
                          value=dict(points=[], reserves=[]), scope=scope, artifact="fixture:drawings",
                          artifact_sha256="a" * 64, locator="sheet 2", publisher="Fixture publisher",
                          reviewer="Fixture reviewer", document_revision="r2", trust="reviewed_primary")
        records = [dict(provenance, status=status) for status in ("draft", "superseded", "conflicted")]
        records += [dict(provenance, scope=dict(scope, **{key: "other"})) for key in scope]
        with TemporaryDirectory() as directory:
            bundle = Path(directory) / "bundle.json"
            for record in records:
                with self.subTest(status=record["status"], scope=record["scope"]):
                    record["artifact_sha256"] = pin_artifact(bundle, b"Synthetic independently scoped spec")
                    bundle.write_text(json.dumps(dict(version=1, catalog_revision=self.catalog.revision, claims=[record])))
                    review = EquipmentCatalog(claim_bundle=bundle).validate_configuration(cfg)
                    self.assertFalse(review["approved"])
                    self.assertEqual(review["io_completeness"], "unknown")
                    self.assertEqual(review["physical_checks"][0]["status"],
                                     "conflict" if record["status"] == "conflicted" else "unknown")
            request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "plc_equipment_review_bom", "arguments": {"configuration": dict(cfg, io_inventory=provenance)}}}
            result = subprocess.run([sys.executable, str(SEED / "server.py")], input=json.dumps(request) + "\n",
                                    text=True, capture_output=True, timeout=5, check=True)
            error = json.loads(result.stdout)["result"]
            self.assertTrue(error["isError"])
            self.assertIn("лишние параметры: io_inventory", error["content"][0]["text"])

    def test_stdio_discovery_and_calls(self):
        def request(i, method, **params):
            return {"jsonrpc": "2.0", "id": i, "method": method, "params": params}

        def call(i, name, **arguments):
            return request(i, "tools/call", name=name, arguments=arguments)

        cfg = configuration()
        bad = copy.deepcopy(cfg)
        bad["modules"][0]["slot"] = True
        messages = [request(1, "initialize", protocolVersion="2025-06-18"),
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    request(2, "tools/list"), call(3, "plc_equipment_search", query="TM3"),
                    call(4, "plc_equipment_lookup", model="TM3DI32K"),
                    call(5, "plc_equipment_review_bom", configuration=cfg),
                    call(6, "plc_equipment_review_bom", configuration=bad),
                    call(7, "plc_equipment_review_bom", configuration=cfg, claims=[]),
                    request(8, "ping")]
        proc = subprocess.run([sys.executable, str(SEED / "server.py")], env={}, cwd="/tmp",
                              input="\n".join(map(json.dumps, messages)), text=True,
                              capture_output=True, check=True, timeout=10)
        self.assertEqual(proc.stderr, "")
        replies = {r["id"]: r["result"] for r in map(json.loads, proc.stdout.splitlines())}
        self.assertEqual(list(replies), list(range(1, 9)))
        self.assertEqual(replies[1]["serverInfo"]["name"], "plc-equipment")
        self.assertEqual({t["name"] for t in replies[2]["tools"]},
                         {"plc_equipment_search", "plc_equipment_lookup", "plc_equipment_review_bom",
                          "plc_equipment_compare_substitution"})
        self.assertEqual(replies[3]["structuredContent"]["status"], "family_hint")
        self.assertEqual(replies[4]["structuredContent"]["status"], "exact")
        self.assertEqual(replies[5]["structuredContent"]["status"], "needs_evidence")
        self.assertTrue(replies[6]["isError"])
        self.assertTrue(replies[7]["isError"])
        self.assertEqual(replies[8], {})


if __name__ == "__main__":
    unittest.main()
