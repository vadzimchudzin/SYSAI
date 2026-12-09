"""Exercise Hub delivery without the checkout in the MCP runtime's import path."""
import hashlib
import json
import shlex
import subprocess
import sys
from pathlib import Path

from app.net import hub

TOOL = "plc-equipment"
SKILL = "plc-equipment-engineering"
VERSION = "1.0.0"
SYNC = Path(__file__).resolve().parents[1] / "agents" / "sync"


def test_plc_equipment_hub_delivery(client, net_agent, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SYNC))
    from sysai_agent import hubsync

    headers = net_agent["headers"]
    page = client.get("/hub").text
    for name, doc in ((TOOL, "TOOL.md"), (SKILL, "SKILL.md")):
        url = f"/hub/bundled/{name}"
        assert f'{url}.zip' in page and f'{url}/install' in page
        download = client.get(f"{url}.zip")
        assert download.status_code == 200
        files = hub.read_zip(download.content)
        assert hub.parse_skill_md(files[doc].decode())[0]["version"] == VERSION
        if name == SKILL:
            assert "references/equipment-review.md" in files
        else:
            assert set(files) == {"TOOL.md", "plc-equipment/server.py", "plc-equipment/equipment.py",
                                  "plc-equipment/contract.py", "plc-equipment/claim_bundle.py", "plc-kit/catalog/plc_haiwell.json",
                                  "plc-kit/catalog/plc_schneider.json"}
        result = client.post(f"{url}/install", follow_redirects=False)
        assert result.status_code == 303 and "error=" not in result.headers["location"]

    manifest = client.get("/agents/api/hub/manifest", headers=headers).json()
    tool, = manifest["tools"]
    skill, = manifest["skills"]
    assert tool["name"] == TOOL and skill["name"] == SKILL
    assert tool["version"] == skill["version"] == VERSION
    assert tool["url"] == f"/agents/api/hub/tools/{TOOL}/{VERSION}.zip"
    assert skill["url"] == f"/agents/api/hub/skills/{SKILL}/{VERSION}.zip"

    class Downloads:
        def get_bytes(self, url):
            result = client.get(url, headers=headers)
            assert result.status_code == 200
            return result.content, result.headers

    downloads = Downloads()
    home, state = tmp_path / "agent", {}
    folder = home / "tools" / TOOL
    skill_file = home / "hub" / SKILL / "references/equipment-review.md"

    def run_mcp(*extra):
        requests = [
            ("initialize", {"protocolVersion": "2025-06-18"}),
            ("tools/list", {}),
            *[("tools/call", {"name": "plc_equipment_lookup", "arguments": {"model": model}})
              for model in ("TM3DI32K", "AC10S0R")],
        ]
        command, *args = shlex.split(tool["spec"]["run"])
        assert command == "python"
        proc = subprocess.run([sys.executable, "-E", *args, *extra], cwd=folder, check=True, timeout=10,
                              capture_output=True, text=True,
                              input="".join(json.dumps(dict(jsonrpc="2.0", id=i, method=method, params=params)) + "\n"
                                            for i, (method, params) in enumerate(requests)))
        hello, listing, schneider, haiwell = [json.loads(line)["result"] for line in proc.stdout.splitlines()]
        assert hello["serverInfo"] == {"name": TOOL, "version": VERSION}
        assert {t["name"] for t in listing["tools"]} == set(tool["spec"]["tools"])
        payload = schneider["structuredContent"]
        if not extra:
            assert payload["claim_bundle_revision"] is None
        for result, filename in ((schneider, "plc_schneider.json"), (haiwell, "plc_haiwell.json")):
            card = result["structuredContent"]["card"]
            artifact = f"plc-kit/catalog/{filename}"
            assert card["provenance"]["artifact"] == artifact
            assert card["provenance"]["sha256"] == hashlib.sha256((folder / artifact).read_bytes()).hexdigest()

        return payload

    def install_and_check():
        report = hubsync.sync(home, downloads, manifest, state)
        assert not report["errors"], report
        assert set(report["changed"]) == {f"{TOOL} {VERSION}", f"{SKILL} {VERSION}"}
        assert skill_file.is_file()
        return run_mcp()

    baseline = install_and_check()
    bundle = tmp_path / "operator snapshot.json"
    bundle.write_text(json.dumps({"version": 1, "catalog_revision": baseline["catalog_revision"], "claims": []}),
                      encoding="utf-8")
    with_bundle = run_mcp("--claim-bundle", str(bundle))
    assert with_bundle["claim_bundle_revision"] == hashlib.sha256(bundle.read_bytes()).hexdigest()
    assert with_bundle["card"] == baseline["card"]
    removed = hubsync.sync(home, downloads, {}, state)
    assert not removed["errors"] and set(removed["removed"]) == {TOOL, SKILL}
    assert not folder.exists() and not skill_file.exists()

    # A matching digest ensures the malformed archive reaches the ZIP installer.
    invalid = b"not a ZIP"
    corrupt = {**tool, "sha256": hashlib.sha256(invalid).hexdigest()}

    class BrokenDownload:
        def get_bytes(self, url):
            assert url == tool["url"]
            return invalid, {}

    rejected = hubsync.sync(home, BrokenDownload(), {"tools": [corrupt]}, state)
    assert len(rejected["errors"]) == 1 and not rejected["changed"]
    assert not folder.exists() and TOOL not in state["tools"]
    install_and_check()
