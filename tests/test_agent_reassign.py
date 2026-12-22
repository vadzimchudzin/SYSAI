"""Handing an agent to another person: one registry entry, new owner, old computer cut off (tenders/agents modular)."""
from app import accounts
from app.db import Department, SessionLocal, User
from app.net import access, agents
from app.net.models import NetAgent, NetAgentAccess, NetAgentToken, NetEvent


def _people():
    with SessionLocal() as s:
        sales, opo = Department(name="Коммерческий отдел"), Department(name="ОПО")
        s.add_all([sales, opo])
        s.commit()
        admin = s.query(User).filter(User.role == "superuser").first().id
        sales_id, opo_id = sales.id, opo.id
    for name, dept in (("petrova", sales_id), ("sidorov", sales_id), ("kozlov", opo_id)):
        accounts.create_user(name, "correct-horse", "user", "test")
        with SessionLocal() as s:
            uid = s.query(User.id).filter_by(username=name).scalar()
        accounts.set_department(uid, dept)
    with SessionLocal() as s:
        ids = {u.username: u.id for u in s.query(User)}
    return admin, sales_id, opo_id, ids


def test_a_sales_agent_moves_to_a_colleague_and_the_old_pc_is_cut_off(client, net_on):
    admin, sales_id, opo_id, ids = _people()
    agent = agents.create(ids["petrova"], "sales-petrova", sales_id, None, "hermes", "", by="test")
    access.set_agent_access(agent.id, access.KEEP, {"models": {"budget_day_usd": 9}}, by="test")
    _, token = agents.exchange(agents.issue_code(agent.id), host="PC-SALES-1", harness="hermes")
    assert agents.authenticate(token) is not None

    done = agents.reassign(agent.id, ids["sidorov"], by="sysai")
    assert done == {"changed": True, "tokens": 1}
    assert agents.authenticate(token) is None
    with SessionLocal() as s:
        row = s.get(NetAgent, agent.id)
        assert (row.user_id, row.department_id, row.status, row.host) == (ids["sidorov"], sales_id, "pending", "")
        assert s.query(NetAgentAccess).filter_by(agent_id=agent.id).one().overrides == {}
        assert s.query(NetEvent).filter_by(agent_id=agent.id, action="agent.reassign").count() == 1
    doc = access.document(agent.id)["doc"]
    assert doc["user"] == "sidorov"
    assert doc["workspace"] == {"mode": "sales", "capabilities": ["tenders"]}
    assert doc["profile"]["code"] == "sales"
    assert doc["rules"]["models"]["budget_day_usd"] != 9
    code = agents.issue_code(agent.id)
    _, fresh = agents.exchange(code, host="PC-SALES-2", harness="hermes")
    assert agents.authenticate(fresh).username == "sidorov"
    assert agents.reassign(agent.id, ids["sidorov"], by="sysai") == {"changed": False, "tokens": 0}


def test_a_moved_agent_takes_the_workspace_of_the_new_department(client, net_on):
    admin, sales_id, opo_id, ids = _people()
    agent = agents.create(ids["petrova"], "sales-petrova", sales_id, None, "hermes", "", by="test")
    agents.reassign(agent.id, ids["kozlov"], by="sysai")
    doc = access.document(agent.id)["doc"]
    assert doc["department_id"] == opo_id and doc["workspace"]["mode"] == "plc"
    assert "tenders" not in doc["workspace"]["capabilities"]


def test_an_employee_cannot_own_an_agent_of_another_department(client, net_on):
    admin, sales_id, opo_id, ids = _people()
    agent = agents.create(ids["petrova"], "sales-petrova", sales_id, None, "hermes", "", by="test")
    for owner, dept in ((ids["kozlov"], sales_id), (0, None)):
        try:
            agents.reassign(agent.id, owner, dept, by="sysai")
        except agents.AgentError:
            pass
        else:
            raise AssertionError("must be refused")
    with SessionLocal() as s:
        assert s.get(NetAgent, agent.id).user_id == ids["petrova"]
        assert s.query(NetAgentToken).filter_by(agent_id=agent.id, revoked_at=None).count() == 0
