"""Local, synthetic end-to-end checks of department agent authorization."""
import re

from fastapi.testclient import TestClient

from app import accounts
from app.db import Department, SessionLocal, User
from app.net import access, agents, hub, installer
from app.net.models import NetAgent, NetAgentToken


def _seed():
    with SessionLocal() as db:
        opo, supply = Department(name="ОПО"), Department(name="Снабжение")
        db.add_all([opo, supply])
        admin_id = db.query(User.id).filter_by(role="superuser").scalar()
        db.commit()
        return admin_id, opo.id, supply.id


def _employee(username, department=None):
    accounts.create_user(username, "synthetic-password", "user", "test")
    with SessionLocal() as db:
        user_id = db.query(User.id).filter_by(username=username).scalar()
    if department:
        accounts.set_department(user_id, department)
    return user_id


def _sign_in(browser, username):
    res = browser.post("/login", data={"username": username, "password": "synthetic-password"},
                       follow_redirects=False)
    assert res.headers["location"] == "/app"


def test_install_only_provisions_owned_department_and_does_not_reuse_foreign_code(client, net_on, monkeypatch):
    from app.main import app
    admin_id, opo_id, supply_id = _seed()
    own_id = _employee("qa-supply", supply_id)
    opo_user = _employee("qa-opo", opo_id)
    same_department_user = _employee("qa-colleague", supply_id)
    opo_agent = agents.create(opo_user, "opo-agent", opo_id)
    peer_agent = agents.create(same_department_user, "supply-colleague", supply_id)
    foreign_code = agents.issue_code(opo_agent.id)
    monkeypatch.setattr(installer, "exe", lambda _server, code: code.encode())
    with TestClient(app) as browser:
        _sign_in(browser, "qa-supply")
        page = browser.get("/agents")
        assert page.status_code == 200
        assert 'action="/agents/install"' in page.text and "Снабжение" in page.text
        assert "opo-agent" not in page.text and "supply-colleague" not in page.text
        for target in (opo_agent.id, peer_agent.id):
            assert browser.get(f"/agents/{target}").status_code == 404
            assert browser.get(f"/agents/{target}/setup.exe").status_code == 404
            assert browser.post(f"/agents/{target}/connect").status_code == 404
        rejected = browser.post("/agents/create", data={"department_id": opo_id}, follow_redirects=False)
        assert "error=" in rejected.headers["location"]
        result = browser.post("/agents/install", data={"department_id": opo_id, "user_id": admin_id,
                                                       "agent_id": opo_agent.id, "profile": "opo-lead"})
        assert result.status_code == 200 and result.headers["Cache-Control"] == "no-store"
        match = re.search(r'/agents/(\d+)/setup.exe\?code=([A-Z2-9-]+)', result.text)
        assert match
        agent_id, code = int(match[1]), match[2]
        with SessionLocal() as db:
            mine = db.get(NetAgent, agent_id)
            assert (mine.user_id, mine.department_id) == (own_id, supply_id)
        assert browser.get(match[0]).content == code.encode()
        assert browser.get(f"/agents/{agent_id}/setup.exe?code={foreign_code}").status_code == 404
        assert browser.get(f"/agents/download/SYSAI-Setup.exe?code={foreign_code}").status_code == 404
        assert browser.post(f"/admin/users/{own_id}/department", data={"department_id": opo_id}).status_code == 403
        bootstrap = browser.post("/agents/api/connect", json={"code": code, "department_id": opo_id,
                                                               "workspace": {"mode": "plc"}})
        assert bootstrap.status_code == 200
        config = browser.get("/agents/api/config", headers={"Authorization": f"Bearer {bootstrap.json()['token']}"})
        assert config.status_code == 200
        doc = config.json()["doc"]
        assert doc["department_id"] == supply_id
        assert doc["workspace"] == {"mode": "supply", "capabilities": ["invoices"]}
        assert doc["profile"]["code"] == "supply"
        assert doc["rules"]["supply_local"] == {
            "approval": "documents-v2", "spillover_read": "own-profile-v1", "commands": ["pwd", "Get-Location", "ver"],
        }
        assert doc["rules"]["edits"]["auto"] == "off"
        assert doc["rules"]["data"]["projects"] == "none"
        assert browser.post("/agents/install").status_code == 200
        with SessionLocal() as db:
            assert db.query(NetAgent).filter_by(user_id=own_id).count() == 1


def test_transfer_revokes_token_and_existing_bootstrap_code(client, net_on):
    from app.main import app
    _, opo_id, supply_id = _seed()
    uid = _employee("qa-transfer", opo_id)
    old_agent = agents.create(uid, "move-employee", opo_id)
    _, token = agents.exchange(agents.issue_code(old_agent.id))
    old_headers = {"Authorization": f"Bearer {token}"}
    spare = agents.issue_code(old_agent.id)
    before = client.get("/agents/api/config", headers=old_headers).json()["doc"]
    assert before["workspace"] == {"mode": "plc", "capabilities": ["projects", "plc"]}
    assert before["profile"]["code"] == "opo-engineer"
    with TestClient(app) as user:
        _sign_in(user, "qa-transfer")
        assert user.get(f"/agents/{old_agent.id}").status_code == 200
        changed = client.post(f"/admin/users/{uid}/department", data={"department_id": supply_id}, follow_redirects=False)
        assert changed.status_code == 303 and "msg=" in changed.headers["location"]
        assert user.get(f"/agents/{old_agent.id}").status_code == 404
        assert "move-employee" not in user.get("/agents").text
        assert user.post(f"/agents/{old_agent.id}/connect").status_code == 404
        assert user.post("/agents/api/connect", json={"code": spare}).status_code == 400
        for url in ("/agents/api/config", "/agents/api/hub/manifest", "/v1/models"):
            assert user.get(url, headers=old_headers).status_code == 401
        assert user.post("/mcp", headers=old_headers, json={}).status_code == 401
        assert user.post("/agents/install").status_code == 200
    assert client.get(f"/agents/{old_agent.id}").status_code == 200  # administrator can still manage it
    with SessionLocal() as db:
        assert db.query(NetAgentToken).filter_by(agent_id=old_agent.id, revoked_at=None).count() == 0


def test_rename_changes_signed_workspace_revision_and_archive_denies_runtime(client, net_on):
    _, _, supply_id = _seed()
    uid = _employee("qa-renamed", supply_id)
    agent = agents.create(uid, "opo-lookalike", supply_id)
    _, token = agents.exchange(agents.issue_code(agent.id))
    headers = {"Authorization": f"Bearer {token}"}
    first = client.get("/agents/api/config", headers=headers).json()["doc"]
    with SessionLocal() as db:
        db.get(Department, supply_id).name = "QA general"
        db.commit()
    second = client.get("/agents/api/config", headers=headers).json()["doc"]
    assert first["rev"] != second["rev"]
    assert second["department_id"] == supply_id
    assert second["workspace"] == {"mode": "general", "capabilities": []}
    with SessionLocal() as db:
        db.get(Department, supply_id).active = False
        db.commit()
    assert client.get("/agents/api/config", headers=headers).status_code == 401


def test_hub_runtime_catalog_and_direct_archive_enforce_membership(client, net_on):
    admin_id, opo_id, supply_id = _seed()
    uid = _employee("qa-supply-hub", supply_id)
    agent = agents.create(uid, "supply-hub")
    _, token = agents.exchange(agents.issue_code(agent.id))
    headers = {"Authorization": f"Bearer {token}"}
    admin = {"id": admin_id, "username": "sysai", "role": "superuser"}
    for name, dept in (("qa-opo-skill", opo_id), ("qa-supply-skill", supply_id), ("plc-project", None)):
        skill = f"---\nname: {name}\ndescription: Synthetic test skill\nversion: 1.0.0\n---\n# QA skill\n"
        hub.submit({hub.SKILL_DOC: skill}, user=admin, department_id=dept, review=True)
        hub.publish(name, "1.0.0", admin)
    manifest = client.get("/agents/api/hub/manifest", headers=headers).json()
    assert {item["name"] for item in manifest["skills"]} == {"qa-supply-skill"}
    for denied in ("qa-opo-skill", "plc-project"):
        assert client.get(f"/agents/api/hub/skills/{denied}/1.0.0.zip", headers=headers).status_code == 404
    assert client.get("/agents/api/hub/skills/qa-supply-skill/1.0.0.zip", headers=headers).status_code == 200
    assert access.rules_for(agent.id)["plc"]["hosts"] == []

    from app.main import app
    with TestClient(app) as browser:
        _sign_in(browser, "qa-supply-hub")
        page = browser.get("/hub")
        assert page.status_code == 200
        assert "qa-supply-skill" in page.text and "qa-opo-skill" not in page.text
        assert browser.get("/hub/qa-opo-skill").status_code == 404
        assert browser.get("/hub/qa-opo-skill/1.0.0.zip").status_code == 404
        assert browser.get("/hub/bundled/plc-kit.zip").status_code == 404
        assert browser.post("/hub/bundled/plc-kit/install").status_code == 404


def test_admin_workspace_edit_updates_an_implicit_profile_without_reenrollment(client, net_on):
    _, opo_id, _ = _seed()
    owner = _employee("qa-workspace", opo_id)
    agent = agents.create(owner, "qa-workspace-agent")  # administrator-provisioned, no explicit profile
    _, token = agents.exchange(agents.issue_code(agent.id))
    auth = {"Authorization": f"Bearer {token}"}
    initial = client.get("/agents/api/config", headers=auth).json()["doc"]
    assert initial["profile"]["code"] == "opo-engineer"
    for selector, mode, profile in (("supply", "supply", "supply"), ("auto", "plc", "opo-engineer")):
        saved = client.post("/departments", data={"id": opo_id, "name": "ОПО", "active": "1", "agent_workspace": selector},
                            follow_redirects=False)
        assert saved.status_code == 303
        current = client.get("/agents/api/config", headers=auth).json()["doc"]
        assert current["rev"] != initial["rev"]
        assert current["workspace"]["mode"] == mode and current["profile"]["code"] == profile
        initial = current


def test_new_department_columns_upgrade_an_existing_database_without_backfilling(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import Session
    from app import db
    from app.net.models import NetAgentAccess

    legacy = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    try:
        with legacy.begin() as conn:
            conn.execute(text("""CREATE TABLE users (
                id INTEGER PRIMARY KEY, username VARCHAR(64) NOT NULL UNIQUE,
                display_name VARCHAR(120), password_hash VARCHAR(255) NOT NULL,
                role VARCHAR(20), status VARCHAR(20), created_at TIMESTAMP, decided_at TIMESTAMP,
                decided_by VARCHAR(64), last_login_at TIMESTAMP, consent_at TIMESTAMP, consent_version VARCHAR(20)
            )"""))
        db.Base.metadata.create_all(legacy)
        columns = {"users": "department_id", "departments": "agent_workspace", "net_agent_access": "workspace_default"}
        with legacy.begin() as conn:
            for table, column in columns.items():
                if table != "users":
                    conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
            conn.execute(text("INSERT INTO departments (id, name, active) VALUES (51, 'ОПО', TRUE)"))
            conn.execute(text("INSERT INTO users (id, username, password_hash, role, status) VALUES "
                              "(61, 'qa-legacy-admin', 'unchanged', 'superuser', 'approved'), "
                              "(62, 'qa-legacy-user', 'unchanged', 'user', 'approved')"))
            conn.execute(text("INSERT INTO net_agents (id, name, user_id, department_id) VALUES (71, 'legacy-agent', 62, 51)"))
            conn.execute(text("INSERT INTO net_agent_access (id, agent_id) VALUES (81, 71)"))
        for table, column in columns.items():
            assert column not in {c['name'] for c in inspect(legacy).get_columns(table)}
        monkeypatch.setattr(db, "engine", legacy)
        db.init_db()
        db.init_db()
        with Session(legacy) as session:
            admin, employee = session.get(User, 61), session.get(User, 62)
            department = session.get(Department, 51)
            assert admin.role == "superuser" and admin.status == "approved"
            assert employee.password_hash == "unchanged" and employee.department_id is None
            assert department.name == "ОПО" and department.agent_workspace is None
            assert session.get(NetAgentAccess, 81).workspace_default is False
            assert session.get(NetAgent, 71).department_id == department.id
            assert not agents.departments.permits(session, employee, session.get(NetAgent, 71))
    finally:
        legacy.dispose()


def test_transfer_can_install_when_both_department_names_have_the_same_slug_prefix(client, net_on):
    from app.main import app
    with SessionLocal() as db:
        old = Department(name="QA Department Alpha", agent_workspace="plc")
        new = Department(name="QA Department Beta", agent_workspace="supply")
        db.add_all([old, new])
        db.commit()
        old_id, new_id = old.id, new.id
    uid = _employee("qa-collision", old_id)
    first = agents.create(uid, self_service=True)
    with TestClient(app) as browser:
        _sign_in(browser, "qa-collision")
        client.post(f"/admin/users/{uid}/department", data={"department_id": new_id})
        assert browser.post("/agents/install", follow_redirects=False).status_code == 200
    with SessionLocal() as db:
        second = db.query(NetAgent).filter_by(user_id=uid, department_id=new_id).one()
        assert second.name != first.name


def test_admin_selects_supply_profile_for_department_and_employee_installs_with_internet(client, net_on):
    from app.main import app
    from app.net.models import NetAccessProfile

    with SessionLocal() as db:
        dept = Department(name="QA Purchasing")  # no known alias or separately configured workspace
        db.add(dept)
        db.commit()
        dept_id = dept.id
    manager = _employee("qa-purchasing-manager", dept_id)
    operator = _employee("qa-purchasing-operator", dept_id)
    configured = agents.create(manager, "qa-purchasing-manager")
    old = access.document(configured.id)["doc"]
    assert old["workspace"]["mode"] == "general"
    with SessionLocal() as db:
        supply_profile = db.query(NetAccessProfile.id).filter_by(code="supply").scalar()
    saved = client.post(f"/agents/{configured.id}/access", data={"department_id": dept_id, "profile_id": supply_profile},
                        follow_redirects=False)
    assert saved.status_code == 303 and "msg=" in saved.headers["location"]
    with SessionLocal() as db:
        assert db.get(Department, dept_id).agent_workspace == "supply"
    assert access.document(configured.id)["doc"]["rev"] != old["rev"]
    with TestClient(app) as browser:
        _sign_in(browser, "qa-purchasing-operator")
        page = browser.get("/agents")
        assert page.status_code == 200
        card = page.context["department_agent"]
        assert card["id"] == dept_id
        install = browser.post("/agents/install")
        code = re.search(r'/setup.exe\?code=([A-Z2-9-]+)', install.text)[1]
        result = browser.post("/agents/api/connect", json={"code": code})
        signed = browser.get("/agents/api/config", headers={"Authorization": f"Bearer {result.json()['token']}"}).json()
    assert access.verify(signed, access.public_key()["key"])
    doc = signed["doc"]
    assert doc["profile"]["code"] == "supply"
    assert doc["department_id"] == dept_id
    assert card["workspace"] == doc["workspace"] == {"mode": "supply", "capabilities": ["invoices"]}
    assert doc["rules"]["internet"]["mode"] == "all"
    assert doc["rules"]["chat"]["owner"] and doc["rules"]["commands"]["run"]
    assert doc["rules"]["folders"]["write"] == ["*"]
    assert "files_write" in doc["rules"]["mcp"]["sysai"]
    assert "plc-kit" not in doc["rules"]["mcp"] and doc["rules"]["plc"]["hosts"] == []
    assert doc["rules"]["files"]["write"] == ["Общее", "свой отдел"]
    assert doc["rules"]["data"]["projects"] == "none"
    with SessionLocal() as db:
        assert db.get(NetAgent, doc["agent_id"]).user_id == operator


def test_managed_supply_profile_upgrades_once_and_keeps_personal_and_admin_customizations(client, net_on):
    from app.net.models import NetAccessProfile

    _, _, dept_id = _seed()
    agent = agents.create(_employee("qa-supply-migration", dept_id), "qa-supply-migration")
    access.set_agent_access(agent.id, overrides={"internet": {"mode": "list", "sites": ["example.test"]}})
    with SessionLocal() as db:
        saved = db.query(NetAccessProfile).filter_by(code="supply").one()
        saved.rules, saved.version, saved.updated_by = access.normalize(access._SUPPLY_V1), 1, "SYSAI"
        db.commit()
    access.ensure_builtin()
    access.ensure_builtin()
    doc = access.document(agent.id)["doc"]
    assert doc["profile"]["version"] == 2 and doc["rules"]["commands"]["run"]
    assert doc["rules"]["internet"] == {"mode": "list", "sites": ["example.test"]}
    with SessionLocal() as db:
        saved = db.query(NetAccessProfile).filter_by(code="supply").one()
        assert saved.rules["internet"]["mode"] == "all"
        saved.rules, saved.version, saved.updated_by = access.normalize(access._SUPPLY_V1), 1, "qa-admin"
        db.commit()
    access.ensure_builtin()
    with SessionLocal() as db:
        saved = db.query(NetAccessProfile).filter_by(code="supply").one()
        assert saved.version == 1 and saved.rules["internet"]["mode"] == "off"


def test_supply_profile_on_admin_create_sets_workspace_but_employee_cannot_set_it(client, net_on):
    from app.main import app
    from app.net import departments

    with SessionLocal() as db:
        new_department = Department(name="QA Materials")
        db.add(new_department)
        db.commit()
        dept_id = new_department.id
    owner = _employee("qa-materials", dept_id)
    with TestClient(app) as browser:
        _sign_in(browser, "qa-materials")
        response = browser.post("/agents/create", data={"department_id": dept_id, "profile": "supply"},
                                follow_redirects=False)
        ordinary_id = int(response.headers["location"].split("?")[0].rsplit("/", 1)[1])
        assert access.document(ordinary_id)["doc"]["workspace"]["mode"] == "general"
    response = client.post("/agents/create", data={"user_id": owner, "name": "qa-managed-materials",
                           "department_id": dept_id, "profile": "supply"}, follow_redirects=False)
    assert response.status_code == 303 and "msg=" in response.headers["location"]
    assert access.document(ordinary_id)["doc"]["workspace"]["mode"] == "supply"
    assert access.document(ordinary_id)["rules"]["internet"]["mode"] == "all"
    for name in ("ОМТС", "ОТМС", "omts", "Отдел материально-технического снабжения (ОМТС)",
                 "  ОТДЕЛ  МАТЕРИАЛЬНО ‑ ТЕХНИЧЕСКОГО  СНАБЖЕНИЯ ( ОТМС )  "):
        assert departments.workspace_for_name(name)["mode"] == "supply"
    assert departments.workspace_for_name("Другой отдел (ОМТС)")["mode"] == "general"


def test_invoice_chat_tool_follows_canonical_department_without_inline_credentials(client, net_on, monkeypatch):
    from app.invoice_service import PHOTO_TYPES
    from app.net import departments

    monkeypatch.setattr(access, "agents_server", lambda: "")
    origin = "https://example.test/deployment"
    with SessionLocal() as db:
        supply = Department(name="QA Canonical Supply", agent_workspace="supply")
        plc = Department(name="QA Canonical PLC", agent_workspace="plc")
        general = Department(name="QA Canonical General", agent_workspace="general")
        db.add_all([supply, plc, general])
        db.commit()
        supply_id, plc_id, general_id = supply.id, plc.id, general.id
    uid = _employee("qa-invoice-chat", supply_id)
    agent = agents.create(uid, self_service=True)
    before = access.document(agent.id, origin + "/")["doc"]
    mcp = before["harness_config"]["mcp_servers"][access.SUPPLY_INVOICE_MCP]
    assert mcp == {"url": origin + "/agents/api/supply/mcp", "timeout": 200,
                   "headers": {"Authorization": "Bearer ${SYSAI_AGENT_TOKEN}",
                               "User-Agent": "sysai-agent/0.4 (+https://github.com/vadzimchudzin/SYSAI)"}}
    guidance = before["soul"].split("## Накладные отдела снабжения", 1)[1]
    assert "Никогда не проси пользователя назвать ID" in guidance
    assert "возьми document_id из" in guidance and "draft_read" in guidance
    formats = re.search(r"загрузить фото \(([^)]*)\)", guidance)
    assert formats and set(formats[1].split(", ")) == set(PHOTO_TYPES) == {"JPEG", "PNG"}
    assert "PDF" not in guidance
    assert "Не подтверждай" in guidance
    assert all(name in guidance for name in ("SYSAI_INVOICE_BATCH_ID", "SYSAI_INVOICE_DOCUMENT_ID",
                                             "batch_read", "catalog_status", "draft_catalog_match", "draft_edit"))
    assert "mcp__supply_invoices__draft_catalog_match" in guidance and "tool_search" in guidance
    assert "не запускай код или терминал" in guidance and "к системному администратору" in guidance
    assert access.document(agent.id, "https://other.example.test")["rev"] != before["rev"]

    # Even an explicitly assigned Supply profile cannot offer invoice chat tools outside the Supply department.
    profile_id = next(p["id"] for p in access.profiles() if p["code"] == "supply")
    for department_id, mode in ((plc_id, "plc"), (general_id, "general")):
        moved = client.post(f"/admin/users/{uid}/department", data={"department_id": department_id}, follow_redirects=False)
        assert moved.status_code == 303
        stale = access.document(agent.id, origin)["doc"]
        assert stale["rev"] != before["rev"]
        assert access.SUPPLY_INVOICE_MCP not in stale["harness_config"]["mcp_servers"]
        current = agents.create(uid, self_service=True)
        access.set_agent_access(current.id, profile_id, by="test-admin")
        doc = access.document(current.id, origin)["doc"]
        assert doc["workspace"]["mode"] == mode
        assert access.SUPPLY_INVOICE_MCP not in doc["harness_config"]["mcp_servers"]
        assert "Не подтверждай" not in doc["soul"]
    assert access._supply_invoice_mcp(departments.workspace_for_name("ОМТС"), "") is None


def test_sales_department_gets_its_own_profile_with_internet_and_admin_can_select_it(client, net_on):
    from app.net.models import NetAccessProfile

    with SessionLocal() as db:
        sales, other = Department(name="Коммерческий отдел"), Department(name="QA Tenders")
        db.add_all([sales, other])
        db.commit()
        sales_id, other_id = sales.id, other.id
    names = {p["code"]: p["name"] for p in access.profiles()}
    assert names["sales"] == "Коммерческий отдел"
    seller = _employee("qa-seller", sales_id)
    agent = agents.create(seller, "qa-seller")
    doc = access.document(agent.id)["doc"]
    assert doc["workspace"] == {"mode": "sales", "capabilities": ["tenders"]}
    assert doc["profile"]["code"] == "sales"
    assert doc["rules"]["internet"]["mode"] == "all"
    assert doc["rules"]["data"]["projects"] == "none"
    assert "plc-kit" not in doc["rules"]["mcp"] and doc["rules"]["plc"]["hosts"] == []
    assert "Excel" in doc["rules"]["programs"] and "supply_local" not in doc["rules"]

    manager = _employee("qa-tenders-manager", other_id)
    configured = agents.create(manager, "qa-tenders-manager")
    assert access.document(configured.id)["doc"]["workspace"]["mode"] == "general"
    with SessionLocal() as db:
        sales_profile = db.query(NetAccessProfile.id).filter_by(code="sales").scalar()
    saved = client.post(f"/agents/{configured.id}/access", data={"department_id": other_id, "profile_id": sales_profile},
                        follow_redirects=False)
    assert saved.status_code == 303
    with SessionLocal() as db:
        assert db.get(Department, other_id).agent_workspace == "sales"
    doc = access.document(configured.id)["doc"]
    assert doc["profile"]["code"] == "sales" and doc["workspace"]["mode"] == "sales"
    assert doc["rules"]["internet"]["mode"] == "all"
