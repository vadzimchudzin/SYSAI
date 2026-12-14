"""The rules are trusted only when signed by the key SYSAI gave at connection (Ed25519 over canonical JSON — the
same bytes the server signs)."""
import base64
import json
import hashlib
from pathlib import Path

from . import fsutil


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify(signed, key_b64: str, key_id: str = "") -> bool:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if not isinstance(signed, dict) or signed.get("alg") != "Ed25519" or not isinstance(signed.get("doc"), dict):
        return False
    if key_id and signed.get("key_id") != key_id:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(key_b64)).verify(base64.b64decode(signed["sig"]),
                                                                            canonical(signed["doc"]))
        return True
    except Exception:  # noqa: BLE001  any damage or another key: not trusted
        return False


def cache_verified(home: Path, signed: dict) -> str:
    """Publish a verified access snapshot, without marking full synchronization applied."""
    home = Path(home)
    blob = json.dumps(signed, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    sha = hashlib.sha256(blob).hexdigest()
    fsutil.atomic_write(home / "access.json", blob)
    state_path = home / "state.json"
    state = fsutil.read_json(state_path, {}) or {}
    if state.get("access_sha") != sha:
        state["access_sha"] = sha
        fsutil.write_json(state_path, state)
    return sha
