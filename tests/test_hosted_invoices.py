"""Hosted Supply invoice contract with real local agent registration and synthetic data."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import base64
import json
from threading import Event

import httpx

from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image

from app import accounts, config, settings_store
from app.db import Department, SessionLocal, User
from app.net import access, agents, gateway, invoices
from app.net.models import NetAccessProfile, NetAgent, NetSpend


BASE = invoices.PREFIX


def _department(name, workspace):
    with SessionLocal() as session:
        department = Department(name=name, agent_workspace=workspace)
        session.add(department)
        session.commit()
        return department.id


def _agent(name, department):
    accounts.create_user(name, "synthetic-password", "user", "test")
    with SessionLocal() as session:
        user_id = session.query(User.id).filter_by(username=name).scalar()
    accounts.set_department(user_id, department)
    agent = agents.create(user_id, name, department, profile_code="supply")
    _, token = agents.exchange(agents.issue_code(agent.id))
    return user_id, agent.id, {"Authorization": f"Bearer {token}"}


def _photo():
    out = BytesIO()
    Image.new("RGB", (20, 12), "white").save(out, format="PNG")
    return out.getvalue()


def _catalog(code, *, oversized=False):
    out = BytesIO()
    workbook = Workbook()
    workbook.active.append(["Код", "Наименование", "Базовая ед. изм."])
    workbook.active.append([code, "Фитинг", "шт"])
    if oversized:
        workbook.active.cell(invoices.MAX_ROWS + 1, 1, "overflow")
    workbook.save(out)
    return out.getvalue()


def _call(c, headers, name, **arguments):
    return c.post(BASE + "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                       "params": {"name": name, "arguments": arguments}})


def test_hosted_tenant_scope_persistence_and_catalog(tmp_path, net_on, monkeypatch):
    from app.main import app
    # Exercise the accepted hosted path separately from the standalone repo guard.
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    supply = _department("Supply A", "supply")
    foreign = _department("Supply B", "supply")
    plc = _department("PLC", "plc")
    _, _, auth = _agent("qa-supply-a", supply)
    _, _, peer = _agent("qa-supply-peer", supply)
    _, _, other = _agent("qa-supply-b", foreign)
    _, _, denied = _agent("qa-plc", plc)
    with TestClient(app) as c:
        listing = BASE + "/api/invoices"
        assert c.get(listing).status_code == 401
        status = BASE + "/api/status"
        assert c.get(status).status_code == 401
        assert c.get(status, headers=denied).status_code == 403
        metadata = c.get(status, headers=auth).raise_for_status().json()
        assert metadata["available"] and not metadata["catalog_loaded"]
        assert set(metadata) == {"available", "catalog_loaded", "ocr_enabled", "ocr_mode"}
        assert c.get(listing, headers=denied).status_code == 403
        assert c.post(BASE + "/mcp", headers=denied, json={}).status_code == 403
        assert c.get(BASE + "/", headers=auth).status_code == 404
        assert c.get(BASE + "/docs", headers=auth).status_code == 404
        assert c.get(listing, headers={**auth, "Origin": "https://other.test"}).status_code == 403
        assert c.get(BASE + "/api/catalog?query=FIT", headers=auth).status_code == 503
        upload_headers = {**auth, "Content-Type": invoices.XLSX}
        catalog = BASE + "/api/catalog"
        assert c.put(catalog, headers=upload_headers, content=_catalog("FIT")).json() == {"records": 1, "issues": 0}
        assert c.put(catalog, headers=upload_headers, content=_catalog("INVALID", oversized=True)).status_code == 422
        assert c.put(catalog, headers=upload_headers, content=b"not a workbook").status_code == 422
        assert c.put(catalog, headers=upload_headers, content=b"0" * (invoices.MAX_CATALOG + 1)).status_code == 413
        assert c.get(catalog + "?query=FIT", headers=peer).json()["candidates"][0]["code"] == "FIT"
        assert c.get(catalog + "?query=FIT", headers=other).status_code == 503
        assert c.get(status, headers=peer).json()["catalog_loaded"] is True
        assert c.get(status, headers=other).json()["catalog_loaded"] is False
        assert c.put(catalog, headers={**other, "Content-Type": invoices.XLSX}, content=_catalog("OTHER")).status_code == 200
        assert c.get(catalog + "?query=FIT", headers=auth).json()["candidates"][0]["code"] == "FIT"
        photo = _photo()
        uploaded = c.post(listing, headers={**auth, "Content-Type": "image/png"}, content=photo)
        assert uploaded.status_code == 201, uploaded.text
        doc_id = uploaded.json()["id"]
        path = listing + "/" + doc_id
        draft = {"number": "SYNTH-1", "supplier": "Test", "date": "2026-01-01", "currency": "BYN", "total": "10",
                 "items": [{"name": "Фитинг", "quantity": "1", "unit_price": "10", "total": "10",
                            "material_id": "FIT", "material_status": "confirmed"}]}
        assert c.get(listing, headers=other).json() == {"invoices": []}
        assert c.get(listing, headers=peer).json()["invoices"][0]["id"] == doc_id
        for suffix in ("", "/original", "/validate", "/export?revision=2&format=exchange1c"):
            assert c.get(path + suffix, headers=other).status_code == 404
        assert c.put(path, headers=other, json={"revision": 1, "draft": draft}).status_code == 404
        assert c.post(path + "/approve", headers=other, json={"revision": 1, "confirmed": True}).status_code == 404
        assert _call(c, other, "draft_read", document_id=doc_id).json()["result"]["isError"]
        for headers, visible in ((other, []), (peer, [doc_id])):
            content = _call(c, headers, "draft_list").json()["result"]["content"][0]["text"]
            assert [item["id"] for item in json.loads(content)["invoices"]] == visible
        assert _call(c, peer, "draft_approve", document_id=doc_id).json()["error"]["code"] == -32602
        assert c.put(path, headers=peer, json={"revision": 1, "draft": draft}).raise_for_status().json()["revision"] == 2
        assert c.post(path + "/approve", headers=auth, json={"revision": 2, "confirmed": True}).json()["exchange1c_ready"]
    invoices._workspace.cache_clear()  # simulate fresh workers without discarding files
    with TestClient(app) as c:
        assert c.get(path + "/original", headers=peer).content == photo
        assert c.get(path, headers=auth).json()["revision"] == 2
        export = c.get(path + "/export?revision=2&format=exchange1c", headers=peer)
        assert export.status_code == 200, export.text
        assert export.json()["source_document_id"] == doc_id
        assert c.get(path, headers=other).status_code == 404
        bulk_path = listing + "/exports"
        requested = {"document_ids": [doc_id], "format": "exchange1c"}
        assert c.post(bulk_path, json=requested).status_code == 401
        assert c.post(bulk_path, headers=denied, json=requested).status_code == 403
        denied_bulk = c.post(bulk_path, headers=other, json=requested).raise_for_status().json()
        assert denied_bulk == {"exported": [], "skipped": [{"id": doc_id, "reason": "not_available"}], "archive_base64": None}
        peer_bulk = c.post(bulk_path, headers=peer, json=requested).raise_for_status().json()
        assert peer_bulk["exported"] == [{"id": doc_id, "revision": 2}]
        assert peer_bulk["archive_base64"].startswith("UEsDB") and not peer_bulk["skipped"]


def test_hosted_invoice_database_survives_replaced_container(tmp_path, net_on, monkeypatch):
    from app.main import app
    first_data = tmp_path / "first-container"
    first_data.mkdir()
    second_data = tmp_path / "second-container"
    second_data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", first_data)
    monkeypatch.setenv("SUPPLY_INVOICE_STORAGE", "database")
    supply = _department("Supply volume", "supply")
    _, _, auth = _agent("qa-supply-volume", supply)
    listing = BASE + "/api/invoices"
    photo = _photo()
    with TestClient(app) as c:
        card = c.post(listing, headers={**auth, "Content-Type": "image/png"}, content=photo)
        assert card.status_code == 201, card.text
        card_path = listing + "/" + card.json()["id"]
        batches = listing + "/batches"
        uploaded = c.post(batches, headers=auth, files={"pages": ("page.png", photo, "image/png")})
        assert uploaded.status_code == 201, uploaded.text
        batch_id = uploaded.json()["batch_id"]
        catalog = BASE + "/api/catalog"
        assert c.put(catalog, headers={**auth, "Content-Type": invoices.XLSX}, content=_catalog("FIT")).status_code == 200
    monkeypatch.setattr(config, "DATA_DIR", second_data)
    invoices._workspace.cache_clear()
    with TestClient(app) as c:
        assert c.get(card_path, headers=auth).raise_for_status().json()["id"] == card.json()["id"]
        assert c.get(card_path + "/original", headers=auth).content == photo
        assert c.get(batches, headers=auth).raise_for_status().json()["batches"][0]["batch_id"] == batch_id
        assert c.get(batches + f"/{batch_id}/original/0", headers=auth).content == photo
        assert c.get(catalog + "?query=FIT", headers=auth).json()["candidates"][0]["code"] == "FIT"
    assert not (first_data / "supply-invoices").exists()
    assert not (second_data / "supply-invoices").exists()


def test_legacy_files_block_empty_inbox_until_startup_import(tmp_path, net_on, monkeypatch):
    from app.main import app
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    department = _department("Supply legacy", "supply")
    _, _, auth = _agent("qa-supply-legacy", department)
    listing = BASE + "/api/invoices"
    batches = listing + "/batches"
    catalog = BASE + "/api/catalog"
    photo = _photo()
    # Simulate the previous release while creating real legacy files, even
    # when the database test suite runs on PostgreSQL.
    from app import invoice_legacy
    with monkeypatch.context() as previous_release:
        previous_release.setattr(invoices, "use_database", lambda _: False)
        previous_release.setattr(invoice_legacy, "use_database", lambda _: False)
        with TestClient(app) as c:
            card_id = c.post(listing, headers={**auth, "Content-Type": "image/png"}, content=photo).raise_for_status().json()["id"]
            card_path = listing + "/" + card_id
            saved = {"revision": 1, "draft": {"number": "LEGACY-01", "items": []}}
            assert c.put(card_path, headers=auth, json=saved).raise_for_status().json()["revision"] == 2
            batch_id = c.post(batches, headers=auth, files={"pages": ("page.png", photo, "image/png")}).raise_for_status().json()["batch_id"]
            assert c.put(catalog, headers={**auth, "Content-Type": invoices.XLSX}, content=_catalog("FIT")).status_code == 200
    legacy_card, = (tmp_path / "supply-invoices").glob(f"*/{card_id}/card.json")
    original_legacy_card = legacy_card.read_bytes()
    monkeypatch.setenv("SUPPLY_INVOICE_STORAGE", "database")
    with TestClient(app) as c:
        assert c.get(listing, headers=auth).status_code == 503
        assert c.get(card_path, headers=auth).json()["detail"].startswith("Saved invoices require a storage migration")
    monkeypatch.setenv("SUPPLY_INVOICE_IMPORT_LEGACY", "1")
    with TestClient(app) as c:
        assert c.get(card_path, headers=auth).raise_for_status().json()["draft"]["number"] == "LEGACY-01"
        assert c.get(card_path + "/original", headers=auth).content == photo
        assert c.get(batches + f"/{batch_id}/original/0", headers=auth).content == photo
        assert c.get(catalog + "?query=FIT", headers=auth).json()["candidates"][0]["code"] == "FIT"
        edited = {"revision": 2, "draft": {"number": "DATABASE-02", "items": []}}
        assert c.put(card_path, headers=auth, json=edited).raise_for_status().json()["revision"] == 3
    monkeypatch.delenv("SUPPLY_INVOICE_IMPORT_LEGACY")
    invoices._workspace.cache_clear()
    with TestClient(app) as c:
        assert c.get(card_path, headers=auth).raise_for_status().json()["draft"]["number"] == "DATABASE-02"
    assert legacy_card.read_bytes() == original_legacy_card


def test_incomplete_legacy_record_is_not_partially_published(tmp_path, net_on, monkeypatch):
    from app import db
    from app.invoice_storage import DatabaseInvoiceStorage, invoice_tenant
    from app.main import app
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SUPPLY_INVOICE_STORAGE", "database")
    monkeypatch.setenv("SUPPLY_INVOICE_IMPORT_LEGACY", "1")
    department = _department("Supply incomplete legacy", "supply")
    _, _, auth = _agent("qa-supply-incomplete-legacy", department)
    unrelated = _department("Other supply", "supply")
    _, _, other_auth = _agent("qa-supply-legacy-unrelated", unrelated)
    with SessionLocal() as session:
        tenant = invoice_tenant(department, session.get(Department, department).created_at)
    doc_id = "7" * 32
    source = tmp_path / "supply-invoices" / tenant
    source.mkdir(mode=0o700, parents=True)
    folder = source / doc_id
    folder.mkdir(mode=0o700)
    manifest = folder / "card.json"
    manifest.write_text(json.dumps({"id": doc_id, "mime": "image/png"}))  # The required original file is absent.
    listing = BASE + "/api/invoices"
    with TestClient(app) as c:
        assert c.get(listing, headers=auth).status_code == 503
        assert c.get(listing, headers=other_auth).raise_for_status().json() == {"invoices": []}
    storage = DatabaseInvoiceStorage(db.engine, tenant)
    assert not storage.exists(storage.root / doc_id / "card.json")
    assert not storage.exists(storage.legacy_imported)
    assert manifest.is_file()


def test_hosted_agent_revocation_current_workspace_transfer_and_network_switch(tmp_path, net_on, monkeypatch):
    from app.main import app
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    original = _department("Original Supp", "supply")
    destination = _department("New Supp", "supply")
    user_id, agent_id, auth = _agent("qa-moved-agent", original)
    listing = BASE + "/api/invoices"
    with TestClient(app) as c:
        uploaded = c.post(listing, headers={**auth, "Content-Type": "image/png"}, content=_photo()).raise_for_status()
        path = listing + "/" + uploaded.json()["id"]
        with SessionLocal() as session:
            department = session.get(Department, original)
            department.agent_workspace = "general"
            session.commit()
        assert c.get(listing, headers=auth).status_code == 403
        with SessionLocal() as session:
            session.get(Department, original).agent_workspace = "supply"
            session.get(User, user_id).department_id = destination
            session.commit()
        assert c.get(path, headers=auth).status_code == 401
        with SessionLocal() as session:
            session.get(NetAgent, agent_id).department_id = destination
            session.commit()
        _, token = agents.exchange(agents.issue_code(agent_id))
        active = {"Authorization": f"Bearer {token}"}
        assert c.get(listing, headers=auth).status_code == 401
        assert c.get(listing, headers=active).json() == {"invoices": []}
        assert c.get(path, headers=active).status_code == 404
        settings_store.set_many({"agents_on": False})
        assert c.get(listing, headers=active).status_code == 404
        settings_store.set_many({"agents_on": True})
        agents.revoke(agent_id)
        assert c.get(listing, headers=active).status_code == 401


def test_admin_owned_agent_without_membership_and_mcp_alias(tmp_path, net_on, monkeypatch):
    from app.main import app
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    supply = _department("Admin assigned Supply", "supply")
    foreign = _department("Admin foreign Supply", "supply")
    _, _, peer = _agent("qa-admin-supply-peer", supply)
    accounts.create_user("qa-supply-admin", "synthetic-password", "superuser", "test")
    with SessionLocal() as session:
        admin = session.query(User).filter_by(username="qa-supply-admin").one()
        assert admin.department_id is None
        admin_id = admin.id
    a = agents.create(admin_id, "qa-admin-supply", supply, profile_code="supply")
    b = agents.create(admin_id, "qa-admin-supply-foreign", foreign, profile_code="supply")
    headers = [{"Authorization": f"Bearer {agents.exchange(agents.issue_code(x.id))[1]}"} for x in (a, b)]
    with TestClient(app) as c:
        listing = BASE + "/api/invoices"
        card = c.post(listing, headers={**peer, "Content-Type": "image/png"}, content=_photo()).raise_for_status().json()
        path = listing + "/" + card["id"]
        assert c.get(path, headers=headers[0]).status_code == 200
        assert c.get(path, headers=headers[1]).status_code == 404
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "draft_list"}}
        for endpoint in (BASE + "/mcp", "/api/invoices/catalog/mcp"):
            assert c.post(endpoint, json=payload).status_code == 401
            response = c.post(endpoint, headers=headers[0], json=payload).raise_for_status().json()
            assert json.loads(response["result"]["content"][0]["text"])["invoices"][0]["id"] == card["id"]
            response = c.post(endpoint, headers=headers[1], json=payload).raise_for_status().json()
            assert json.loads(response["result"]["content"][0]["text"])["invoices"] == []
        agents.revoke(a.id)
        for endpoint in (BASE + "/mcp", "/api/invoices/catalog/mcp"):
            assert c.post(endpoint, headers=headers[0], json=payload).status_code == 401


def test_hosted_ocr_cabinet_vision_consent_and_spend(tmp_path, net_on, monkeypatch):
    from app.main import app
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    _, agent_id, auth = _agent("qa-ocr-agent", _department("OCR Supp", "supply"))
    calls = []

    def provider(url, *, json, headers, timeout):
        calls.append(json)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"text":"synthetic unreviewed text","draft":{"items":[]}}'}}],
                                         "usage": {"cost": 1.01, "prompt_tokens": 10}})

    monkeypatch.setattr(gateway.httpx, "post", provider)
    settings_store.set_many({"vision_model": "", "agents_models": {"vision": " "}})
    assert gateway.model_for("vision") == gateway.VISION_DEFAULT
    monkeypatch.setattr(gateway, "VISION_DEFAULT", "")
    with TestClient(app) as c:
        listing = BASE + "/api/invoices"
        photo = _photo()
        uploaded = c.post(listing, headers={**auth, "Content-Type": "image/png"}, content=photo).raise_for_status().json()
        assert not uploaded["ocr_enabled"] and not calls
        path = listing + "/" + uploaded["id"]
        assert "image-capable" in uploaded["ocr_unavailable_reason"]
        consent = {"recognize": True, "allow_external": True}
        missing_model = c.post(path + "/recognize", headers=auth, json=consent)
        assert missing_model.status_code == 503
        assert missing_model.json()["detail"] == uploaded["ocr_unavailable_reason"]
        settings_store.set_many({"agents_models": {"vision": "other/model"}})
        assert c.get(BASE + "/api/status", headers=auth).json()["ocr_enabled"]
        settings_store.set_many({"vision_model": "synthetic/test-vision"})
        with monkeypatch.context() as no_key:
            no_key.setattr(config, "openrouter_key", lambda: " ")
            metadata = c.get(BASE + "/api/status", headers=auth).raise_for_status().json()
            assert not metadata["ocr_enabled"]
            assert metadata["ocr_unavailable_reason"] == gateway.INVOICE_VISION_NO_KEY
            missing_key = c.post(path + "/recognize", headers=auth, json=consent)
            assert missing_key.status_code == 503
            assert missing_key.json()["detail"] == gateway.INVOICE_VISION_NO_KEY
            assert not calls
        assert c.get(path, headers=auth).json()["ocr_enabled"]
        assert c.get(BASE + "/api/status", headers=auth).json()["ocr_mode"] == "openrouter"
        assert c.post(path + "/recognize", headers=auth, json={"recognize": True}).status_code == 422
        assert not calls
        card = c.post(path + "/recognize", headers=auth, json=consent).raise_for_status().json()
        assert card["ocr_text"] == "synthetic unreviewed text" and card["ocr_mode"] == "openrouter"
        assert card["approved_revision"] is None and len(calls) == 1
        assert card["ocr_engine"] == "openrouter:other/model"
        assert calls[0]["model"] == "other/model" and calls[0]["usage"] == {"include": True}
        image = calls[0]["messages"][1]["content"][1]["image_url"]["url"]
        assert base64.b64decode(image.split(",", 1)[1]) == photo
        with SessionLocal() as session:
            cost = session.query(NetSpend).filter_by(agent_id=agent_id, skill="invoice-recognition").one()
            assert cost.cost == 1.01 and cost.tier == "vision" and cost.ok
        another = c.post(listing, headers={**auth, "Content-Type": "image/png"}, content=photo).raise_for_status().json()
        another_path = listing + "/" + another["id"] + "/recognize"
        access.set_agent_access(agent_id, overrides={"models": {"budget_day_usd": 1.0}})
        assert c.post(another_path, headers=auth, json=consent).status_code == 429
        assert len(calls) == 1
        access.set_agent_access(agent_id, overrides={"models": {"tiers": ["cheap"]}})
        assert not c.get(BASE + "/api/status", headers=auth).json()["ocr_enabled"]
        no_access = c.post(another_path, headers=auth, json=consent)
        assert no_access.status_code == 503
        assert no_access.json()["detail"] == "Agent access does not allow Vision"
        assert len(calls) == 1


def test_hosted_ocr_inflight_duplicate_failure_is_sanitized_and_persisted(tmp_path, net_on, monkeypatch):
    from app.main import app
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    _, agent_id, auth = _agent("qa-inflight", _department("Concurrent Supp", "supply"))
    settings_store.set_many({"vision_model": "synthetic/test-vision"})
    entered, release = Event(), Event()
    calls = []

    def provider(url, **kwargs):
        calls.append(url)
        entered.set()
        assert release.wait(10)
        return httpx.Response(502, text="SYNTHETIC PRIVATE PROVIDER ECHO")

    monkeypatch.setattr(gateway.httpx, "post", provider)
    with TestClient(app) as c, ThreadPoolExecutor(max_workers=1) as executor:
        listing = BASE + "/api/invoices"
        uploaded = c.post(listing, headers={**auth, "Content-Type": "image/png"}, content=_photo()).raise_for_status().json()
        path = listing + "/" + uploaded["id"]
        body = {"recognize": True, "allow_external": True}
        underway = executor.submit(c.post, path + "/recognize", headers=auth, json=body)
        try:
            assert entered.wait(10)
            assert c.post(path + "/recognize", headers=auth, json=body).status_code == 409
        finally:
            release.set()
        response = underway.result(timeout=10).raise_for_status()
        assert response.json()["ocr_status"] == "failed" and response.json()["ocr_error"] == "openrouter_failed"
        assert "SYNTHETIC PRIVATE PROVIDER ECHO" not in response.text
        assert len(calls) == 1
    invoices._workspace.cache_clear()
    with TestClient(app) as c:
        assert c.get(path, headers=auth).json()["ocr_status"] == "failed"
    with SessionLocal() as session:
        cost = session.query(NetSpend).filter_by(agent_id=agent_id, skill="invoice-recognition").one()
        assert not cost.ok and "SYNTHETIC PRIVATE PROVIDER ECHO" not in cost.error


def test_managed_supply_seed_recognition_readiness_respects_explicit_model_policy(tmp_path, net_on, monkeypatch):
    from app.main import app

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "openrouter_key", lambda: "synthetic-key")
    settings_store.set_many({"vision_model": "synthetic/test-vision"})
    _, agent_id, auth = _agent("qa-seeded-supply", _department("Seeded Supply", "supply"))
    status = BASE + "/api/status"
    with TestClient(app) as c:
        assert c.get(status, headers=auth).raise_for_status().json()["ocr_enabled"]
        with SessionLocal() as db:
            profile = db.query(NetAccessProfile).filter_by(code="supply").one()
            profile_id, name, description = profile.id, profile.name, profile.description
            profile.rules = access.normalize(access._SUPPLY_V1)
            profile.version, profile.updated_by = 1, "SYSAI"
            db.commit()
        assert not c.get(status, headers=auth).raise_for_status().json()["ocr_enabled"]
        access.ensure_builtin()
        assert c.get(status, headers=auth).raise_for_status().json()["ocr_enabled"]

        with SessionLocal() as db:
            profile = db.get(NetAccessProfile, profile_id)
            legacy_v2 = access.normalize(profile.rules)
            legacy_v2["models"] = access.normalize(access._SUPPLY_V1)["models"]
            profile.rules = legacy_v2
            db.commit()
        assert not c.get(status, headers=auth).raise_for_status().json()["ocr_enabled"]
        access.ensure_builtin()
        access.ensure_builtin()
        assert c.get(status, headers=auth).raise_for_status().json()["ocr_enabled"]
        with SessionLocal() as db:
            profile = db.get(NetAccessProfile, profile_id)
            assert profile.version == 3
            legacy_v2["models"]["tiers"].append("vision")
            assert profile.rules == legacy_v2

        # An administrator-saved copy of the same cheap-only profile is not managed.
        legacy_v2["models"]["tiers"].remove("vision")
        with SessionLocal() as db:
            profile = db.get(NetAccessProfile, profile_id)
            profile.rules, profile.version, profile.updated_by = legacy_v2, 2, "qa-admin"
            db.commit()
        access.ensure_builtin()
        assert not c.get(status, headers=auth).raise_for_status().json()["ocr_enabled"]
        with SessionLocal() as db:
            profile = db.get(NetAccessProfile, profile_id)
            assert profile.version == 2 and profile.rules == legacy_v2
            profile.updated_by = "SYSAI"
            db.commit()
        access.ensure_builtin()

        access.set_agent_access(agent_id, overrides={"models": {"tiers": ["cheap"], "budget_day_usd": 1}})
        access.ensure_builtin()
        assert not c.get(status, headers=auth).raise_for_status().json()["ocr_enabled"]
        assert access.rules_for(agent_id)["models"]["budget_day_usd"] == 1
        access.set_agent_access(agent_id, overrides={})

        with SessionLocal() as db:
            rules = access.normalize(db.get(NetAccessProfile, profile_id).rules)
        rules["models"].update(tiers=["cheap"], budget_day_usd=1)
        access.save_profile(profile_id, name, description, rules, by="qa-admin")
        access.ensure_builtin()
        metadata = c.get(status, headers=auth).raise_for_status().json()
        assert not metadata["ocr_enabled"]
        assert metadata["ocr_unavailable_reason"] == "Agent access does not allow Vision"
        assert access.rules_for(agent_id)["models"]["budget_day_usd"] == 1


def test_supply_chat_batch_card_edits_and_read_only_catalog(tmp_path, net_on, monkeypatch):
    """Use real MCP, tenant storage and consent admission, with entirely local OCR doubles."""
    from time import monotonic, sleep
    from app.main import app

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "openrouter_key", lambda: "synthetic-unused")
    calls = []

    def classify(_request, _tenant, documents):
        calls.append("classify")
        assert len(documents) == 1
        return {"groups": [{"page_indices": [0], "requires_review": False}],
                "duplicates": [], "uncertain": [], "requires_review": False}

    def recognize(*_args):
        calls.append("recognize")
        return {"text": "synthetic", "draft": {"number": "CHAT-7", "date": "2026-01-01",
                "supplier": "Synthetic", "currency": "BYN", "total": "10", "items": [
                    {"name": "Фитинг", "unit": "шт", "quantity": "1", "unit_price": "10", "total": "10"}]}}

    def no_provider(*_args, **_kwargs):
        raise AssertionError("Tests must not call an external provider")

    monkeypatch.setattr(invoices, "_classify_batch", classify)
    monkeypatch.setattr(invoices, "_recognize", recognize)
    monkeypatch.setattr(gateway, "private_invoice_vision", no_provider)
    _, _, auth = _agent("qa-chat-invoice", _department("Chat Supply", "supply"))
    foreign_department = _department("Chat Foreign Supply", "supply")
    _, _, other = _agent("qa-chat-other", foreign_department)
    settings_store.set_many({"vision_model": "synthetic/local-double"})

    with TestClient(app) as client:
        def result(name, headers=auth, **args):
            return _call(client, headers, name, **args).raise_for_status().json()["result"]

        def value(name, headers=auth, **args):
            answer = result(name, headers, **args)
            assert not answer.get("isError"), answer
            return json.loads(answer["content"][0]["text"])

        listed = client.post(BASE + "/mcp", headers=auth,
                             json={"jsonrpc": "2.0", "id": "list", "method": "tools/list"})
        names = {tool["name"] for tool in listed.json()["result"]["tools"]}
        assert {"batch_read", "catalog_status", "draft_catalog_match", "draft_edit", "draft_read", "draft_validate"} <= names
        tools = {tool["name"]: tool for tool in listed.json()["result"]["tools"]}
        assert "never ask the user for document IDs" in tools["draft_catalog_match"]["description"]
        assert "never ask the user whether a catalog exists" in tools["catalog_status"]["description"]
        assert not names.intersection({"batch_recognize", "draft_approve", "draft_catalog_select"})
        forbidden_origin = {**auth, "Origin": "https://other.example.test"}
        assert _call(client, forbidden_origin, "catalog_status").status_code == 403
        assert _call(client, {}, "catalog_status").status_code == 401
        assert value("catalog_status") == {"catalog_loaded": False, "status": "missing"}
        batch_path = BASE + "/api/invoices/batches"
        batch_id = client.post(batch_path, headers=auth, files={"pages": ("synthetic.png", _photo(), "image/png")}
                               ).raise_for_status().json()["batch_id"]
        uploaded = value("batch_read", batch_id=batch_id)
        assert uploaded["status"] == "uploaded"
        assert uploaded["catalog"] == {"catalog_loaded": False, "status": "missing"}
        assert result("batch_read", other, batch_id=batch_id)["isError"]
        assert _call(client, auth, "batch_read", batch_id="../../api/catalog").json()["error"]["code"] == -32602
        recognize_path = f"{batch_path}/{batch_id}/recognize"
        assert client.post(recognize_path, headers=auth, json={"recognize": True}).status_code == 422
        assert not calls
        client.post(recognize_path, headers=auth, json={"recognize": True, "allow_external": True}).raise_for_status()
        deadline = monotonic() + 4
        while True:
            batch = value("batch_read", batch_id=batch_id)
            if batch["status"] != "running" or monotonic() >= deadline:
                break
            sleep(.02)
        assert batch["status"] == "completed", batch
        assert calls == ["classify", "recognize"]
        document_id = batch["groups"][0]["document_id"]
        assert document_id == batch["groups"][0]["invoice_id"]
        card = value("draft_read", document_id=document_id)
        ref = {"document_id": document_id, "revision": card["revision"]}
        assert card["draft"]["number"] == "CHAT-7"
        assert card["catalog_matching"] == {"status": "unavailable", "rows": []}
        assert result("draft_read", other, document_id=document_id)["isError"]
        assert result("draft_catalog_match", line_number=1, **ref)["isError"]

        catalog_url = BASE + "/api/catalog"
        import_headers = {**auth, "Content-Type": invoices.XLSX}
        client.put(catalog_url, headers=import_headers, content=_catalog("FIT-A")).raise_for_status()
        assert value("catalog_status")["status"] == "ready"
        assert value("catalog_status", other)["status"] == "missing"
        # Simulate a corrupt pre-existing workbook, not an accepted upload.
        with SessionLocal() as session:
            department = session.get(Department, foreign_department)
            tenant = invoices.invoice_tenant(department.id, department.created_at)
        if invoices.use_database(invoices.db.engine):
            storage = invoices.DatabaseInvoiceStorage(invoices.db.engine, tenant)
            storage.write(storage.catalog, b"corrupt")
        else:
            foreign_catalog = tmp_path / "supply-invoices" / tenant / "catalog.xlsx"
            foreign_catalog.parent.mkdir(parents=True, exist_ok=True)
            foreign_catalog.write_bytes(b"corrupt")
        deadline = monotonic() + 4
        state = value("catalog_status", other)
        while state["status"] == "checking" and monotonic() < deadline:
            sleep(.02)
            state = value("catalog_status", other)
        assert state == {"catalog_loaded": False, "status": "unusable"}
        assert value("catalog_status")["status"] == "ready"
        one = value("draft_catalog_match", line_number=1, **ref)
        assert one["status"] == "unique_exact" and one["selection_required"]
        assert [item["code"] for item in one["candidates"]] == ["FIT-A"]
        workbook = Workbook()
        workbook.active.append(["Код", "Наименование", "Базовая ед. изм."])
        workbook.active.append(["FIT-A", "Фитинг", "шт"])
        workbook.active.append(["FIT-B", "Фитинг", "шт"])
        serialized = BytesIO()
        workbook.save(serialized)
        client.put(catalog_url, headers=import_headers, content=serialized.getvalue()).raise_for_status()
        ambiguous = value("draft_catalog_match", line_number=1, **ref)
        assert ambiguous["status"] == "needs_choice" and ambiguous["selection_required"]
        assert {item["code"] for item in ambiguous["candidates"]} == {"FIT-A", "FIT-B"}
        refreshed = value("draft_read", document_id=document_id)
        assert refreshed["catalog_matching"]["rows"][0]["status"] == "ambiguous"
        assert {item["code"] for item in refreshed["catalog_matching"]["rows"][0]["candidates"]} == {"FIT-A", "FIT-B"}
        assert {k: v for k, v in refreshed.items() if k != "catalog_matching"} == {
            k: v for k, v in card.items() if k != "catalog_matching"}
        assert result("draft_read", other, document_id=document_id)["isError"]
        payload = {"header": {"supplier": "Corrected Synthetic"},
                   "lines": [{"line_number": 1, "fields": {"gross_mass": "12.5", "gross_mass_unit": "кг"}}]}
        assert result("draft_edit", other, **ref, **payload)["isError"]
        assert _call(client, auth, "draft_edit", **ref, lines=[{"line_number": 1, "fields": {
            "material_id": "FIT-A", "material_status": "confirmed"}}]).json()["error"]["code"] == -32602
        saved = value("draft_edit", **ref, **payload)
        assert saved["revision"] == card["revision"] + 1
        assert saved["draft"]["supplier"] == "Corrected Synthetic"
        assert saved["draft"]["number"] == "CHAT-7"
        assert saved["draft"]["items"][0]["gross_mass"] == "12.5"
        assert not saved["draft"]["items"][0].get("material_id")
        assert saved["approved_revision"] is None
        assert value("draft_read", document_id=document_id) == saved
        assert result("draft_edit", **ref, **payload)["isError"]
        assert result("draft_catalog_match", line_number=1, **ref)["isError"]

        def now():
            return {"document_id": document_id, "revision": saved["revision"]}
        # Lines the recognition missed are appended without a 1C code; surplus lines are removed.
        assert result("draft_edit", **now(), add_lines=[{"quantity": "1"}])["isError"]
        assert result("draft_edit", **now(), delete_lines=[2])["isError"]
        assert result("draft_edit", **now(), delete_lines=[1], lines=[
            {"line_number": 1, "fields": {"quantity": "3"}}])["isError"]
        assert _call(client, auth, "draft_edit", **now(), add_lines=[{
            "name": "Муфта", "material_id": "FIT-A"}]).json()["error"]["code"] == -32602
        assert value("draft_read", document_id=document_id) == saved
        saved = value("draft_edit", **now(), add_lines=[{"name": "Муфта", "unit": "шт", "quantity": "2"}])
        assert [row["name"] for row in saved["draft"]["items"]][1:] == ["Муфта"]
        assert not saved["draft"]["items"][1].get("material_id") and not saved["exchange1c_ready"]
        saved = value("draft_edit", **now(), delete_lines=[1])
        assert [row["name"] for row in saved["draft"]["items"]] == ["Муфта"]
        original = {key: value for key, value in card["draft"]["items"][0].items()
                    if key not in {"material_id", "material_status"}}
        saved = value("draft_edit", **now(), delete_lines=[1], add_lines=[original])
        assert [row["name"] for row in saved["draft"]["items"]] == [original["name"]]
        path = f"{BASE}/api/invoices/{document_id}"
        client.post(path + "/approve", headers=auth,
                    json={"revision": saved["revision"], "confirmed": True}).raise_for_status()
        assert result("draft_edit", document_id=document_id, revision=saved["revision"], **payload)["isError"]


def test_chat_edit_rejects_approval_between_read_and_write(tmp_path, net_on, monkeypatch):
    from starlette.concurrency import run_in_threadpool
    from app.main import app
    from app.net import invoice_chat

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    _, _, auth = _agent("qa-chat-approval-race", _department("Chat Approval Race", "supply"))
    with TestClient(app) as client:
        listing = BASE + "/api/invoices"
        created = client.post(listing, headers={**auth, "Content-Type": "image/png"},
                              content=_photo()).raise_for_status().json()
        document_id = created["id"]
        path = f"{listing}/{document_id}"
        draft = {"number": "RACE-1", "date": "2026-01-01", "supplier": "Original Synthetic",
                 "currency": "BYN", "total": "10", "items": [
                     {"name": "Фитинг", "unit": "шт", "quantity": "1", "unit_price": "10", "total": "10"}]}
        saved = client.put(path, headers=auth, json={"revision": created["revision"], "draft": draft}
                           ).raise_for_status().json()
        revision = saved["revision"]
        assert saved["approved_revision"] is None
        original_get = invoice_chat._get
        approvals = []

        async def approve_after_chat_read(inner, invoice_path, **kwargs):
            snapshot = await original_get(inner, invoice_path, **kwargs)
            assert invoice_path == f"/api/invoices/{document_id}"
            assert snapshot["approved_revision"] is None
            approved = await run_in_threadpool(client.post, path + "/approve", headers=auth,
                                               json={"revision": revision, "confirmed": True})
            approvals.append(approved.raise_for_status().json())
            return snapshot

        with monkeypatch.context() as patch:
            patch.setattr(invoice_chat, "_get", approve_after_chat_read)
            result = _call(client, auth, "draft_edit", document_id=document_id, revision=revision,
                           header={"supplier": "Chat Must Not Overwrite"}).raise_for_status().json()["result"]
        assert len(approvals) == 1 and approvals[0]["approved_revision"] == revision
        assert result["isError"]
        assert "approved invoice" in result["content"][0]["text"]
        assert client.get(path, headers=auth).raise_for_status().json() == approvals[0]

        # Preserve the existing intentional human edit behavior.
        draft["supplier"] = "Human Revision"
        human_edit = client.put(path, headers=auth, json={"revision": revision, "draft": draft}
                                ).raise_for_status().json()
        assert human_edit["revision"] == revision + 1 and human_edit["approved_revision"] is None
        assert human_edit["draft"]["supplier"] == "Human Revision"


def test_cold_saved_catalog_status_and_search_are_independent(net_on, monkeypatch):
    """The existing production blob has no validation marker until replaced."""
    from app import invoice_catalog
    from app.main import app

    monkeypatch.setenv("SUPPLY_INVOICE_STORAGE", "database")
    dept = _department("Cold persisted catalog", "supply")
    _, _, auth = _agent("cold-persisted-catalog", dept)
    with SessionLocal() as session:
        department = session.get(Department, dept)
        tenant = invoices.invoice_tenant(dept, department.created_at)
    store = invoices.DatabaseInvoiceStorage(invoices.db.engine, tenant)
    store.write(store.catalog, _catalog("COLD-5810"))
    assert not store.catalog_version_validated(store.catalog_version())

    entered, release = Event(), Event()
    loads = []
    original = invoice_catalog.load_catalog

    def paused(workbook):
        loads.append(1)
        entered.set()
        assert release.wait(6), "status was unable to return while the index worker was blocked"
        return original(workbook)

    monkeypatch.setattr(invoice_catalog, "load_catalog", paused)
    catalog, status = BASE + "/api/catalog", BASE + "/api/status"
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=4) as requests:
        try:
            response = requests.submit(client.get, status, headers=auth)
            assert entered.wait(2)
            checking = response.result(timeout=2).raise_for_status().json()
            assert checking["available"] and not checking["catalog_loaded"] and checking["catalog_pending"]
            result = _call(client, auth, "catalog_status").raise_for_status().json()["result"]
            assert json.loads(result["content"][0]["text"]) == {"catalog_loaded": False, "status": "checking"}
            assert client.get(BASE + "/api/invoices", headers=auth).raise_for_status().json()["invoices"] == []
            pending = [requests.submit(client.get, catalog, headers=auth, params={"query": query})
                       for query in ("COLD-5810", "without any match 87346")]
            assert client.get("/health").raise_for_status().json()["ok"]
            assert client.get(status, headers=auth).raise_for_status().json()["catalog_pending"]
        finally:
            release.set()
        exact, empty = [search.result(timeout=4).raise_for_status().json()["candidates"] for search in pending]
        assert exact[0]["code"] == "COLD-5810" and "exact_code" in exact[0]["reasons"]
        assert empty == [] and len(loads) == 1
        assert client.get(status, headers=auth).raise_for_status().json()["catalog_loaded"] is True

        # A replaced, corrupt legacy blob cannot inherit the prior readiness.
        store.write(store.catalog, b"corrupt")
        assert client.get(catalog, headers=auth, params={"query": "COLD-5810"}).status_code == 503
        invalid = client.get(status, headers=auth).raise_for_status().json()
        assert not invalid["catalog_loaded"] and "catalog_pending" not in invalid

        # A newly validated blob can report ready after workspace recreation
        # even if indexing is still suspended. The prior corrupt result is stale.
        client.put(catalog, headers={**auth, "Content-Type": invoices.XLSX},
                   content=_catalog("VALIDATED-NEW")).raise_for_status()
        assert store.catalog_version_validated(store.catalog_version())
        # Settle the upload-triggered warmup before creating a cold workspace.
        client.get(catalog, headers=auth, params={"query": "VALIDATED-NEW"}).raise_for_status()
        invoices._workspace.cache_clear()
        invoices._catalog_readers.pop((None, tenant, invoices.db.engine), None)
        entered.clear()
        release.clear()
        try:
            ready = requests.submit(client.get, status, headers=auth)
            assert entered.wait(2)
            metadata = ready.result(timeout=2).raise_for_status().json()
            assert metadata["catalog_loaded"] is True and "catalog_pending" not in metadata
        finally:
            release.set()
        assert client.get(catalog, headers=auth, params={"query": "VALIDATED-NEW"}).raise_for_status().json()["candidates"][0]["code"] == "VALIDATED-NEW"
