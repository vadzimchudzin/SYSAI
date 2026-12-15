"""Hub and chat use the same department catalog without sharing credentials."""
from io import BytesIO
import json

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app import accounts, config
from app.db import Department, SessionLocal, User
from app.net import access, agents, invoices


HUB_CATALOG = "/hub/integrations/supply-catalog"
PASSWORD = "synthetic-password"


def _identity(name, mode):
    accounts.create_user(name, PASSWORD, "user", "test")
    with SessionLocal() as session:
        user_id = session.query(User.id).filter_by(username=name).scalar()
        department = Department(name=name, agent_workspace=mode)
        session.add(department)
        session.commit()
        department_id = department.id
    accounts.set_department(user_id, department_id)
    agent = agents.create(user_id, name, department_id)
    _, bearer = agents.exchange(agents.issue_code(agent.id))
    return user_id, {"Authorization": f"Bearer {bearer}"}


def _login(client, name):
    assert client.post("/login", data={"username": name, "password": PASSWORD}, follow_redirects=False).status_code == 303


def _workbook(code):
    workbook = Workbook()
    workbook.active.append(["Код", "Наименование", "Базовая ед. изм."])
    workbook.active.append([code, "Фитинг", "шт"])
    result = BytesIO()
    workbook.save(result)
    return result.getvalue()


def _rpc(client, bearer, method, **params):
    return client.post(invoices.PREFIX + "/mcp", headers=bearer,
                       json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def test_hub_and_signed_agent_share_only_their_supply_catalog(net_on, tmp_path, monkeypatch):
    from app.main import app

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SUPPLY_INVOICE_STORAGE", "database")
    user_id, bearer = _identity("qa-hub-supply-a", "supply")
    _, other_bearer = _identity("qa-hub-supply-b", "supply")
    _, plc_bearer = _identity("qa-hub-plc", "plc")
    with TestClient(app) as client:
        assert client.get(HUB_CATALOG, follow_redirects=False).headers["location"] == "/login"
        assert client.get(HUB_CATALOG, headers=bearer, follow_redirects=False).status_code == 303
        _login(client, "qa-hub-plc")
        assert HUB_CATALOG not in client.get("/hub").text
        assert client.get(HUB_CATALOG).status_code == 404
        assert _rpc(client, plc_bearer, "tools/list").status_code == 403
        _login(client, "qa-hub-supply-a")
        hub = client.get("/hub").raise_for_status().text
        assert HUB_CATALOG in hub and "Каталог товаров ОМТС" in hub and 'data-tags="mcp published"' in hub
        assert "Не загружен" in client.get(HUB_CATALOG).raise_for_status().text
        assert _rpc(client, {}, "tools/list").status_code == 401
        for auth, code in [(bearer, "FIT-QA-A"), (other_bearer, "FIT-QA-B")]:
            response = client.put(invoices.PREFIX + "/api/catalog", headers={**auth, "Content-Type": invoices.XLSX},
                                  content=_workbook(code))
            assert response.raise_for_status().json()["records"] == 1

        doc = client.get("/agents/api/config", headers=bearer).raise_for_status().json()["doc"]
        mcp = doc["harness_config"]["mcp_servers"][access.SUPPLY_INVOICE_MCP]
        assert mcp["url"].endswith(invoices.PREFIX + "/mcp")
        assert mcp["headers"]["Authorization"] == "Bearer ${SYSAI_AGENT_TOKEN}"
        tools = _rpc(client, bearer, "tools/list").raise_for_status().json()["result"]["tools"]
        assert {"catalog_status", "catalog_lookup"} <= {tool["name"] for tool in tools}
        call = _rpc(client, bearer, "tools/call", name="catalog_lookup", arguments={"query": "Фитинг"})
        match = json.loads(call.raise_for_status().json()["result"]["content"][0]["text"])
        assert [row["code"] for row in match["candidates"]] == ["FIT-QA-A"]
        assert "catalog_lookup" in doc["soul"]
        assert client.get(HUB_CATALOG, params={"query": "Фитинг", "department_id": 999}).status_code == 404
        page = client.get(HUB_CATALOG, params={"query": "Фитинг"}).raise_for_status()
        assert page.headers["cache-control"] == "no-store"
        assert "Доступен" in page.text and "FIT-QA-A" in page.text and "FIT-QA-B" not in page.text
        assert "Товары не найдены" in client.get(HUB_CATALOG, params={"query": "ZZZZZZZ"}).text
        assert "Введите не более 300 символов" in client.get(HUB_CATALOG, params={"query": "a" * 301}).text
        assert client.put(HUB_CATALOG, json={"tool": "draft_edit"}).status_code == 405

        _login(client, "qa-hub-supply-b")
        page = client.get(HUB_CATALOG, params={"query": "Фитинг"}).raise_for_status()
        assert "FIT-QA-B" in page.text and "FIT-QA-A" not in page.text
        dept = invoices.hub_catalog_department(user_id)
        hub_service = invoices._tenant_workspace(dept[2], "OCR is not available in the Hub")
        agent_service = invoices._tenant_workspace(dept[2], None)
        assert hub_service.state.catalog_reader is agent_service.state.catalog_reader


def test_hub_access_is_rechecked_and_storage_migration_is_respected(net_on, tmp_path, monkeypatch, client):
    from app.main import app

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    member_id, bearer = _identity("qa-hub-access", "supply")
    outside_id, _ = _identity("qa-hub-outside", "general")
    with SessionLocal() as session:
        outside_department = session.get(User, outside_id).department_id
    assert HUB_CATALOG in client.get("/hub").text  # admin needs no department membership
    assert "Выберите отдел" in client.get(HUB_CATALOG).raise_for_status().text

    _login(client, "qa-hub-access")
    tenant = invoices.hub_catalog_department(member_id)[2]
    monkeypatch.setattr(app.state, "invoice_legacy_blocked", {tenant}, raising=False)
    assert "Временно недоступен" in client.get(HUB_CATALOG).raise_for_status().text
    assert _rpc(client, bearer, "tools/list").status_code == 503

    accounts.set_department(member_id, outside_department)
    assert HUB_CATALOG not in client.get("/hub").text
    assert client.get(HUB_CATALOG).status_code == 404
    assert _rpc(client, bearer, "tools/list").status_code in (401, 403)


def test_superuser_must_select_one_active_supply_department(net_on, tmp_path, monkeypatch, client):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SUPPLY_INVOICE_STORAGE", "database")
    departments_by_name = {}
    for name, mode, code in [("qa-select-a", "supply", "ADMIN-SYNTH-A"), ("qa-select-b", "supply", "ADMIN-SYNTH-B"),
                             ("qa-select-plc", "plc", None), ("qa-select-inactive", "supply", None)]:
        user_id, bearer = _identity(name, mode)
        with SessionLocal() as session:
            department = session.get(Department, session.get(User, user_id).department_id)
            departments_by_name[name] = department.id
            if name.endswith("inactive"):
                department.active = False
                session.commit()
        if code:
            client.put(invoices.PREFIX + "/api/catalog", headers={**bearer, "Content-Type": invoices.XLSX},
                       content=_workbook(code)).raise_for_status()

    assert HUB_CATALOG in client.get("/hub").text
    calls = []
    real_call = invoices.hub_catalog_call

    async def tracked(*args):
        calls.append(args)
        return await real_call(*args)

    monkeypatch.setattr(invoices, "hub_catalog_call", tracked)
    choose = client.get(HUB_CATALOG, params={"query": "Фитинг"}).raise_for_status().text
    assert "Выберите отдел" in choose and "qa-select-a" in choose and "qa-select-b" in choose
    assert "qa-select-plc" not in choose and "qa-select-inactive" not in choose
    assert "catalog-query" not in choose and calls == []
    for name in ("qa-select-plc", "qa-select-inactive"):
        assert client.get(HUB_CATALOG, params={"department_id": departments_by_name[name]}).status_code == 404
    assert calls == []

    for suffix, foreign in (("a", "b"), ("b", "a")):
        selected_id = departments_by_name["qa-select-" + suffix]
        selected = client.get(HUB_CATALOG, params={"department_id": selected_id, "query": "Фитинг"})
        assert selected.headers["cache-control"] == "no-store"
        page = selected.raise_for_status().text
        assert f'<input type="hidden" name="department_id" value="{selected_id}">' in page
        assert f"ADMIN-SYNTH-{suffix.upper()}" in page and f"ADMIN-SYNTH-{foreign.upper()}" not in page
        assert [call[1] for call in calls] == ["catalog_status", "catalog_lookup"]
        assert all(call[0].startswith(f"{selected_id}-") for call in calls)
        calls.clear()
