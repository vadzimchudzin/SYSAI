"""Сияй with an OpenClaw brain (siyai_openclaw.py): OpenClaw thinks, SYSAI keeps the rights, the checks and Telegram.

The fake gateway below plays OpenClaw: during the request it calls the siyai_* tools of the MCP server with the ticket
it was given, as the real agent does, then answers with the text."""
import datetime as dt
import re

import httpx
import pytest

from app import agent, settings_store, siyai_openclaw
from app.db import ConversationMessage, Employee, PersonMemory, SessionLocal
from tests.test_ai_mode import FakeModel, incoming, make_meeting  # noqa: F401
from tests.test_ai_mode import tgacc, model  # noqa: F401  fixtures


@pytest.fixture
def brain(client, net_agent):
    """OpenClaw signs in to /mcp as this SYSAI agent; `other` is an ordinary agent of the same network."""
    from app.net import agents
    other = agents.create(net_agent["user_id"], "opo-other", net_agent["department_id"], None, "hermes", "", by="test")
    _, token = agents.exchange(agents.issue_code(other.id), host="PC-2", harness="hermes", versions={})
    _brain_on(net_agent["id"])
    calls = {"n": 0}

    def call(name, args, who="brain"):
        calls["n"] += 1
        headers = net_agent["headers"] if who == "brain" else {"Authorization": f"Bearer {token}"}
        got = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": calls["n"], "method": "tools/call",
                                                         "params": {"name": name, "arguments": args}})
        assert got.status_code == 200, got.text
        return got.json()["result"]

    def listed(who="brain"):
        headers = net_agent["headers"] if who == "brain" else {"Authorization": f"Bearer {token}"}
        got = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 0, "method": "tools/list"})
        return [t["name"] for t in got.json()["result"]["tools"]]
    call.listed = listed
    return call


def _tomorrow() -> str:
    from app import deadlines
    return (deadlines.today() + dt.timedelta(days=1)).isoformat() + " 10:00"


def _brain_on(mcp_agent_id=901):
    settings_store.set_many({**siyai_openclaw.clean({"brain_on": "1", "brain_url": "https://claw.test/",
                                                      "brain_agent": "siyai", "brain_token": "secret-token",
                                                      "brain_mcp_agent": str(mcp_agent_id)})})


class Gateway:
    """OpenClaw: records the request, runs `script(ticket)` (its tool calls), answers `reply`."""

    def __init__(self, reply="Привет! Сейчас гляну)", script=None, fail=False):
        self.reply, self.script, self.fail, self.seen = reply, script, fail, []

    def __call__(self, url, json=None, headers=None, timeout=None):  # noqa: A002
        self.seen.append({"url": url, "body": json, "headers": headers})
        if self.fail:
            raise httpx.ConnectError("нет связи")
        ticket = re.search(r"ticket=(t-[\w-]+)", json["messages"][0]["content"]).group(1)
        if self.script:
            self.script(ticket)
        request = httpx.Request("POST", url)
        return httpx.Response(200, request=request,
                              json={"choices": [{"message": {"role": "assistant", "content": self.reply}}]})


def test_settings_keep_the_token_sealed_and_out_of_the_browser():
    _brain_on()
    assert siyai_openclaw.on()
    stored = settings_store.get(siyai_openclaw.TOKEN_KEY)
    assert stored and "secret-token" not in stored and siyai_openclaw._token() == "secret-token"
    assert siyai_openclaw.TOKEN_KEY in settings_store.HIDDEN_KEYS
    assert siyai_openclaw.current()["url"] == "https://claw.test"
    with pytest.raises(ValueError):
        siyai_openclaw.clean({"brain_on": "1", "brain_url": "ftp://x"})


def test_only_the_chosen_agent_sees_her_tools(brain):
    assert "siyai_act" in brain.listed() and "siyai_act" not in brain.listed("other")
    denied = brain("siyai_context", {"ticket": "t-x"}, who="other")
    assert denied["isError"]
    expired = brain("siyai_context", {"ticket": "t-nope"})
    assert expired["isError"] and "Билет" in expired["content"][0]["text"]


def test_openclaw_answers_and_her_actions_run_through_the_usual_checks(tgacc, model, brain, monkeypatch):  # noqa: F811
    make_meeting(task_status="sent")

    def script(ticket):
        ctx = brain("siyai_context", {"ticket": ticket})
        assert not ctx["isError"] and "agenda" in ctx["structuredContent"]
        skills = brain("siyai_skills", {"ticket": ticket})["structuredContent"]["skills"]
        assert any(s["name"] == "remind" for s in skills)
        bad = brain("siyai_act", {"ticket": ticket, "action": {"type": "no_such_skill"}})
        assert bad["isError"]
        ok = brain("siyai_act", {"ticket": ticket, "action": {"type": "remind", "to": "me", "at": _tomorrow(),
                                                              "topic": "сдать смету"}})
        assert not ok["isError"], ok
        assert not brain("siyai_remember", {"ticket": ticket, "portrait": "Пишет коротко, на «ты»."})["isError"]

    gateway = Gateway(reply="Привет! Всё под контролем)", script=script)
    monkeypatch.setattr(siyai_openclaw, "_post", gateway)
    agent.handle_incoming(incoming(text="привет, что сегодня?"))
    assert gateway.seen and gateway.seen[0]["url"] == "https://claw.test/v1/chat/completions"
    body = gateway.seen[0]["body"]
    assert body["model"] == "openclaw/siyai-staff" and body["user"].startswith("sysai-")
    assert gateway.seen[0]["headers"]["Authorization"] == "Bearer secret-token"
    assert "Привет! Всё под контролем" in " ".join(m[1] for m in tgacc.sent)
    assert not any("Тебе пишет человек" in c["system"] for c in model.calls)  # the built-in brain was not asked
    with SessionLocal() as s:
        row = s.query(ConversationMessage).filter_by(role="user").order_by(ConversationMessage.id.desc()).first()
        assert row.status == "agent_done" and row.result["tier"] == "openclaw"
        memory = s.get(PersonMemory, row.chat_id)
        assert memory is not None and "на «ты»" in memory.summary
        assert [a["type"] for a in row.result["decision"]["actions"]] == ["remind"]
        assert row.result["outcomes"] and row.result["outcomes"][0].get("done")  # run by agent.py, as her own action


def test_when_openclaw_is_down_the_built_in_brain_answers(tgacc, model, monkeypatch):  # noqa: F811
    make_meeting(task_status="sent")
    _brain_on()
    monkeypatch.setattr(siyai_openclaw, "_post", Gateway(fail=True))
    model.decisions.append({"reply": "Я тут, всё ок", "actions": []})
    agent.handle_incoming(incoming(text="ты тут?"))
    assert "Я тут, всё ок" in " ".join(m[1] for m in tgacc.sent)
    with SessionLocal() as s:
        row = s.query(ConversationMessage).filter_by(role="user").order_by(ConversationMessage.id.desc()).first()
        assert "OpenClaw" in row.result.get("brain_error", "") and row.result["tier"] != "openclaw"


def test_she_writes_first_to_an_employee(tgacc, brain):  # noqa: F811
    with SessionLocal() as s:
        s.add(Employee(name="Пётр Первый", active=True, telegram_chat_id="@petr"))
        s.commit()
    got = brain("siyai_say", {"person": "пётр", "text": "Доброе утро! Планёрка в 10)"})
    assert not got["isError"], got
    assert tgacc.sent[-1][1] == "Доброе утро! Планёрка в 10)"
    assert brain("siyai_say", {"person": "пётр", "text": "x"}, who="other")["isError"]
