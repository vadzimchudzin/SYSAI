"""Package-time equipment checks exercise the real local MCP with synthetic fixtures."""
import copy
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

SEEDS = Path(__file__).resolve().parents[1] / "hub" / "seed"
with patch.object(sys, "path", [str(SEEDS / "plc-kit"), *sys.path]):
    import plcequipmentgate as bridge


def write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def case(tmp_path, monkeypatch):
    project = tmp_path / "project"
    tool_catalog = SEEDS / "plc-kit" / "catalog"
    sha = lambda raw: hashlib.sha256(raw).hexdigest()
    catalog_revision = sha(":".join(sha((tool_catalog / f).read_bytes()) for f in (
        "plc_haiwell.json", "plc_schneider.json")).encode("ascii"))
    bundle = tmp_path / "operator" / "reviewed.json"
    monkeypatch.setenv(bridge.BUNDLE_ENV, str(bundle))
    claims = []
    units = {}
    for unit, cabinet, zero in (("PLC1", "C1", False), ("PLC2", "C2", True)):
        spec_rel = f"_work/spec/{unit}.spec.json"
        spec_doc = dict(project=dict(controller="TM241C24R" + (" + TM3DI16" if not zero else "")),
                        signals=[] if zero else [dict(id="start", dir="in", channel="Module_1.I0")])
        revision = write_json(project / spec_rel, spec_doc)
        group = dict(group_id="inputs", signal="DI", output_type="none", polarity="sink",
                     voltage_mv=24000, connector="X")
        segment = dict(segment="local", interface="TM3", max_modules=1)
        placements = [dict(instance_id="cpu", segment="local", groups=[], safety_class="standard")]
        modules = []
        points = []
        reserves = []
        if not zero:
            modules.append(dict(instance_id="input", slot=1, model="TM3DI16", hardware_revision="R1", firmware="F1"))
            points.append(dict(group, point_id="start", instance_id="input", terminal="X00", state="active",
                               channel="Module_1.I0", direction="in"))
            reserves.append(dict(instance_id="input", group_id="inputs", reserve=1))
            placements.append(dict(instance_id="input", segment="local", safety_class="standard", groups=[
                dict(group, terminals=["X00"], active=1, reserve=1)]))
        scope = dict(unit_id=unit, line_id="L1", cabinet_id=cabinet, spec_revision=revision)
        cfg = dict(scope, environment="Machine Expert", language="ST", modules=modules, io_points=points,
                   controller=dict(instance_id="cpu", model="TM241C24R", hardware_revision="R1", firmware="F1"),
                   requirements=dict(placements=placements, rails=[dict(rail="24V", ma=500)], segments=[segment]))
        source = project / "_work" / "equipment" / f"{unit}.equipment.json"
        write_json(source, dict(version=1, configuration=cfg))
        units[unit] = (dict(scope, spec_file=spec_rel, environment="machine_expert", language="st",
                            ordered_models=[row["model"].lower() for row in [cfg["controller"], *modules]]), source, cfg)

        def add(predicate, value, claim_scope):
            raw = (f"Synthetic reviewed primary artifact: {unit} {predicate}").encode()
            digest = sha(raw)
            store = bundle.with_name(bundle.name + ".artifacts")
            store.mkdir(parents=True, exist_ok=True)
            (store / digest).write_bytes(raw)
            claims.append(dict(claim_id=f"c-{len(claims)}", predicate=predicate, status="approved", value=value,
                               scope=claim_scope, artifact="fixture:primary", artifact_sha256=digest,
                               locator="sheet 1", reviewer="fixture review", publisher="fixture publisher",
                               document_revision="R1", trust="reviewed_primary"))

        add("io_inventory", dict(points=points, reserves=reserves), scope)
        for device in [cfg["controller"], *modules]:
            instance = device["instance_id"]
            claim_scope = dict(configuration=cfg, instance_id=instance, catalog_revision=catalog_revision)
            module = instance != "cpu"
            add("physical_facts", dict(groups=[dict(group, terminals=["X00", "X01"], capacity=2)] if module else [],
                draw=[dict(rail="24V", ma=100)], bus_interfaces=["TM3"], segments=[] if module else [segment],
                safety_class="standard"), claim_scope)
            for field in ("load_limits", "common_and_isolation", "timing", "environment", "functional_safety"):
                add(field, dict(decision="not_applicable", rationale="Synthetic fixture only"), claim_scope)
    snapshot = dict(version=1, catalog_revision=catalog_revision, claims=claims)
    write_json(bundle, snapshot)
    return project, bundle, snapshot, units


def test_bridge_binds_fresh_real_mcp_results_for_each_unit(case):
    project, bundle, snapshot, units = case
    one = bridge._review(project, **units["PLC1"][0])
    two = bridge._review(project, **units["PLC2"][0])
    assert one["approved"] is True and one["status"] == "compatible" and one["io_completeness"] == "verified_nonempty"
    assert two["approved"] is True and two["status"] == "compatible" and two["io_completeness"] == "verified_empty"
    assert one["binding"]["sha256"] != two["binding"]["sha256"]
    assert one["binding"]["catalog_revision"] == snapshot["catalog_revision"]
    assert one["binding"]["claim_bundle_revision"] == hashlib.sha256(bundle.read_bytes()).hexdigest()
    assert one["binding"]["spec_revision"] == units["PLC1"][0]["spec_revision"]
    assert one == bridge._review(project, **units["PLC1"][0])


def test_bridge_fails_closed_without_operator_inputs_tool_or_review(case, monkeypatch):
    project, bundle, snapshot, units = case
    args, source, _ = units["PLC1"]
    with monkeypatch.context() as patcher:
        patcher.delenv(bridge.BUNDLE_ENV)
        assert bridge._review(project, **args)["reason"] == "operator_claim_bundle_required"
        patcher.setenv(bridge.BUNDLE_ENV, str(project / "untrusted.json"))
        assert bridge._review(project, **args)["reason"] == "operator_claim_bundle_inside_project"
        patcher.setenv(bridge.BUNDLE_ENV, str(bundle))
        patcher.setattr(bridge, "_equipment_server", lambda: None)
        assert bridge._review(project, **args)["reason"] == "equipment_mcp_unavailable"
    original = bundle.read_bytes()
    bundle.write_text("not JSON")
    assert bridge._review(project, **args)["reason"] == "equipment_mcp_failed"
    bundle.unlink()
    assert bridge._review(project, **args)["reason"] == "operator_claim_bundle_unavailable"
    bundle.write_bytes(original)
    source.unlink()
    blocked = bridge._review(project, **args)
    assert blocked["approved"] is False and blocked["reason"] == "equipment_input_missing"


def test_bridge_rejects_stale_spec_cross_unit_bom_and_point_drift(case):
    project, _, _, units = case
    args, source, cfg = units["PLC1"]
    for field, value, reason in (
        ("line_id", "L2", "equipment_input_scope_mismatch"),
        ("cabinet_id", "C2", "equipment_input_scope_mismatch"),
        ("language", "ld", "equipment_input_scope_mismatch"),
        ("environment", "haiwell_happy", "equipment_input_scope_mismatch"),
        ("ordered_models", ["tm241c24r", "tm3di32k"], "specification_bom_mismatch"),
        ("spec_revision", "a" * 64, "specification_revision_mismatch"),
        ("spec_file", "../operator/reviewed.json", "project_input_outside_project"),
    ):
        blocked = bridge._review(project, **dict(args, **{field: value}))
        assert not blocked["approved"] and blocked["binding"] is None and blocked["reason"] == reason
    forged = copy.deepcopy(cfg)
    forged.update(approved=True)
    write_json(source, dict(version=1, configuration=forged))
    assert bridge._review(project, **args)["reason"] == "equipment_configuration_rejected"
    write_json(source, dict(version=1, configuration=dict(cfg, io_points=[])))
    assert bridge._review(project, **args)["reason"] == "equipment_spec_point_ids_mismatch"
    write_json(source, dict(version=1, configuration=units["PLC2"][2]))
    assert bridge._review(project, **args)["reason"] == "equipment_input_scope_mismatch"


def test_bridge_returns_blocking_incompatible_for_current_review(case):
    project, bundle, snapshot, units = case
    args = units["PLC1"][0]
    for claim in snapshot["claims"]:
        if claim["predicate"] == "physical_facts" and claim["scope"]["instance_id"] == "input":
            claim["value"]["groups"][0]["polarity"] = "source"
    revision = write_json(bundle, snapshot)
    bad = bridge._review(project, **args)
    assert bad["approved"] is False and bad["status"] == "incompatible"
    assert bad["binding"]["claim_bundle_revision"] == revision
    assert bridge._review(project, **units["PLC2"][0])["approved"] is True


def test_public_gate_binds_opaque_stage_context_and_rechecks(case):
    project, _, _, units = case
    args, source, cfg = units["PLC1"]
    controller = "TM241C24R + TM3DI16"
    binding = dict(version=2, unit="PLC1", controller=controller, ide="machine_expert", language="st",
                   spec_file=args["spec_file"], spec_sha256=args["spec_revision"], build_sha256="a" * 64)
    unit = dict(id="PLC1", controller=controller, line_id="L1", cabinet_id="C1", language="st",
                spec_revision=args["spec_revision"])
    approved = bridge.review(project, binding=binding, unit=unit)
    assert approved["approved"] and approved["status"] == "compatible"
    assert all(len(approved[k]) == 64 for k in ("configuration_sha256", "catalog_revision", "claim_bundle_revision",
                                               "binding_sha256", "engineering_input_sha256"))
    changed = bridge.review(project, binding=dict(binding, build_sha256="b" * 64), unit=unit)
    assert changed["approved"] and changed["binding_sha256"] != approved["binding_sha256"]
    for subset in ({"id": "PLC2"}, {"spec_revision": "a" * 64}, {"language": "ld"},
                   {"controller": "TM241C24R"}, {"line_id": "L2"}):
        assert not bridge.review(project, binding=binding, unit=dict(unit, **subset))["approved"]
    stale = copy.deepcopy(cfg)
    stale["modules"][0]["firmware"] = "F2"
    write_json(source, dict(version=1, configuration=stale))
    assert not bridge.review(project, binding=binding, unit=unit)["approved"]


@pytest.mark.parametrize('changes,reason', [
    (dict(dir='out'), 'equipment_spec_direction_mismatch'),
    (dict(channel='Module_1.I1'), 'equipment_spec_channel_mismatch'),
])
def test_refreshed_spec_does_not_reassign_reviewed_physical_point(case, changes, reason):
    project, bundle, snapshot, units = case
    args, source, cfg = units['PLC1']
    spec = project / args['spec_file']
    document = json.loads(spec.read_bytes())
    document['signals'][0].update(changes)
    revision = write_json(spec, document)
    args['spec_revision'] = cfg['spec_revision'] = revision
    write_json(source, dict(version=1, configuration=cfg))
    for claim in snapshot['claims']:
        scope = claim['scope']
        if scope.get('unit_id') == 'PLC1':
            scope['spec_revision'] = revision
    write_json(bundle, snapshot)
    verdict = bridge._review(project, **args)
    assert verdict['approved'] is False and verdict['reason'] == reason


@pytest.mark.parametrize('tamper', ['remove', 'replace'])
def test_primary_evidence_disappearing_after_real_mcp_review_blocks(case, monkeypatch, tamper):
    project, bundle, snapshot, units = case
    real_review = bridge._review_bom
    digest = snapshot['claims'][0]['artifact_sha256']
    artifact = bundle.with_name(bundle.name + '.artifacts') / digest

    def changed(*args):
        actual = real_review(*args)
        assert actual['approved'] is True
        if tamper == 'remove':
            artifact.unlink()
        else:
            artifact.write_bytes(b'Not the verified primary bytes')
        return actual

    monkeypatch.setattr(bridge, '_review_bom', changed)
    verdict = bridge._review(project, **units['PLC1'][0])
    assert verdict['approved'] is False and verdict['reason'] == 'equipment_primary_artifact_changed'


def test_caller_cannot_remap_channel_without_independent_inventory(case):
    project, bundle, snapshot, units = case
    args, source, old_cfg = units['PLC1']
    spec = project / args['spec_file']
    document = json.loads(spec.read_bytes())
    document['signals'][0]['channel'] = 'Module_1.I1'
    revision = write_json(spec, document)
    cfg = copy.deepcopy(old_cfg)
    cfg['spec_revision'] = args['spec_revision'] = revision
    cfg['io_points'][0]['channel'] = 'Module_1.I1'
    write_json(source, dict(version=1, configuration=cfg))
    for claim in snapshot['claims']:
        scope = claim['scope']
        if scope.get('unit_id') == 'PLC1':
            scope['spec_revision'] = revision
        if scope.get('configuration') == old_cfg:
            scope['configuration'] = cfg
    write_json(bundle, snapshot)
    outcome = bridge._review(project, **args)
    assert outcome['approved'] is False
    assert outcome['status'] == 'incompatible'
    assert outcome['io_completeness'] == 'unknown'


@pytest.mark.parametrize("changed", ["early_input", "bundle", "primary", "catalog", "binding_row"])
def test_final_equipment_snapshot_rejects_drift_without_mcp(case, monkeypatch, changed):
    project, bundle, snapshot, units = case
    reviews = []
    for uid, (args, _, _) in units.items():
        controller = " + ".join(args["ordered_models"])
        binding = dict(version=2, unit=uid, controller=controller, ide=args["environment"],
                       language=args["language"], spec_file=args["spec_file"], spec_sha256=args["spec_revision"])
        unit = dict(id=uid, controller=controller, line_id=args["line_id"], cabinet_id=args["cabinet_id"])
        result = bridge.review(project, binding=binding, unit=unit)
        assert result["approved"]
        reviews.append(dict(unit=uid, status=result["status"], approved=True,
                            **{k: result[k] for k in bridge._SNAPSHOT_DIGESTS}))

    def unexpected_mcp(*args, **kwargs):
        pytest.fail("Final snapshot must not invoke MCP")

    monkeypatch.setattr(bridge, "_review_bom", unexpected_mcp)
    assert bridge.verify_snapshot(project, reviews=reviews)
    if changed == "early_input":
        source = units["PLC1"][1]
        source.write_bytes(source.read_bytes() + b"\n")
    elif changed == "bundle":
        bundle.write_bytes(bundle.read_bytes() + b"\n")
    elif changed == "primary":
        pin = snapshot["claims"][0]["artifact_sha256"]
        (bundle.with_name(bundle.name + ".artifacts") / pin).unlink()
    elif changed == "catalog":
        real_read = bridge._read
        def changed_read(path, reason):
            return real_read(path, reason) + (b"\n" if path.name == "plc_schneider.json" else b"")
        monkeypatch.setattr(bridge, "_read", changed_read)
    else:
        reviews[1]["unit"] = reviews[0]["unit"]
    assert not bridge.verify_snapshot(project, reviews=reviews)
