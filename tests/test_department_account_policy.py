"""Defensive account-policy checks. The test fixtures use synthetic SQLite data."""
import pytest

from app import accounts
from app.db import Department, SessionLocal, User


@pytest.fixture
def department_ids():
    with SessionLocal() as db:
        active = Department(name='QA Assembly', active=True)
        archived = Department(name='QA Archived', active=False)
        db.add_all([active, archived])
        db.commit()
        return active.id, archived.id


@pytest.mark.parametrize('selection', [None, '', 'invalid', '2147483648', 'archived'])
def test_registration_rejects_unavailable_department_without_creating_account(department_ids, selection):
    _, archived = department_ids
    with pytest.raises(accounts.AccountError, match='действующий отдел'):
        accounts.register('qa-worker', 'local-password', department_id=archived if selection == 'archived' else selection)
    with SessionLocal() as db:
        assert db.query(User).filter_by(username='qa-worker').one_or_none() is None


def test_approval_requires_department_to_remain_active(department_ids):
    active, _ = department_ids
    accounts.register('qa-worker', 'local-password', department_id=active)
    with SessionLocal() as db:
        worker = db.query(User).filter_by(username='qa-worker').one()
        worker_id = worker.id
        assert (worker.status, worker.role, worker.department_id) == ('pending', 'user', active)
        db.get(Department, active).active = False
        db.commit()
    assert accounts.authenticate('qa-worker', 'local-password')[0] is None
    with pytest.raises(accounts.AccountError, match='действующий отдел'):
        accounts.apply(worker_id, 'approve', by='qa-admin')
    with SessionLocal() as db:
        assert db.get(User, worker_id).status == 'pending'
        db.get(Department, active).active = True
        db.commit()
    accounts.apply(worker_id, 'approve', by='qa-admin')
    with SessionLocal() as db:
        worker = db.get(User, worker_id)
        assert (worker.status, worker.role, worker.department_id) == ('approved', 'user', active)
    assert accounts.authenticate('qa-worker', 'local-password')[0] is not None


@pytest.mark.parametrize('status,active,aligned,owned,expected', [
    ('approved', True, True, True, True),
    ('pending', True, True, True, False),
    ('disabled', True, True, True, False),
    ('approved', False, True, True, False),
    ('approved', True, False, True, False),
    ('approved', True, True, False, False),
])
def test_employee_agent_policy_requires_current_membership_and_ownership(status, active, aligned, owned, expected):
    from types import SimpleNamespace

    from app.net import departments

    with SessionLocal() as db:
        own = Department(name='QA Own', active=active)
        other = Department(name='QA Other', active=True)
        db.add_all([own, other])
        db.flush()
        user = SimpleNamespace(id=1, status=status, role='user', department_id=own.id)
        agent = SimpleNamespace(user_id=1 if owned else 2, department_id=own.id if aligned else other.id)
        assert departments.permits(db, user, agent) is expected


@pytest.mark.parametrize('name,mode,capabilities', [
    (' ОПО ', 'plc', ['projects', 'plc']),
    ('Отдел снабжения', 'supply', ['invoices']),
    ('QA Unmapped', 'general', []),
])
def test_department_capabilities_are_disjoint_and_default_to_no_tools(name, mode, capabilities):
    from app.net import departments

    assert departments.workspace_for_name(name) == {'mode': mode, 'capabilities': capabilities}


@pytest.mark.parametrize('department,mode,capabilities', [
    ('ОПО', 'plc', ['projects', 'plc']),
    ('Снабжение', 'supply', ['invoices']),
    ('QA General', 'general', []),
])
def test_signed_runtime_uses_employee_department(client, department, mode, capabilities):
    from app.net import access, agents

    with SessionLocal() as db:
        row = Department(name=department, active=True)
        db.add(row)
        db.commit()
        department_id = row.id
    accounts.register('qa-runtime', 'local-password', department_id=department_id)
    with SessionLocal() as db:
        employee_id = db.query(User.id).filter_by(username='qa-runtime').scalar()
    accounts.apply(employee_id, 'approve', by='qa-admin')
    agent = agents.create(employee_id, self_service=True, by='qa-runtime')
    code = agents.issue_code(agent.id, by='qa-runtime')
    _, token = agents.exchange(code, host='QA-PC', harness='hermes', versions={})
    assert agents.authenticate(token).department_id == department_id
    envelope = access.signed_document(agent.id)
    assert access.verify(envelope, access.public_key()['key'])
    doc = envelope['doc']
    assert doc['department_id'] == department_id
    assert doc['workspace'] == {'mode': mode, 'capabilities': capabilities}
    assert doc['role'] == 'user'
    assert doc['profile']['code'] == {'plc': 'opo-engineer', 'supply': 'supply', 'general': 'viewer'}[mode]
    if mode == 'supply':
        assert doc['rules']['data']['projects'] == 'none'
        assert doc['rules']['plc']['hosts'] == []


def test_legacy_account_gets_no_agent_until_admin_assigns_department(client, net_on, department_ids):
    from app.net import agents

    active, _ = department_ids
    accounts.create_user('qa-legacy', 'local-password', 'user', 'qa-admin')
    with SessionLocal() as db:
        worker = db.query(User).filter_by(username='qa-legacy').one()
        worker_id = worker.id
        assert worker.department_id is None
    with pytest.raises(agents.AgentError):
        agents.create(worker_id, self_service=True, by='qa-legacy')
    response = client.post(f'/admin/users/{worker_id}/department', data={'department_id': active},
                           follow_redirects=False)
    assert response.status_code == 303
    agent = agents.create(worker_id, self_service=True, by='qa-legacy')
    assert agent.department_id == active
    assert client.get(f'/agents/{agent.id}').status_code == 200


def test_department_transfer_retires_previous_runtime_credentials(client):
    from app.net import agents

    with SessionLocal() as db:
        before, after = Department(name='QA Before'), Department(name='QA After')
        db.add_all([before, after])
        db.commit()
        old_id, new_id = before.id, after.id
    accounts.register('qa-transfer', 'local-password', department_id=old_id)
    with SessionLocal() as db:
        worker_id = db.query(User.id).filter_by(username='qa-transfer').scalar()
    accounts.apply(worker_id, 'approve', by='qa-admin')
    agent = agents.create(worker_id, self_service=True, by='qa-transfer')
    code = agents.issue_code(agent.id, by='qa-transfer')
    _, token = agents.exchange(code, host='QA-PC', harness='hermes', versions={})
    assert agents.authenticate(token).department_id == old_id
    accounts.set_department(worker_id, new_id)
    assert agents.authenticate(token) is None
    replacement = agents.create(worker_id, self_service=True, by='qa-transfer')
    assert replacement.department_id == new_id
