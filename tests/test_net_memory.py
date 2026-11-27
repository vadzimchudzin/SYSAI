"""The shared memory (Hindsight behind SYSAI): the journal first, the key of Hindsight never leaves SYSAI, recall from
the journal while Hindsight is away."""
import json
import time

import httpx
import pytest

from app import config
from app.db import SessionLocal
from app.net import memory
from app.net.models import NetMemory

RECALL = "/v1/memory/v1/default/banks/sysai/memories/recall"
RETAIN = "/v1/memory/v1/default/banks/sysai/memories"


class Hindsight:
    def __init__(self, status=200, data=None, down=False):
        self.status, self.data, self.down, self.calls = status, data, down, []

    def send(self, method, target, query, body, content_type):
        self.calls.append({"method": method, "target": target, "query": query, "body": body})
        if self.down:
            raise httpx.ConnectError("refused")
        return httpx.Response(self.status, json=self.data if self.data is not None else {"ok": True},
                              headers={"x-internal": "1"})


@pytest.fixture
def hindsight(monkeypatch):
    monkeypatch.setattr(config, "MEMORY_URL", "http://hindsight:8888")
    monkeypatch.setattr(config, "MEMORY_KEY", "hs-secret")
    memory._state.update(ok=None, at=0.0, why="")
    up = Hindsight()
    monkeypatch.setattr(memory, "_send", up.send)
    return up


def _retain(client, agent, *texts, bank="sysai"):
    items = [{"content": t, "document_id": "session-1", "context": "чат"} for t in texts]
    return client.post(f"/v1/memory/v1/default/banks/{bank}/memories", headers=agent["headers"], json={"items": items})


def test_a_remember_goes_to_the_journal_then_to_hindsight(client, net_agent, hindsight):
    r = _retain(client, net_agent, "На объекте Восток стоит ПЛК Siemens S7-1500", "Шкаф ШУ-3 собран")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert "x-internal" not in r.headers
    call = hindsight.calls[0]
    assert call["target"] == "http://hindsight:8888/v1/default/banks/sysai/memories"
    assert json.loads(call["body"])["items"][0]["content"].startswith("На объекте")
    with SessionLocal() as s:
        rows = s.query(NetMemory).order_by(NetMemory.id).all()
        assert [r.text for r in rows] == ["На объекте Восток стоит ПЛК Siemens S7-1500", "Шкаф ШУ-3 собран"]
        assert all(r.delivered and r.agent_id == net_agent["id"] and r.bank == "sysai" for r in rows)
    assert _retain(client, net_agent, "Шкаф ШУ-3 собран").status_code == 200  # sent again: still one row
    with SessionLocal() as s:
        assert s.query(NetMemory).count() == 2


def test_hindsight_away_the_remember_is_kept_and_recall_answers_from_the_journal(client, net_agent, hindsight):
    hindsight.down = True
    r = _retain(client, net_agent, "На объекте Восток стоит ПЛК Siemens S7-1500", "Заказчик просил SCADA на WinCC")
    assert r.status_code == 503 and r.headers["retry-after"] == "30"
    with SessionLocal() as s:
        assert s.query(NetMemory).filter(NetMemory.delivered.is_(False)).count() == 2
    r = client.post(RECALL, headers=net_agent["headers"], json={"query": "Какой ПЛК на объекте Восток?"})
    assert r.status_code == 200 and r.headers["x-sysai-memory"] == "journal"
    texts = [x["text"] for x in r.json()["results"]]
    assert texts == ["На объекте Восток стоит ПЛК Siemens S7-1500"]
    assert memory.status(probe=False)["ok"] is False
    hindsight.down = False
    assert _retain(client, net_agent, "Заказчик просил SCADA на WinCC").status_code == 200
    with SessionLocal() as s:
        assert s.query(NetMemory).filter(NetMemory.delivered.is_(True)).count() == 1
    assert memory.status(probe=False)["ok"] is True


def test_hindsight_errors_pass_through_and_server_errors_fall_back(client, net_agent, hindsight):
    hindsight.status, hindsight.data = 404, {"detail": "bank not found"}
    r = client.post(RECALL, headers=net_agent["headers"], json={"query": "x"})
    assert r.status_code == 404 and r.json() == {"detail": "bank not found"}
    hindsight.status = 500
    r = client.post(RECALL, headers=net_agent["headers"], json={"query": "x"})
    assert r.status_code == 200 and r.json()["results"] == []


def test_only_agents_and_only_memory_paths(client, net_agent, hindsight):
    assert client.post(RECALL, json={"query": "x"}).status_code == 401
    assert client.get("/v1/memory/v1/default/../../admin", headers=net_agent["headers"]).status_code == 404
    assert client.get("/v1/memory/metrics", headers=net_agent["headers"]).status_code == 404
    assert client.get("/v1/memory/v1/default/banks/bad bank/memories", headers=net_agent["headers"]).status_code == 404
    assert client.get("/v1/memory/health", headers=net_agent["headers"]).status_code == 200
    assert hindsight.calls[-1]["target"] == "http://hindsight:8888/health"


def test_not_configured_says_so(client, net_agent, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_URL", "")
    r = client.post(RECALL, headers=net_agent["headers"], json={"query": "x"})
    assert r.status_code == 503 and "не подключена" in r.json()["error"]["message"]


def test_the_key_of_hindsight_goes_only_to_hindsight(monkeypatch):
    monkeypatch.setattr(config, "MEMORY_URL", "http://hindsight:8888")
    monkeypatch.setattr(config, "MEMORY_KEY", "hs-secret")
    seen = {}

    def fake_request(method, target, content=None, headers=None, timeout=None):
        seen.update(method=method, target=target, headers=headers)
        return httpx.Response(200, json={})

    monkeypatch.setattr(httpx, "request", fake_request)
    memory._send("GET", "http://hindsight:8888/v1/version", b"a=1", b"", "")
    assert seen == {"method": "GET", "target": "http://hindsight:8888/v1/version?a=1",
                    "headers": {"Authorization": "Bearer hs-secret"}}


def test_health_tells_unknown_from_down_and_the_watch_asks_hindsight(hindsight, monkeypatch):
    assert memory.status(probe=False) == {"configured": True, "ok": None, "why": "ещё не проверялась"}
    asked = []

    def get(target, timeout):
        asked.append(target)
        return httpx.Response(200)

    monkeypatch.setattr(memory.httpx, "get", get)
    memory.start_watch()
    try:
        for _ in range(100):
            if asked:
                break
            time.sleep(0.02)
    finally:
        memory.stop_watch()
    assert asked == ["http://hindsight:8888/health"]
    assert memory.status(probe=False) == {"configured": True, "ok": True, "why": ""}


def test_the_character_tells_to_look_into_the_shared_memory_only_when_it_is_on(net_agent, monkeypatch):
    from app.net import access
    monkeypatch.setattr(config, "MEMORY_URL", "")
    assert "hindsight_recall" not in access.document(net_agent["id"])["doc"]["soul"]
    monkeypatch.setattr(config, "MEMORY_URL", "http://hindsight:8888")
    monkeypatch.setattr(config, "MEMORY_KEY", "hs-secret")
    soul = access.document(net_agent["id"])["doc"]["soul"]
    assert "## Долгосрочная память" in soul and "hindsight_recall" in soul and "hindsight_retain" in soul
