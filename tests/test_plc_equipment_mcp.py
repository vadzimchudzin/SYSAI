"""Local equipment MCP contract tests, including stdio process discovery."""
import copy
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
            cfg["controller"]["model"] = "SBCPU"
            cfg["modules"] = [{"model": "SB32", "instance_id": "io", "slot": 1}]
            terminals = [f"T{i}" for i in range(12)]
            group = dict(group_id="G", signal="DO", output_type="transistor", polarity="sink",
                         voltage_mv=24000, connector="C", terminals=terminals)
            segment = dict(segment="local", interface="synthetic-bus", max_modules=2)
            cfg["requirements"] = dict(placements=[
                dict(instance_id="cpu", segment="local", groups=[], safety_class="standard"),
                dict(instance_id="io", segment="local", groups=[dict(group, active=12, reserve=4)],
                     safety_class="standard")], rails=[dict(rail="24V", ma=500)], segments=[segment])
            draft = copy.deepcopy(cfg)
            draft["modules"][0]["model"] = "SB16"
            revision = EquipmentCatalog(root).revision
            claims = []
            for config, count in ((cfg, 32), (draft, 16)):
                for instance in ("cpu", "io"):
                    fact = dict(groups=[] if instance == "cpu" else [dict(group, capacity=count)],
                                draw=[dict(rail="24V", ma=100)], bus_interfaces=["synthetic-bus"],
                                segments=[segment] if instance == "cpu" else [], safety_class="standard")
                    claims.append(dict(claim_id=str(len(claims)), predicate="physical_facts", status="approved",
                        value=fact, scope=dict(configuration=config, instance_id=instance, catalog_revision=revision)))
            for claim in list(claims):
                for constraint in ("load_limits", "common_and_isolation", "timing", "environment", "functional_safety"):
                    claims.append(dict(claim, claim_id=str(len(claims)), predicate=constraint,
                                       value=dict(decision="not_applicable", rationale="Synthetic test only")))
            before = copy.deepcopy(cfg)
            result = EquipmentCatalog(root, claims=claims).compare_substitution(cfg, "io", "SB16")
            self.assertTrue(result["eligible"])
            self.assertEqual(result["cost_status"], "unknown")
            self.assertIsNone(result["savings_claim"])
            self.assertEqual(cfg, before)
            for i, missing in enumerate(claims):
                result = EquipmentCatalog(root, claims=claims[:i] + claims[i + 1:]).compare_substitution(cfg, "io", "SB16")
                self.assertFalse(result["eligible"], missing)

            negatives = {
                "capacity": lambda f: f["groups"][0].update(capacity=15),
                "voltage": lambda f: f["groups"][0].update(voltage_mv=12000),
                "polarity": lambda f: f["groups"][0].update(polarity="source"),
                "technology": lambda f: f["groups"][0].update(output_type="relay"),
                "connector": lambda f: f["groups"][0].update(connector="other"),
                "map": lambda f: f["groups"][0]["terminals"].pop(),
                "bus": lambda f: f.update(bus_interfaces=["other"]),
                "power": lambda f: f["draw"][0].update(ma=401),
                "safety": lambda f: f.update(safety_class="other"),
            }
            for label, change in negatives.items():
                revised = copy.deepcopy(claims)
                change(revised[3]["value"])
                outcome = EquipmentCatalog(root, claims=revised).compare_substitution(cfg, "io", "SB16")
                self.assertFalse(outcome["eligible"], label)
                self.assertEqual(outcome["proposed_review"]["status"], "incompatible", label)
            revised = copy.deepcopy(claims)
            revised[2]["value"]["segments"][0]["max_modules"] = 0
            self.assertFalse(EquipmentCatalog(root, claims=revised).compare_substitution(cfg, "io", "SB16")["eligible"])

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
        self.assertTrue(all(c["basis"] == "reviewed_claim" for c in review["controller"]["checks"]))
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
