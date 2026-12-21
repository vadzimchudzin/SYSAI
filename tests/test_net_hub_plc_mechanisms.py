"""Local Hub-to-agent release checks for the PLC mechanism packages."""
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from app.net import access, hub, hub_bundles
from test_net_sync import core, hubsync, pc  # noqa: F401 — shared connected-agent fixture

TOOL = "plc-mechanisms"
SKILL = "plc-mechanism-engineering"
TOOLS = {f"plc_mechanism_{operation}" for operation in ("search", "detail", "review", "applicability", "observation", "family_list", "style_detail", "style_review", "implementation_plan", "implementation_choices")}
CONTENTS = {
    TOOL: {"implementation_plan.py", "executable_contracts.py", "executable-contracts.schema.json",
           "TOOL.md", "server.py", "contracts.py", "inventory.py", "scheme.py", "scheme-coverage.json", "behavior.py", "catalog.json"},
    SKILL: {"SKILL.md", "references/review.md", "references/implementation.md"},
}


# Keep the expected release layout tied to the advertised tool generation.
if "plc_mechanism_family_list" in TOOLS:
    CONTENTS[TOOL].update({"deep_evidence.py", "deep-evidence.schema.json", "family_library.py"})
elif "plc_mechanism_observation" in TOOLS:
    CONTENTS[TOOL].update({"deep_evidence.py", "deep-evidence.schema.json"})


def test_release_excludes_local_donor_files(tmp_path, monkeypatch):
    for name in CONTENTS:
        seed = tmp_path / name
        shutil.copytree(hub_bundles.ROOT / name, seed)
        (seed / "source-map.json").write_text('{"fixture": "/private/donors/project.project"}')
        (seed / "project.project").write_text("private fixture")
        (seed / "behavior-evidence.json").write_text("private behavior evidence fixture")
        (seed / "implementation-registry.json").write_text("private implementation registry fixture")
    monkeypatch.setattr(hub_bundles, "ROOT", tmp_path)
    for name, expected in CONTENTS.items():
        files = hub.read_zip(hub_bundles.package(name)["blob"])
        assert set(files) == expected
        assert all(b"/private/donors/" not in contents for contents in files.values())


def test_mechanism_hub_install_remove_and_recover(client, pc, monkeypatch, tmp_path):
    page = client.get("/hub").text
    for name, expected in CONTENTS.items():
        url = f"/hub/bundled/{name}"
        assert f"{url}.zip" in page and f"{url}/install" in page
        archive = client.get(f"{url}.zip")
        assert archive.status_code == 200
        assert set(hub.read_zip(archive.content)) == expected
        installed = client.post(url + "/install", follow_redirects=False)
        assert installed.status_code == 303 and "error=" not in installed.headers["location"]
    access.set_agent_access(pc["agent_id"], overrides={"mcp": {"sysai": ["*"], TOOL: sorted(TOOLS)}})

    home, profile = pc["home"], pc["profile"]
    tool_dir = home / "tools" / TOOL
    skill_dir = home / "hub" / SKILL

    def sync():
        return core.sync_once(home, transport=pc["send"])

    def config():
        return yaml.safe_load((profile / "config.yaml").read_text(encoding="utf-8"))

    def verify_install():
        cfg = config()
        assert cfg["mcp_servers"][TOOL]["args"] == ["mcp", TOOL]
        discovered = {doc.parent.name: doc for root in cfg["skills"]["external_dirs"]
                      for doc in Path(root).glob("*/SKILL.md")}
        skill = discovered[SKILL]
        assert skill == skill_dir / "SKILL.md"
        assert hub.parse_skill_md(skill.read_text(encoding="utf-8"))[0]["name"] == SKILL
        assert (skill_dir / "references/review.md").is_file()
        assert (skill_dir / "references/implementation.md").is_file()

        meta, _ = hub.parse_skill_md((tool_dir / "TOOL.md").read_text(encoding="utf-8"))
        spec = hub.tool_spec(meta)
        command, *args = shlex.split(spec["run"])
        assert command == "python"
        pin = {"family": "noria", "variant": "rodina-noria-8", "revision": 1}
        requests = [("initialize", {"protocolVersion": "2025-06-18"}), ("tools/list", {}),
                    ("tools/call", {"name": "plc_mechanism_review", "arguments": pin})]
        result = subprocess.run([sys.executable, "-E", *args], cwd=tool_dir, text=True, check=True,
                                capture_output=True, timeout=10,
                                input="".join(json.dumps(dict(jsonrpc="2.0", id=i, method=method, params=params)) + "\n"
                                              for i, (method, params) in enumerate(requests)))
        hello, listed, review = [json.loads(line)["result"] for line in result.stdout.splitlines()]
        assert hello["serverInfo"] == {"name": TOOL, "version": meta["version"]}
        assert {entry["name"] for entry in listed["tools"]} == set(spec["tools"]) == TOOLS
        payload = review["structuredContent"]
        assert payload["contract_status"] == "observed"
        assert payload["status"] == "needs_clarification" and payload["generation_allowed"] is False
        assert {check["state"] for check in payload["evidence_checks"]} == {"artifact_unavailable"}

    assert not sync()["errors"]
    verify_install()
    evidence_dir = tmp_path / "operator evidence"
    evidence_dir.mkdir()
    native, extract = evidence_dir / "sample.gpc", evidence_dir / "extract.json"
    native.write_bytes(b"synthetic private native bytes")
    literal = ["LD M1", "OUT M2"]
    extract.write_text(json.dumps({"blocks": [{"index": 4, "name": "Route", "networks": [literal]}]}))
    digest = hashlib.sha256(native.read_bytes()).hexdigest()
    inventory = evidence_dir / "inventory.json"
    inventory.write_text(json.dumps(dict(
        schema_version="1.0.0", status="observed_unqualified", gaps=[],
        sources=[dict(sha256=digest, name=native.name, kind="gpc", bytes=native.stat().st_size,
                      paths=[str(native)], coverage={}, extract=dict(path=str(extract),
                      sha256=hashlib.sha256(extract.read_bytes()).hexdigest()))],
        observations=[dict(source_sha256=digest, locator="Block 4 (Route), network 1", category="mnemonic_network",
                           family="noria", literal=literal, status="observed_unqualified")],
        haiwell_candidates=[dict(id="route", family="noria", status="observed_unqualified", observation_indexes=[0])],
    )))
    source_map = evidence_dir / "source-map.json"
    source_map.write_text("{}")
    request = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="plc_mechanism_review",
                   arguments=dict(family="noria", variant="donor-route", revision=1)))

    def run_import():
        return subprocess.run([sys.executable, "-E", "server.py", "--inventory", str(inventory),
                               "--source-map", str(source_map)], cwd=tool_dir, text=True, capture_output=True,
                              timeout=10, input=json.dumps(request) + "\n")

    imported = run_import()
    assert imported.returncode == 0, imported.stderr
    assert str(evidence_dir) not in imported.stdout
    payload = json.loads(imported.stdout)["result"]["structuredContent"]
    observation, = payload["source_observations"]
    assert observation["literal"] == literal
    assert observation["verification"] == "native_and_extract_hashes_and_locator_match"
    assert payload["inventory_sha256"] == hashlib.sha256(inventory.read_bytes()).hexdigest()
    assert not payload["review_verified"] and not payload["generation_allowed"]
    native.write_bytes(b"tampered synthetic native bytes")
    rejected = run_import()
    assert rejected.returncode == 2 and "Stale native source hash" in rejected.stderr
    assert not rejected.stdout

    for name in CONTENTS:
        client.post(f"/hub/{name}/retire")
    removed = sync()
    assert not removed["errors"] and set(removed["hub"]["removed"]) == set(CONTENTS)
    assert TOOL not in config()["mcp_servers"]
    assert not tool_dir.exists() and not skill_dir.exists()

    for name in CONTENTS:
        client.post(f"/hub/{name}/restore")
    original = hubsync._download

    def invalid_archive(client, item):
        if item["name"] == TOOL:
            invalid = b"not a ZIP"

            class BadDownload:
                def get_bytes(self, url):
                    return invalid, {}

            return original(BadDownload(), {**item, "sha256": hashlib.sha256(invalid).hexdigest()})
        return original(client, item)

    with monkeypatch.context() as patch:
        patch.setattr(hubsync, "_download", invalid_archive)
        failed = sync()
        assert failed["hub"]["errors"]
        assert not tool_dir.exists() and TOOL not in config()["mcp_servers"]
        assert (skill_dir / "SKILL.md").is_file()
    assert not sync()["errors"]
    verify_install()


def test_binding_kit_uses_hub_installed_sibling(client, pc, tmp_path):
    kit = "plc-kit"
    review = "plc_mechanism_plan_review"
    save = "plc_mechanism_save_draft"
    for name in (kit, TOOL):
        response = client.post(f"/hub/bundled/{name}/install", follow_redirects=False)
        assert response.status_code == 303 and "error=" not in response.headers["location"]
    access.set_agent_access(pc["agent_id"], overrides={"mcp": {"sysai": ["*"], kit: [review, save, "plc_check"],
                                                             TOOL: sorted(TOOLS)}})
    home = pc["home"]
    report = core.sync_once(home, transport=pc["send"])
    assert not report["errors"], report
    installed = home / "tools" / kit
    meta, _ = hub.parse_skill_md((installed / "TOOL.md").read_text(encoding="utf-8"))
    spec = hub.tool_spec(meta)
    command, *args = shlex.split(spec["run"])
    assert command == "python"
    plan = dict(schema_version=1, project_id="fixture", controllers=[dict(line="L1", cabinet="C1", controller="PLC1")],
                points=[], instances=[dict(id="N1", controller="PLC1", bindings=[],
                contract=dict(family="noria", variant="ordinary", revision=1))], links=[], dependencies=[], resources=[])
    program = tmp_path / "program"
    program.mkdir()
    (program / "IO.st").write_text("VAR_GLOBAL\n Sensor AT %IX1.0 : BOOL;\nEND_VAR\n")

    def call(*requests, env=None):
        proc = subprocess.run([sys.executable, "-E", *args], cwd=installed, text=True, check=True,
                              timeout=15, capture_output=True, env=env,
                              input="".join(json.dumps(dict(jsonrpc="2.0", id=i, method=m, params=p)) + "\n"
                                            for i, (m, p) in enumerate(requests)))
        return [json.loads(line)["result"] for line in proc.stdout.splitlines()]

    def tool_request(name, **arguments):
        return "tools/call", dict(name=name, arguments=arguments)

    output = tmp_path / "binding-draft.json"
    listing, reviewed, saved = call(("tools/list", {}), tool_request(review, plan=plan),
                                   tool_request(save, plan=plan, out_file=str(output)))
    names = {item["name"] for item in listing["tools"]}
    assert {review, save} <= set(spec["tools"]) <= names
    sibling = home / "tools" / TOOL
    rpc = json.dumps(dict(jsonrpc="2.0", id=1, method="tools/list", params={})) + "\n"
    catalog = subprocess.run([sys.executable, "-E", "server.py"], cwd=sibling, input=rpc, text=True,
                             capture_output=True, check=True, timeout=10)
    catalog_tools = {row["name"] for row in json.loads(catalog.stdout)["result"]["tools"]}
    assert catalog_tools == TOOLS and not names.intersection(catalog_tools)
    assert not reviewed.get("isError") and saved["isError"]
    payload = json.loads(reviewed["content"][0]["text"])
    assert payload["instances"][0]["contract_sha256"] and not payload["generation_allowed"]
    assert payload["status"] == "blocked"
    assert any(issue["code"] == "project_evidence_unverified" for issue in payload["issues"])
    assert saved["structuredContent"] == payload and not output.exists()

    inventory = os.environ.get("SYSAI_MECHANISM_INVENTORY_TEST")
    trace = os.environ.get("SYSAI_MECHANISM_SCHEME_TEST")
    if inventory and trace:
        evidence_map = tmp_path / "operator-map.json"
        evidence_map.write_text("{}")
        evidence_env = {**os.environ, "SYSAI_PLC_MECHANISM_PROJECT_ID": plan["project_id"],
                        "SYSAI_PLC_MECHANISM_INVENTORY": inventory, "SYSAI_PLC_MECHANISM_SCHEME_TRACE": trace,
                        "SYSAI_PLC_MECHANISM_SOURCE_MAP": str(evidence_map)}
        search = json.dumps(dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(
            name="plc_mechanism_search", arguments=dict(family="noria", features=[])))) + "\n"
        result = subprocess.run([sys.executable, "-E", "server.py", "--inventory", inventory,
                                 "--scheme-trace", trace, "--source-map", str(evidence_map)], cwd=sibling,
                                input=search, text=True, capture_output=True, check=True, timeout=15)
        candidates = json.loads(result.stdout)["result"]["structuredContent"]["candidates"]
        entry = next(row for row in candidates if row["title"].startswith("Noria_class "))
        behavior = os.environ.get("SYSAI_MECHANISM_BEHAVIOR_TEST")
        if behavior:
            pin = {key: entry[key] for key in ("family", "variant", "revision")}
            request = json.dumps(dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(
                name="plc_mechanism_detail", arguments=pin))) + "\n"
            imported = subprocess.run([sys.executable, "-E", "server.py", "--inventory", inventory,
                                       "--behavior-evidence", behavior], cwd=sibling, input=request, text=True,
                                      capture_output=True, check=True, timeout=15)
            result = json.loads(imported.stdout)["result"]["structuredContent"]
            assert result["behavior_evidence"]["behavior_evidence_sha256"] == hashlib.sha256(
                Path(behavior).read_bytes()).hexdigest()
            assert not result["behavior_evidence"]["complete_behavior_contract"]
            assert not result["generation_allowed"]
        plan["instances"][0]["contract"] = {key: entry[key] for key in ("family", "variant", "revision")}
        result, refusal = call(tool_request(review, plan=plan), tool_request(save, plan=plan, out_file=str(output)),
                               env=evidence_env)
        evidence = result["structuredContent"]
        row, = evidence["instances"]
        assert row["inventory_sha256"] == hashlib.sha256(Path(inventory).read_bytes()).hexdigest()
        assert row["scheme_trace_sha256"] == hashlib.sha256(Path(trace).read_bytes()).hexdigest()
        assert evidence["status"] == "blocked" and not evidence["generation_allowed"]
        for channel in ("I16", "I17"):
            assert any(issue["code"] == "contract_blocker" and channel in issue["message"]
                       for issue in evidence["issues"])
        assert refusal["isError"] and refusal["structuredContent"] == evidence and not output.exists()

    client.post(f"/hub/{TOOL}/retire")
    assert not core.sync_once(home, transport=pc["send"])["errors"]
    assert not (home / "tools" / TOOL).exists()
    legacy, unavailable = call(tool_request("plc_check", path=str(program)), tool_request(review, plan=plan))
    assert not legacy.get("isError") and "mechanism_review" not in json.loads(legacy["content"][0]["text"])
    assert unavailable["isError"] and "Install the trusted plc-mechanisms bundle" in unavailable["content"][0]["text"]


def test_reviewed_plc_bundles_upgrade_installed_tools(client, pc, monkeypatch):
    versions = {"plc-mechanisms": ("1.0.0", "1.1.0"), "plc-kit": ("2.22.0", "2.23.5")}
    package = hub_bundles.package

    def previous_release(name):
        item = package(name)
        if name not in versions:
            return item
        previous, current = versions[name]
        assert item["version"] == current
        files = hub.read_zip(item["blob"])
        # Synthetic previous-version ZIP for exercising the real Hub/agent
        # upgrade, with a file that the new release must remove.
        files["TOOL.md"] = files["TOOL.md"].replace(b"version: " + current.encode(),
                                                    b"version: " + previous.encode(), 1)
        files["server.py"] = files["server.py"].replace(current.encode(), previous.encode(), 1)
        files["previous_release.py"] = b"PREVIOUS_RELEASE = True\n"
        blob = hub.build_zip(files)
        return {**item, "version": previous, "blob": blob, "sha256": hashlib.sha256(blob).hexdigest()}

    def install(name):
        response = client.post(f"/hub/bundled/{name}/install", follow_redirects=False)
        assert response.status_code == 303 and "error=" not in response.headers["location"]

    access.set_agent_access(pc["agent_id"], overrides={"mcp": {"sysai": ["*"], TOOL: sorted(TOOLS),
                                                             "plc-kit": ["plc_check"]}})
    home = pc["home"]

    def check_installed(position):
        report = core.sync_once(home, transport=pc["send"])
        assert not report["errors"], report
        for name, pair in versions.items():
            folder = home / "tools" / name
            meta, _ = hub.parse_skill_md((folder / "TOOL.md").read_text(encoding="utf-8"))
            assert meta["version"] == pair[position]
            assert (folder / "previous_release.py").is_file() == (position == 0)
            _, *args = shlex.split(hub.tool_spec(meta)["run"])
            request = dict(jsonrpc="2.0", id=1, method="initialize", params={"protocolVersion": "2025-06-18"})
            proc = subprocess.run([sys.executable, "-E", *args], cwd=folder, text=True,
                                  timeout=10, capture_output=True, check=True, input=json.dumps(request) + "\n")
            server = json.loads(proc.stdout)["result"]["serverInfo"]
            assert (server["name"], server["version"]) == (name, pair[position])

    with monkeypatch.context() as patch:
        patch.setattr(hub_bundles, "package", previous_release)
        for name in versions:
            install(name)
        check_installed(0)
    for name, (previous, current) in versions.items():
        assert hub_bundles.state_of(current, hub.version_states()[name])["state"] == "update"
        assert hub.version_states()[name]["current"] == previous
        install(name)
    check_installed(1)
