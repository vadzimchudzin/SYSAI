"""The manual installer can bootstrap desktop access without Hub or Hermes."""
import base64
import hashlib
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sysai_agent import core, desktop, fsutil, paths, signing


def fixture(mode="supply", agent="registered", valid=True):
    key = Ed25519PrivateKey.generate()
    caps = {"supply": ["invoices"], "plc": ["projects", "plc"], "general": []}[mode]
    doc = {"agent": agent, "department_id": 13, "workspace": {"mode": mode, "capabilities": caps},
           "rev": "workspace-fixture", "desktop": {"version": "0.13.2", "file": "sysai-desktop-0.13.2.zip",
           "sha256": "a" * 64, "electron": {"version": "33.2.0", "file": "electron-v33.2.0-win32-x64.zip",
           "sha256": "b" * 64, "urls": ["https://example.invalid/electron.zip"]}}}
    sig = key.sign(signing.canonical(doc if valid else {}))
    signed = {"doc": doc, "alg": "Ed25519", "key_id": "fixture", "sig": base64.b64encode(sig).decode()}
    cfg = {"agent": "registered", "key_id": "fixture", "public_key": base64.b64encode(key.public_key().public_bytes_raw()).decode()}
    client = SimpleNamespace(json=lambda method, url: signed)
    return signed, cfg, client


@pytest.mark.parametrize("mode", ["supply", "plc", "general"])
def test_install_publishes_verified_workspace_before_installing_files(tmp_path, mode):
    signed, cfg, client = fixture(mode)
    state_file = tmp_path / "state.json"
    fsutil.write_json(state_file, {"unrelated": True})

    def install(home, received, got, **kwargs):
        assert received is client and got["version"] == "0.13.2"
        snapshot = home / "access.json"
        assert fsutil.read_json(snapshot) == signed
        assert fsutil.read_json(state_file) == {
            "unrelated": True, "access_sha": hashlib.sha256(snapshot.read_bytes()).hexdigest()}
        return got

    with patch.object(paths, "WINDOWS", True), patch.object(core, "load_agent", return_value=cfg), \
            patch.object(core, "client_for", return_value=(client, "fixture")), patch.object(desktop, "install", install):
        assert desktop.cli(tmp_path, install_only=True) == 0


@pytest.mark.parametrize("overrides", [{"valid": False}, {"agent": "different"}])
def test_install_does_not_publish_untrusted_workspace(tmp_path, overrides):
    _, cfg, client = fixture(**overrides)
    with pytest.raises(desktop.DesktopError):
        desktop.signed_offer(tmp_path, client, cfg)
    assert not (tmp_path / "access.json").exists()
    assert not (tmp_path / "state.json").exists()
