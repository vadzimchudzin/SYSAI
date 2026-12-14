"""Access of agents only in the settings of SYSAI (docs/opo/TASKS.md, stage 2): profiles, exceptions, the signed
document and the Hermes configuration made of it; every section forbids what it should."""
import copy

from app import config
from app.db import SessionLocal, User
from app.net import access, agents, journal
from app import ui_icons
from app.net.models import NetAccessProfile, NetAgentAccess


def _profile(code):
    with SessionLocal() as s:
        return s.query(NetAccessProfile).filter(NetAccessProfile.code == code).one()


def test_builtin_profiles_and_the_hermes_configuration(client, net_agent):
    codes = {p["code"] for p in access.profiles()}
    assert {"opo-engineer", "opo-lead", "to", "viewer"} <= codes
    doc = access.document(net_agent["id"], "https://sysai.example")
    assert doc["profile"]["code"] == "opo-engineer"
    hermes = doc["doc"]["harness_config"]
    assert hermes["approvals"]["mode"] == "off"  # no confirmations: what is not allowed is forbidden
    assert set(access.ALWAYS_DENY) <= set(hermes["approvals"]["deny"])
    # one model for the whole conversation (a model that changes between requests reads nothing from the cache)
    assert hermes["model"]["base_url"] == "https://sysai.example/v1" and hermes["model"]["default"] == "sysai/mid"
    assert "auto" in doc["rules"]["models"]["tiers"]  # sysai/auto stays allowed: chosen in the profile or the window
    # the size of a conversation is its cost: squeezed at a count of tokens said outright, big results go to a file
    assert hermes["compression"] == {"enabled": True, "threshold_tokens": access.COMPRESS_AT} and access.COMPRESS_AT < 272_000
    assert hermes["tool_budget"] == {"mcp_result_size_chars": 20000} and hermes["tool_output"] == {"max_bytes": 20000}
    # the schemas of MCP tools on demand on every Hermes alike; «on» is a string in YAML, not a boolean
    assert hermes["tools"] == {"tool_search": {"enabled": "on"}} and 'enabled: "on"' in access.to_yaml(hermes)
    assert access.hermes_note({"hermes": "0.22.1"}) == "" and access.hermes_note({}) == "" and access.hermes_note(None) == ""
    assert "hermes update" in access.hermes_note({"hermes": "0.19.4"}) and "новее" in access.hermes_note({"hermes": "0.31.0"})
    # the helpers carry the token themselves: a helper refused with 401 is a conversation never squeezed
    assert {hermes["auxiliary"][k]["api_key"] for k in ("compression", "vision")} == {"${SYSAI_AGENT_TOKEN}"}
    assert hermes["delegation"]["max_iterations"] == 60 and hermes["delegation"]["max_summary_chars"] == 8000
    # who asks is told to the gateway (the trace); the helpers of Hermes get tiers with models of their own, not Jev
    assert hermes["delegation"]["request_overrides"]["extra_body"] == {"sysai": {"role": "workers"}}
    assert hermes["auxiliary"]["compression"]["model"] == "sysai/cheap"
    assert hermes["auxiliary"]["vision"]["model"] == "sysai/vision"
    assert hermes["auxiliary"]["vision"]["extra_body"] == {"sysai": {"role": "vision"}}
    assert hermes["mcp_servers"]["sysai"]["url"] == "https://sysai.example/mcp"
    assert hermes["delegation"]["model"] == "sysai/cheap" and hermes["delegation"]["max_spawn_depth"] == 1
    # allowed servers that are not in the hub would never start: only SYSAI and the delivered hub servers are there
    assert set(hermes["mcp_servers"]) == {"sysai"} and {"plc-kit", "machine-expert", "cad"} <= set(doc["rules"]["mcp"])
    assert hermes["skills"]["external_dirs"] and hermes["skills"]["create_dir"]
    assert "sya_" not in str(hermes)  # the token never sits in the configuration
    yaml = access.to_yaml(hermes)
    assert 'mode: "off"' in yaml and "mcp_servers:" in yaml


def test_the_document_is_signed_and_damage_is_noticed(client, net_agent):
    signed = client.get("/agents/api/config", headers=net_agent["headers"]).json()
    key = client.get("/agents/api/public-key").json()
    assert key["alg"] == "Ed25519" and signed["key_id"] == key["key_id"]
    assert access.verify(signed, key["key"])
    forged = copy.deepcopy(signed)
    forged["doc"]["rules"]["commands"]["deny"] = []
    assert not access.verify(forged, key["key"])


def test_a_profile_change_reaches_the_agent_as_a_new_revision(client, net_agent):
    before = access.document(net_agent["id"])
    profile = _profile("opo-engineer")
    form = {"name": profile.name, "description": "", "commands_run": "on", "commands_deny": "git push --force*",
            "folders_read": "D:\\ОПО", "folders_write": "D:\\ОПО\\Проекты", "folders_deny": "", "programs": "Excel",
            "mcp": "sysai: whoami, hub_search\nplc-kit: *", "data_projects": "own", "data_to_base": "read",
            "data_tags": "write", "internet_mode": "off", "internet_sites": "", "tier_cheap": "on", "tier_mid": "on",
            "budget_day_usd": "2", "budget_project_usd": "0", "schedule": "каждые 15 минут | Новые пакеты ТО",
            "chat_owner": "on", "chat_others": "", "skills_departments": "*", "skills_propose": "on"}
    r = client.post(f"/agents/access/{profile.id}", data=form, follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    after = access.document(net_agent["id"])
    assert after["rev"] != before["rev"] and after["profile"]["version"] == before["profile"]["version"] + 1
    rules = after["rules"]
    assert rules["mcp"] == {"sysai": ["whoami", "hub_search"], "plc-kit": ["*"]}
    assert rules["models"] == {"tiers": ["cheap", "mid"], "budget_day_usd": 2.0, "budget_project_usd": 0.0,
                              "main": "mid", "workers": "cheap", "auto_cost": "low"}
    assert rules["schedule"] == [{"when": "каждые 15 минут", "task": "Новые пакеты ТО"}]
    assert rules["internet"]["mode"] == "off"
    assert client.post("/agents/api/heartbeat", headers=net_agent["headers"], json={}).json()["access_rev"] == after["rev"]
    page = client.get("/agents/access").text
    assert "Инженер ОПО" in page and "Наблюдатель" in page


def test_personal_exceptions_and_never_more_than_the_person(client, net_agent):
    r = client.post(f"/agents/{net_agent['id']}/access", data={"profile_id": _profile("opo-lead").id,
                    "overrides": '{"models": {"budget_day_usd": 7}, "data": {"projects": "all"}}',
                    "department_id": net_agent["department_id"]}, follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    rules = access.rules_for(net_agent["id"])
    assert rules["models"]["budget_day_usd"] == 7.0 and rules["models"]["tiers"]  # the rest of the section stays
    assert rules["data"]["projects"] == "all"  # the person is a superuser
    bad = client.post(f"/agents/{net_agent['id']}/access", data={"overrides": "{not json"}, follow_redirects=False)
    assert "error=" in bad.headers["location"]
    unknown = client.post(f"/agents/{net_agent['id']}/access", data={"overrides": '{"root": true}'}, follow_redirects=False)
    assert "error=" in unknown.headers["location"]
    with SessionLocal() as s:
        user = s.get(User, net_agent["user_id"])
        user.department_id = net_agent["department_id"]
        user.role = "user"
        s.commit()
    assert access.rules_for(net_agent["id"])["data"]["projects"] == "department"


def test_command_folder_and_tool_checks():
    folders = {"read": ["D:\\ОПО", "D:\\ТО"], "write": ["D:\\ОПО\\Проекты"], "deny": ["C:\\Windows", "C:\\Program Files"]}
    rules = access.cap_by_person(access.normalize({**access.BUILTIN[0][3], "folders": folders}), "user")
    assert access.command_denied(rules, "git status") == ""
    assert access.command_denied(rules, "git push --force origin main") == "git push --force*"
    assert access.command_denied(rules, "FORMAT  D: /q")  # always forbidden, any case and spacing
    viewer = access.cap_by_person(access.normalize(access.BUILTIN[3][3]), "user")
    assert access.command_denied(viewer, "dir") == "*"
    assert access.path_allowed(rules, "d:/ОПО/Проекты/Линия 1/main.st", write=True)
    assert access.path_allowed(rules, "D:\\ТО\\Пакет 3\\схема.pdf")
    assert not access.path_allowed(rules, "D:\\ТО\\Пакет 3\\схема.pdf", write=True)
    assert not access.path_allowed(rules, "C:\\Windows\\System32\\drivers\\etc\\hosts")
    assert not access.path_allowed(rules, "D:\\ОПО-чужое\\x.txt")
    # «..» is collapsed as on the computer: no way out of an allowed folder into a forbidden one
    assert not access.path_allowed(rules, "D:\\ОПО\\Проекты\\..\\..\\Windows\\win.ini")
    assert not access.path_allowed(rules, "d:/ОПО/Проекты/../../ТО/Пакет 3/схема.pdf", write=True)
    assert access.path_allowed(rules, "D:\\ОПО\\Проекты\\Линия 1\\..\\Линия 2\\main.st", write=True)
    assert access.tool_allowed(rules, "plc-kit", "anything") and not access.tool_allowed(viewer, "plc-kit", "parse")
    assert access.tool_allowed(viewer, "sysai", "whoami") and not access.tool_allowed(viewer, "sysai", "people")


def test_the_signing_key_follows_the_secret(monkeypatch):
    first = access.public_key()["key"]
    monkeypatch.setattr(config, "SECRET_KEY", "another-secret")
    assert access.public_key()["key"] != first


def test_profiles_can_be_added_and_only_unused_custom_ones_deleted(client, net_agent):
    r = client.post("/agents/access/new", data={"name": "Пусконаладка", "code": "opo-commissioning", "copy": "opo-engineer"},
                    follow_redirects=False)
    assert r.status_code == 303
    custom = _profile("opo-commissioning")
    assert custom.rules["mcp"].get("plc-kit") == ["*"] and not custom.builtin
    builtin = _profile("viewer")
    r = client.post(f"/agents/access/{builtin.id}", data={"delete": "1"}, follow_redirects=False)
    assert "error=" in r.headers["location"]
    access.set_agent_access(net_agent["id"], custom.id, {})
    r = client.post(f"/agents/access/{custom.id}", data={"delete": "1"}, follow_redirects=False)
    assert "error=" in r.headers["location"]
    access.set_agent_access(net_agent["id"], _profile("opo-engineer").id, {})
    client.post(f"/agents/access/{custom.id}", data={"delete": "1"})
    with SessionLocal() as s:
        assert s.query(NetAccessProfile).filter(NetAccessProfile.code == "opo-commissioning").count() == 0


def test_tier_models_are_set_for_the_whole_network(client, net_agent):
    r = client.post("/agents/access/settings", data={"model_cheap": "openai/gpt-4o-mini", "model_mid": "", "model_strong": "",
                                                     "model_vision": "", "mcp_per_minute": "60", "hub_hosts": "sysat.by"},
                    follow_redirects=False)
    assert r.status_code == 303
    from app.net import gateway
    assert gateway.model_for("cheap") == "openai/gpt-4o-mini"
    assert gateway.model_for("mid") == gateway.DEFAULT_MODELS["mid"]
    assert gateway.model_for("vision") == gateway.VISION_DEFAULT  # the vision model of SYSAI
    bad = client.post("/agents/access/settings", data={"model_cheap": "bad model; rm"}, follow_redirects=False)
    assert "error=" in bad.headers["location"]
    assert agents  # the module is used by the fixture


def test_sysai_auto_in_a_profile(client, net_agent):
    profile = _profile("opo-engineer")
    form = {"name": profile.name, "description": "", "commands_deny": "", "folders_read": "", "folders_write": "",
            "folders_deny": "", "programs": "", "mcp": "sysai: whoami", "data_projects": "own", "data_to_base": "none",
            "data_tags": "none", "internet_mode": "off", "internet_sites": "", "tier_mid": "on", "tier_auto": "on",
            "model_main": "auto", "model_workers": "mid", "auto_cost": "medium", "budget_day_usd": "1",
            "budget_project_usd": "0", "schedule": "", "chat_owner": "on", "chat_others": "", "skills_departments": "*"}
    assert client.post(f"/agents/access/{profile.id}", data=form, follow_redirects=False).status_code == 303
    rules = access.rules_for(net_agent["id"])["models"]
    assert (rules["tiers"], rules["main"], rules["workers"], rules["auto_cost"]) == (["mid", "auto"], "auto", "mid", "medium")
    hermes = access.document(net_agent["id"])["doc"]["harness_config"]
    assert hermes["model"]["default"] == "sysai/auto"
    assert hermes["auxiliary"]["compression"]["model"] == "sysai/mid" and hermes["auxiliary"]["vision"]["model"] == "sysai/mid"
    # Jev picks among the models of the other tiers: without a text tier sysai/auto goes away
    alone = access.normalize({"models": {"tiers": ["vision", "auto"], "main": "auto", "auto_cost": "lots"}})["models"]
    assert alone["tiers"] == ["vision"] and alone["auto_cost"] == "low"
    page = client.get("/agents/access").text
    assert "sysai/auto" in page and 'name="auto_cost"' in page and 'name="model_auto"' not in page


def test_the_level_of_the_plc_agent_is_pinned_in_a_profile(client, net_agent):
    """Owner 07.12: the PLC agent takes the level by the stage and the project (hub/seed/plc-kit/plcmodel.py); the
    administrator pins one in the profile, and it reaches the computer in the signed rules."""
    profile = _profile("opo-engineer")
    form = {"name": profile.name, "description": "", "commands_deny": "", "folders_read": "", "folders_write": "",
            "folders_deny": "", "programs": "", "mcp": "sysai: whoami", "data_projects": "own", "data_to_base": "none",
            "data_tags": "none", "internet_mode": "off", "internet_sites": "", "tier_mid": "on", "tier_strong": "on",
            "model_main": "mid", "model_workers": "mid", "auto_cost": "low", "budget_day_usd": "1",
            "budget_project_usd": "0", "schedule": "", "chat_owner": "on", "chat_others": "", "skills_departments": "*"}
    # not pinned: the key is absent, the agent chooses by itself
    assert "plc_tier" not in access.normalize(access.BUILTIN[0][3])["models"]
    assert client.post(f"/agents/access/{profile.id}", data={**form, "model_plc": ""}, follow_redirects=False).status_code == 303
    assert "plc_tier" not in access.rules_for(net_agent["id"])["models"]
    page = client.get("/agents/access").text
    assert 'name="model_plc"' in page and "по этапу и проекту" in page

    assert client.post(f"/agents/access/{profile.id}", data={**form, "model_plc": "strong"}, follow_redirects=False).status_code == 303
    assert access.rules_for(net_agent["id"])["models"]["plc_tier"] == "strong"
    assert access.document(net_agent["id"])["doc"]["rules"]["models"]["plc_tier"] == "strong"
    assert '<option value="strong" selected>закрепить sysai/strong' in client.get("/agents/access").text

    # only a text level the profile allows can be pinned
    assert client.post(f"/agents/access/{profile.id}", data={**form, "model_plc": "cheap"}, follow_redirects=False).status_code == 303
    assert "plc_tier" not in access.rules_for(net_agent["id"])["models"]
    for bad in ("vision", "auto", "gpt", ["strong"], 1):
        models = access.normalize({"models": {"tiers": ["mid", "strong", "vision", "auto"], "main": "mid", "plc_tier": bad}})["models"]
        assert "plc_tier" not in models, bad


def test_the_character_of_the_agents_soul(client, net_agent):
    from app.net import access, soul
    doc = access.document(net_agent["id"], "https://sysai.example")
    text = doc["doc"]["soul"]
    assert text.startswith("# opo-sysai") and "Ты — opo-sysai, агент сети SYSAI" in text and "## Отдел ОПО" in text
    page = client.get("/agents/access").text
    assert 'id="soul"' in page and 'name="common"' in page and "ОПО" in page
    r = client.post("/agents/access/soul", data={"common": "Отвечай коротко.", "dept_name_0": "ОПО",
                                                 "dept_0": "Сначала сверяй адреса."}, follow_redirects=False)
    assert r.headers["location"].startswith("/agents/access?msg=") and r.headers["location"].endswith("#soul")
    after = access.document(net_agent["id"], "https://sysai.example")
    assert "Отвечай коротко." in after["doc"]["soul"] and "Сначала сверяй адреса." in after["doc"]["soul"]
    # how the tools are reached is not a matter of character: it stays whatever the text of the network is
    for soul_text in (text, after["doc"]["soul"]):
        assert "## Инструменты SYSAI" in soul_text and "tool_search" in soul_text and "не авторизуй" in soul_text
        assert "available_sources" in soul_text and "tool_describe" in soul_text and "tool_call" in soul_text
        assert "пустому поиску" in soul_text and "явную ошибку соединения/транспорта" in soul_text
        assert "mcp__plc_kit__plc_stage_update" in soul_text
        # the stage bar and the line with a real controller stay too: a saved text cannot forbid the tools SYSAI gives
        assert "## Ход работы и статусы" in soul_text and 'state: "work"' in soul_text and 'state: "done"' in soul_text
        assert "## Контроллер и симуляция" in soul_text and "simulation: true" in soul_text
        assert "«Сеть контроллеров»" in soul_text and "явного «да»" in soul_text
    assert "Не подключаешься к реальным контроллерам" not in text
    assert after["rev"] != doc["rev"] and soul.texts()["common"] == "Отвечай коротко."
    page = client.get(f"/agents/{net_agent['id']}").text
    assert "SOUL.md" in page and "Отвечай коротко." in page
    # without a department addition the section is not there
    client.post("/agents/access/soul", data={"common": "Отвечай коротко.", "dept_name_0": "ОПО", "dept_0": ""})
    assert "## Отдел" not in access.document(net_agent["id"])["doc"]["soul"]


def test_the_agent_sees_the_whole_computer_and_hermes_asks_before_acting(client, net_agent):
    engineer = access.cap_by_person(access.normalize(access.BUILTIN[0][3]), "user")
    viewer = access.cap_by_person(access.normalize(access.BUILTIN[3][3]), "user")
    for path in ("C:\\Users\\ivanov\\Desktop\\план.xlsx", "D:\\ТО\\Пакет 3\\схема.pdf", "\\\\nas\\share\\a.dwg"):
        assert access.path_allowed(engineer, path) and access.path_allowed(engineer, path, write=True), path
        assert access.path_allowed(viewer, path) and not access.path_allowed(viewer, path, write=True), path
    assert engineer["internet"]["mode"] == "all" and viewer["internet"]["mode"] == "off"
    narrow = access.normalize({"folders": {"read": ["*"], "write": ["*"], "deny": ["D:\\Бухгалтерия"]}})
    assert not access.path_allowed(narrow, "d:/бухгалтерия/2025.xlsx") and access.path_allowed(narrow, "D:\\Бух.txt")
    assert not access.path_allowed(access.normalize({"folders": {"read": ["*"], "deny": ["*"]}}), "C:\\a.txt")
    # Hermes asks the synchronizer before its own tools: what is open whole is not asked about
    hook = access.document(net_agent["id"], "https://sysai.example")["doc"]["harness_config"]["hooks"]["pre_tool_call"]
    assert hook == [{"command": "sysai-agent hook", "matcher": "terminal|execute_code|write_file|patch",
                     "timeout": access.HOOK_TIMEOUT, "fail_closed": True}]
    access.set_agent_access(net_agent["id"], overrides={"folders": {"read": ["D:\\ОПО"], "write": [], "deny": []},
                                                        "internet": {"mode": "list", "sites": ["se.com"]},
                                                        "commands": {"run": False}})
    hook = access.document(net_agent["id"])["doc"]["harness_config"]["hooks"]["pre_tool_call"][0]
    asked = hook["matcher"].split("|")
    assert {"read_file", "search_files", "web_search", "web_extract", "browser_.*", "vision_analyze",
            "process_manage", "computer_use", "terminal"} <= set(asked)
    assert access.to_yaml({"hooks": {"pre_tool_call": [hook]}}).count("fail_closed: true") == 1


def test_the_first_placeholder_folders_and_sites_give_way_once(client, net_agent):
    """Profiles made before the whole computer: a section nobody changed gets the new default; a changed one stays."""
    access.ensure_builtin()
    with SessionLocal() as s:
        for row in s.query(NetAccessProfile).filter(NetAccessProfile.builtin.is_(True)).all():
            first = access.FIRST_DEFAULTS.get(row.code) or {}
            rules = copy.deepcopy(row.rules)
            rules.update(copy.deepcopy(first))
            if row.code == "to":
                rules["internet"] = {"mode": "list", "sites": ["sysat.by", "мой-сайт.by"]}  # changed by a person
            row.rules, row.version = rules, 3
        s.commit()
    access.ensure_builtin()
    access.ensure_builtin()  # once: the second call changes nothing
    engineer, to, viewer = _profile("opo-engineer"), _profile("to"), _profile("viewer")
    assert engineer.rules["folders"] == {"read": ["*"], "write": ["*"], "deny": []} and engineer.version == 4
    assert engineer.rules["internet"]["mode"] == "all" and engineer.updated_by == "SYSAI"
    assert to.rules["folders"]["read"] == ["*"] and to.rules["internet"]["sites"] == ["sysat.by", "мой-сайт.by"]
    assert viewer.rules["folders"] == {"read": ["*"], "write": [], "deny": []} and viewer.rules["internet"]["mode"] == "off"


def test_the_signed_document_offers_the_synchronizer_to_update_to(client, net_agent):
    from app import settings_store
    from app.net import installer
    doc = access.document(net_agent["id"])
    offer = doc["doc"]["synchronizer"]
    assert offer == {"version": installer.version(), "sha256": installer.wheel()[2], "build": installer.build(),
                     "auto_update": True}
    settings_store.set_many({"agents_auto_update": False})
    later = access.document(net_agent["id"])
    assert later["doc"]["synchronizer"]["auto_update"] is False and later["rev"] != doc["rev"]  # the computers learn


def test_a_tool_added_to_the_seed_is_given_to_the_department_profiles_once(client, net_agent, monkeypatch):
    """Nobody writes «ebpro-gui: *» into every profile: a shipped MCP tool the profile was never given is added by the
    server, the old default main model «auto» becomes «mid» — once; what a person changes afterwards stays."""
    shipped = access.seed_tools()
    assert {"plc-kit", "machine-expert", "ebpro-cmtp", "ebpro-gui", "pic-index", "doc-kit"} <= set(shipped)
    assert "plc-project" not in shipped                      # a skill is not an MCP server
    access.ensure_builtin()
    fresh = _profile("opo-engineer")
    assert set(shipped) | {"sysai", "cad"} == set(fresh.rules["mcp"]) and fresh.rules["models"]["main"] == "mid"
    assert not set(shipped) & set(_profile("to").rules["mcp"]) and not set(shipped) & set(_profile("viewer").rules["mcp"])

    # a profile of a database made before: fewer servers, the main model «auto», nothing remembered
    with SessionLocal() as s:
        for code in ("opo-engineer", "opo-lead"):
            row = s.query(NetAccessProfile).filter(NetAccessProfile.code == code).one()
            rules = copy.deepcopy(row.rules)
            rules["mcp"] = {"sysai": ["*"], "plc-kit": ["plc_info"], "machine-expert": ["*"], "cad": ["*"], "ebpro-cmtp": ["*"]}
            rules["models"]["main"] = "auto"
            row.rules, row.given, row.version = rules, None, 5
        s.commit()
    access.ensure_builtin()
    access.ensure_builtin()
    old = _profile("opo-engineer")
    assert set(old.rules["mcp"]) == set(shipped) | {"sysai", "cad"} and old.version == 6 and old.updated_by == "SYSAI"
    assert old.rules["mcp"]["plc-kit"] == ["plc_info"]       # what the profile says about a server it has is kept
    assert old.rules["models"]["main"] == "mid" and old.rules["models"]["budget_day_usd"] == 3.0
    assert _profile("opo-lead").rules["mcp"]["ebpro-gui"] == ["*"]
    doc = access.document(net_agent["id"])["doc"]
    assert "ebpro-gui" in doc["rules"]["mcp"]                # the computer gets it with the next sync

    # a person takes a server away and chooses «auto» again: it stays
    rules = access.normalize(old.rules)
    del rules["mcp"]["ebpro-gui"]
    rules["models"]["main"] = "auto"
    access.save_profile(old.id, old.name, old.description, rules, by="admin")
    access.ensure_builtin()
    kept = _profile("opo-engineer")
    assert "ebpro-gui" not in kept.rules["mcp"] and kept.rules["models"]["main"] == "auto" and kept.updated_by == "admin"

    # a tool added to hub/seed later reaches the profile by itself
    monkeypatch.setattr(access, "seed_tools", lambda: shipped + ["plc-live"])
    access.ensure_builtin()
    after = _profile("opo-engineer")
    assert after.rules["mcp"]["plc-live"] == ["*"] and "ebpro-gui" not in after.rules["mcp"]
    assert "plc-live" not in _profile("to").rules["mcp"]


def test_the_profile_says_how_far_edits_without_questions_may_go(client, net_agent):
    """The switch is the person's, its ceiling is the profile's: the window reads rules.edits.auto from the signed rules."""
    assert access.normalize({})["edits"] == {"auto": "projects"}                 # rules that do not say: as it was
    assert access.normalize({"edits": {"auto": "всё"}})["edits"] == {"auto": "projects"}
    assert access.rules_from_form({"edits_auto": "project"})["edits"] == {"auto": "project"}
    assert access.document(net_agent["id"])["doc"]["rules"]["edits"] == {"auto": "projects"}
    access.set_agent_access(net_agent["id"], overrides={"edits": {"auto": "off"}})
    assert access.document(net_agent["id"])["doc"]["rules"]["edits"] == {"auto": "off"}
    page = client.get("/agents/access").text
    assert 'name="edits_auto"' in page and "в одном проекте за раз" in page and 'name="plc_hosts"' in page


def test_a_shipped_tool_reaches_the_profiles_when_the_server_starts(client, net_agent, monkeypatch):
    """Nobody has to open «Доступы» for it: the start of the server gives the built-in profiles what the build ships."""
    from app import main
    access.ensure_builtin()
    shipped = access.seed_tools()
    monkeypatch.setattr(access, "seed_tools", lambda: shipped + ["new-kit"])
    assert "new-kit" not in _profile("opo-engineer").rules["mcp"]
    assert main.give_new_defaults_to_profiles() is True
    assert _profile("opo-engineer").rules["mcp"]["new-kit"] == ["*"]
    assert "new-kit" in access.document(net_agent["id"])["doc"]["rules"]["mcp"]      # and the computer gets it with the next sync
    monkeypatch.setattr(access, "ensure_builtin", lambda: 1 / 0)
    assert main.give_new_defaults_to_profiles() is False                             # a failure here never stops the start


def test_the_swarm_setting_limits_the_honeycomb_and_a_change_reaches_the_agent(client, net_agent):
    """Соты: включены или нет и сколько их — это раздел профиля, как нейронки или хранилище. Число сот ограничено
    разумным (4–40), и изменение числа — новая редакция документа, иначе агент не узнает, что ему разрешили рой."""
    rules = access.normalize({})
    assert rules["swarm"] == {"on": False, "cells": 8, "at": 6}, "по умолчанию соты выключены"
    # из формы: включили и захотели больше, чем разрешено — получают предел, а не молчаливое «сколько сказали»
    assert access.normalize({"swarm": {"on": True, "cells": 400}})["swarm"] == {"on": True, "cells": 40, "at": 6}
    assert access.normalize({"swarm": {"on": True, "cells": 1}})["swarm"] == {"on": True, "cells": 4, "at": 4}
    assert access.normalize({"swarm": {"on": "да", "cells": "12"}})["swarm"] == {"on": True, "cells": 12, "at": 6}
    assert access.normalize({"swarm": {"cells": "коты"}})["swarm"]["cells"] == 8

    pid = _profile("opo-engineer").id
    before = access.document(net_agent["id"], "https://sysai.example")["rev"]
    base = next(p["rules"] for p in access.profiles() if p["id"] == pid)
    access.save_profile(pid, "Инженер ОПО", "", dict(base, swarm={"on": True, "cells": 12}), by="boss")
    try:
        after = access.document(net_agent["id"], "https://sysai.example")
        assert after["rules"]["swarm"] == {"on": True, "cells": 12, "at": 6}
        assert after["rev"] != before, "новая редакция: агент применит её при следующей синхронизации"
        page = client.get("/agents/access")
        assert page.status_code == 200
        assert 'name="swarm_on"' in page.text and 'name="swarm_cells"' in page.text
        assert "Сеть агентов → Рой агентов" in page.text, "ссылка — на настоящий пункт меню (base.html), а не на старое «Соты»"
        assert "data-comb" in page.text and 'type="range" data-pair="at"' in page.text, "ползунки рядом с числами"
    finally:
        access.save_profile(pid, "Инженер ОПО", "", base, by="boss")


def test_how_many_cells_work_at_once_is_clamped_by_the_cells(client):
    """«Одновременно» — не больше, чем сот, и не меньше одной; мусор — шесть, как окно работало до настройки."""
    assert access.normalize({"swarm": {"cells": 10, "at": 25}})["swarm"]["at"] == 10
    assert access.normalize({"swarm": {"cells": 10, "at": 0}})["swarm"]["at"] == 1
    assert access.normalize({"swarm": {"cells": 10, "at": "коты"}})["swarm"]["at"] == 6
    assert access.normalize({"swarm": {"cells": 10, "at": "3"}})["swarm"]["at"] == 3


def test_saving_a_profile_keeps_how_many_work_at_once(client, net_agent):
    """Форма профиля несёт «одновременно»: сохранили профиль — число не сбросилось к умолчанию."""
    form = {"swarm_on": "on", "swarm_cells": "12", "swarm_at": "9"}
    assert access.rules_from_form(form)["swarm"] == {"on": True, "cells": 12, "at": 9}
    pid = _profile("opo-engineer").id
    base = next(p["rules"] for p in access.profiles() if p["id"] == pid)
    access.save_profile(pid, "Инженер ОПО", "", dict(base, swarm={"on": True, "cells": 12, "at": 9}), by="boss")
    try:
        page = client.get("/agents/access").text
        assert 'name="swarm_at"' in page and 'value="9"' in page
        assert access.document(net_agent["id"])["rules"]["swarm"]["at"] == 9
    finally:
        access.save_profile(pid, "Инженер ОПО", "", base, by="boss")


def test_the_swarm_is_switched_for_one_person_on_the_honeycomb_page(client, net_agent):
    """«Сеть агентов → Соты»: нажатие на соту включает рой одному человеку: его документ — новая редакция с роем,
    документ соседа по тому же профилю — без; прочие личные исключения человека не теряются."""
    with SessionLocal() as s:
        admin = s.query(User).filter(User.role == "superuser").first()
        admin_id = admin.id
    other = agents.create(admin_id, "opo-second", net_agent["department_id"], None, "hermes", "", by="test")
    access.set_agent_access(net_agent["id"], overrides={"models": {"budget_day_usd": 7.25}})
    before = access.document(net_agent["id"])["rev"]
    other_before = access.document(other.id)["rev"]

    html = client.get("/agents/swarm").text
    assert 'href="/agents/swarm"' in html, "«Рой агентов» в группе «Сеть агентов»"
    # пункт называется «Рой агентов», значок — соты (просьба владельца)
    item = html.split('href="/agents/swarm"', 1)[1].split("</a>", 1)[0]
    assert '<span class="nav-t">Рой агентов</span>' in item and ui_icons.ICONS["comb"] in item
    assert "<title>Рой агентов — SYSAI</title>" in html and "<h1>Рой агентов</h1>" in html
    assert f'data-agent="{net_agent["id"]}"' in html and f'data-agent="{other.id}"' in html, "сота на каждого"
    # рой включают в карточке настройки (своей для каждого), а сота — ссылка на неё
    assert f'href="/agents/swarm?pick={other.id}#pick"' in html, "сота открывает настройку своего человека"
    assert f'action="/agents/swarm/{net_agent["id"]}"' in client.get(f"/agents/swarm?pick={net_agent['id']}").text, \
        "карточка выбранного человека отправляет в его же форму"

    r = client.post(f"/agents/swarm/{net_agent['id']}", data={"on": "1", "cells": "12", "at": "30"}, follow_redirects=False)
    assert r.status_code == 303
    mine = access.document(net_agent["id"])
    assert mine["rules"]["swarm"] == {"on": True, "cells": 12, "at": 12}, "«разом» срезано до числа сот"
    assert mine["rev"] != before, "новая редакция: ПК примет её со следующим пульсом"
    assert mine["rules"]["models"]["budget_day_usd"] == 7.25, "другие исключения на месте"
    theirs = access.document(other.id)
    assert theirs["rules"]["swarm"]["on"] is False and theirs["rev"] == other_before, "соседу ничего не включили"
    assert access.sign(mine["doc"])["doc"]["rules"]["swarm"]["on"] is True

    page = client.get(f"/agents/swarm?pick={net_agent['id']}").text
    assert "12 сот · 12 разом" in page
    # карточка — именно выбранного человека, с его числами (а не первого в списке)
    card = page.split('id="pick"', 1)[1]
    assert f'action="/agents/swarm/{net_agent["id"]}" class="comb-wrap"' in card
    assert 'name="cells" type="number"' in card and 'value="12"></label>' in card
    assert 'name="at" type="number" min="1" max="40" step="1" value="12"' in card
    # ползунки — рядом с числами (форма шлёт числа, без JavaScript всё как раньше), схема: 12 зелёных из 40
    assert 'type="range" data-pair="cells"' in card and 'type="range" data-pair="at"' in card and "data-comb" in card
    assert card.count('class="cell run"') == 12 and "работают разом" in card
    other_card = client.get(f"/agents/swarm?pick={other.id}").text.split('id="pick"', 1)[1]
    assert f'action="/agents/swarm/{other.id}" class="comb-wrap"' in other_card
    assert 'name="at" type="number" min="1" max="40" step="1" value="6"' in other_card
    client.post(f"/agents/swarm/{net_agent['id']}", data={"cells": "12", "at": "6"})  # снова нажали — выключили
    assert access.document(net_agent["id"])["rules"]["swarm"]["on"] is False


def test_a_cell_of_the_hive_opens_its_settings_and_nothing_lies_under_it(client, net_agent):
    """Просьба владельца: слова «настроить» под сотой нет (нижний ряд его накрывал) — сота сама ссылка на свою
    настройку; рой включают и выключают галочкой в карточке, а не нажатием на соту."""
    with SessionLocal() as s:
        admin_id = s.query(User).filter(User.role == "superuser").first().id
    other = agents.create(admin_id, "opo-second", net_agent["department_id"], None, "hermes", "", by="test")
    page = client.get(f"/agents/swarm?pick={net_agent['id']}").text
    assert "настроить" not in page and "hx-edit" not in page, "под сотой ничего нет — ряд ниже ничего не накрывает"
    hive = page.split('class="hive"', 1)[1].split('id="pick"', 1)[0]
    assert f'href="/agents/swarm?pick={other.id}#pick"' in hive, "сота открывает настройку своего человека"
    assert f'href="/agents/swarm?pick={net_agent["id"]}#pick"' in hive
    assert "<form" not in hive, "нажатие на соту не переключает рой: это делает галочка в карточке"
    assert "hx-edit" not in client.get("/static/net.css").text


def test_the_honeycomb_builds_each_agents_document_once(client, net_agent, monkeypatch):
    """Страница берёт рой из списка агентов: документ (хаб, характер, колесо синхронизатора) — один раз на агента."""
    with SessionLocal() as s:
        admin_id = s.query(User).filter(User.role == "superuser").first().id
    agents.create(admin_id, "opo-third", net_agent["department_id"], None, "hermes", "", by="test")
    calls = []
    real = access.document
    monkeypatch.setattr(access, "document", lambda agent_id, *a, **k: calls.append(agent_id) or real(agent_id, *a, **k))
    assert client.get("/agents/swarm").status_code == 200
    assert len(calls) == len(set(calls)) == 2, calls


def test_a_swarm_save_does_not_overwrite_a_save_of_the_same_agent_in_between(client, net_agent, monkeypatch):
    """«Рой агентов» меняет только раздел swarm: исключения, сохранённые на «Доступах» между чтением и записью,
    не затираются старой копией."""
    agent_id = net_agent["id"]
    access.set_agent_access(agent_id, overrides={"chat": {"owner": True}}, by="boss")  # строка с исключением уже есть
    real = journal.changes
    fired = []

    # «Доступы» сохраняют после того, как рой прочёл строку, и до того, как записал: journal.changes зовётся ровно между
    def changes_with_a_save_in_between(before, after):
        if not fired and "соты" in after:
            fired.append(1)
            access.set_agent_access(agent_id, overrides={"models": {"budget_day_usd": 3.5}}, by="other-admin")
        return real(before, after)
    monkeypatch.setattr(journal, "changes", changes_with_a_save_in_between)
    access.set_agent_swarm(agent_id, True, 10, 4, by="boss")
    monkeypatch.setattr(journal, "changes", real)
    assert fired
    with SessionLocal() as s:
        row = s.query(NetAgentAccess).filter(NetAgentAccess.agent_id == agent_id).one()
        assert row.overrides == {"models": {"budget_day_usd": 3.5}, "swarm": {"on": True, "cells": 10, "at": 4}}


def test_only_an_admin_opens_the_honeycomb(client, net_on, signup_department_id):
    from fastapi.testclient import TestClient
    from app import accounts
    from app.main import app
    accounts.register("petr", "correct-horse", department_id=signup_department_id)
    with SessionLocal() as s:
        s.query(User).filter_by(username="petr").one().status = "approved"
        s.commit()
    with TestClient(app) as c:
        c.post("/login", data={"username": "petr", "password": "correct-horse"})
        assert 'href="/agents/swarm"' not in c.get("/app").text
        assert c.get("/agents/swarm", follow_redirects=False).status_code != 200
        assert c.post("/agents/swarm/1", data={"on": "1"}, follow_redirects=False).status_code != 303


def test_the_cells_of_the_swarm_sit_edge_to_edge_with_a_rim(client):
    """Соты на странице — правильные шестиугольники, сцепленные гранями: следующая строка поднята на четверть соты,
    нечётная сдвинута на полсоты, у каждой соты рамка-кольцо того же контура. Иначе это таблица квадратов."""
    css = client.get("/static/net.css").text
    assert "--cw: 24px; --ch: 28px" in css, "сота схемы: ширина и высота заданы вместе, форма считается из них"
    assert ".comb-row + .comb-row" in css or ".comb .cell:nth-child(n+9)" in css, "следующий ряд поднимается к предыдущему"
    assert "calc(var(--ch) * -0.25)" in css, "ряд поднят на четверть соты: грани соседей сцеплены"
    assert "translateX(calc(var(--cw) / 2))" in css, "нечётный ряд сдвинут на полсоты, а не на глаз"
    assert ".comb .cell::before" in css and ".hive .hx::before" in css, "рамка есть и у схемы, и у больших сот"


def test_the_checkbox_of_the_swarm_keeps_its_own_size(client):
    """Галочка в настройках роя: общее правило поля input{padding:10px 12px} её не растягивает — 19×19, как везде."""
    css = client.get("/static/net.css").text
    assert ".net-checks input[type=checkbox]" in css, "галочка в блоке проверок — своё правило, а не общее поле"
    block = css.split(".net-checks input[type=checkbox]", 1)[1].split("}", 1)[0]
    assert "width: 19px" in block and "padding: 0" in block, f"галочка держит свои 19 px без полей: {block.strip()}"


def test_the_big_cells_of_the_hive_touch_their_neighbours(client):
    """Крупные соты страницы: соседние в ряду касаются гранями (зазора нет), следующий ряд поднят на четверть высоты,
    нечётный сдвинут на полсоты. С зазором 12px они читались как отдельные плитки, а не как соты."""
    css = client.get("/static/net.css").text
    row = css[css.index(".hive-row {"):]
    row = row[:row.index("}")]
    assert "gap: 0" in row, f"в ряду нет зазора между сотами: {row}"
    nxt = css[css.index(".hive-row + .hive-row"):]
    nxt = nxt[:nxt.index("}")]
    assert "calc(var(--h) * -0.25)" in nxt, f"следующий ряд поднят на четверть высоты: {nxt}"
    odd = css[css.index(".hive-row.odd"):]
    odd = odd[:odd.index("}")]
    assert "calc(var(--w) / 2)" in odd and "+ 6px" not in odd, f"нечётный ряд сдвинут ровно на полсоты: {odd}"
    # Контур соты должен совпадать с числами раскладки: они считаны для остроконечного шестиугольника
    # (острия сверху и снизу). Плосковерхий соседствует вершиной, а не гранью — при gap: 0 остаётся ромбовидная щель.
    hx = css[css.index(".hive .hx {"):]
    hx = hx[:hx.index("}")]
    assert "polygon(50% 0, 100% 25%, 100% 75%, 50% 100%, 0 75%, 0 25%)" in hx, \
        f"сота остроконечная, та же форма, под которую посчитаны шаг ряда и сдвиг: {hx}"
    assert "25% 0, 75% 0" not in hx, "плосковерхий контур оставляет ромбовидный зазор между соседями"
