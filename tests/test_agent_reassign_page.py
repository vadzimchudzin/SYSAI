"""The «Передать агента» form of the agent page: only an administrator sees and uses it."""
from app.db import SessionLocal
from app.net import agents
from app.net.models import NetAgent

from test_agent_reassign import _people


def test_only_an_admin_reassigns_from_the_agent_page(client, net_on):
    admin, sales_id, opo_id, ids = _people()
    agent = agents.create(ids["petrova"], "sales-petrova", sales_id, None, "hermes", "", by="test")
    assert 'action="/agents/%d/reassign"' % agent.id in client.get(f"/agents/{agent.id}").text
    r = client.post(f"/agents/{agent.id}/reassign", data={"user_id": ids["sidorov"]}, follow_redirects=False)
    assert r.status_code == 303 and "error" not in r.headers["location"]
    with SessionLocal() as s:
        assert s.get(NetAgent, agent.id).user_id == ids["sidorov"]
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as other:
        other.post("/login", data={"username": "sidorov", "password": "correct-horse"})
        assert 'action="/agents/%d/reassign"' % agent.id not in other.get(f"/agents/{agent.id}").text
        r = other.post(f"/agents/{agent.id}/reassign", data={"user_id": ids["petrova"]}, follow_redirects=False)
        assert r.status_code == 404
    with SessionLocal() as s:
        assert s.get(NetAgent, agent.id).user_id == ids["sidorov"]
