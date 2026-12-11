"""Transactional department map editor checks using the synthetic test database."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from app.db import Department, Employee, EmployeeDepartment, OrgRelation, SessionLocal, Setting


@pytest.fixture
def sample():
    with SessionLocal() as session:
        a, b, c = [Department(name=label) for label in ('Map origin', 'Map target', 'Map third')]
        person, head = [Employee(name=label) for label in ('Map person', 'Map head')]
        session.add_all([a, b, c, person, head])
        session.flush()
        session.add_all([
            EmployeeDepartment(department_id=a.id, employee_id=person.id, is_primary=True,
                               role='Engineer', responsibilities='Plans'),
            EmployeeDepartment(department_id=c.id, employee_id=person.id, role='Reviewer'),
            EmployeeDepartment(department_id=b.id, employee_id=head.id, is_primary=True),
        ])
        session.commit()
        return a.id, b.id, c.id, person.id, head.id


def test_move_is_atomic_and_does_not_transfer_head_or_remove_other_memberships(client, sample):
    a, b, c, person, head = sample
    move = dict(department_id=b, employee_id=person, move_from_department_id=a, map_x=0, map_y=321.5)
    assert client.post('/departments/map/assign', json=move).json() == {'ok': True}
    assert client.post('/departments/map/assign', json={**move, 'map_y': 123}).status_code == 409
    with SessionLocal() as session:
        rows = {m.department_id: m for m in session.query(EmployeeDepartment).filter_by(employee_id=person)}
        assert set(rows) == {b, c}
        assert (rows[b].role, rows[b].responsibilities, rows[b].is_primary) == ('Engineer', 'Plans', False)
        assert rows[c].role == 'Reviewer'
        assert session.query(EmployeeDepartment).filter_by(department_id=b, is_primary=True).one().employee_id == head
        assert session.get(Employee, person).map_y == 321.5


def test_assignment_preserves_head_and_omitted_fields(client, sample):
    a, b, c, person, head = sample
    assert client.post('/departments/map/assign', json={'department_id': a, 'employee_id': person, 'role': 'Lead'}).status_code == 200
    with SessionLocal() as session:
        member = session.query(EmployeeDepartment).filter_by(department_id=a, employee_id=person).one()
        assert (member.role, member.responsibilities, member.is_primary) == ('Lead', 'Plans', True)


@pytest.mark.parametrize('invalid', [dict(map_x=2), dict(map_x=2, map_y='nan'), dict(map_x=-1, map_y=2),
                                      dict(map_x=True, map_y=2), dict(employee_id=1.1), dict(is_primary='false')])
def test_invalid_assignment_neither_adds_nor_moves(client, sample, invalid):
    a, b, c, person, head = sample
    body = dict(department_id=b, employee_id=person, move_from_department_id=a)
    assert client.post('/departments/map/assign', json={**body, **invalid}).status_code == 400
    with SessionLocal() as session:
        assert {m.department_id for m in session.query(EmployeeDepartment).filter_by(employee_id=person)} == {a, c}
        assert session.get(Employee, person).map_x is None


def _edge(parent, child, **options):
    return dict(source_type='department', source_id=parent, target_type='department', target_id=child, **options)


def test_parent_replacement_cycle_and_stale_checks_preserve_existing_parent(client, sample):
    a, b, c, *_ = sample
    route = '/departments/map/relation'
    assert client.post(route, json=_edge(a, b)).json() == {'ok': True}
    assert client.post(route, json=_edge(b, c)).json() == {'ok': True}
    with SessionLocal() as session:
        previous = session.query(OrgRelation).filter_by(source_id=a, target_id=b).one().id
    assert client.post(route, json=_edge(c, b, replace_relation_id=previous)).status_code == 409
    assert client.post(route, json=_edge(a, c, replace_relation_id=previous)).status_code == 409
    with SessionLocal() as session:
        assert {(edge.source_id, edge.target_id) for edge in session.query(OrgRelation)} == {(a, b), (b, c)}
    # Move the child to the company root instead, then remove its explicit link.
    assert client.post(route, json=dict(source_type='company', source_id=1, target_type='department', target_id=b,
                                        replace_relation_id=previous)).json() == {'ok': True}
    assert client.post(route, json=_edge(a, b, replace_relation_id=previous)).status_code == 409
    with SessionLocal() as session:
        root_link = session.query(OrgRelation).filter_by(source_type='company', target_id=b).one().id
        assert session.get(OrgRelation, previous) is None
    assert client.post(f'{route}/{root_link}/delete').json() == {'ok': True}
    with SessionLocal() as session:
        assert {(edge.source_id, edge.target_id) for edge in session.query(OrgRelation)} == {(b, c)}
        assert session.get(Department, b) is not None


def _rendered_department(client, department_id):
    response = client.get('/departments?view=map')
    raw = re.search(r'<script type="application/json" id="org-map-data">(.*?)</script>', response.text, re.S)[1]
    return next(row for row in json.loads(raw)['departments'] if row['id'] == department_id)


def test_reset_clears_positions_without_removing_links_and_is_guarded(client, sample):
    a, b, _, person, _ = sample
    assert client.post('/departments/map/relation', json=_edge(a, b)).status_code == 200
    for node in (dict(node_type='department', department_id=a), dict(node_type='employee', employee_id=person),
                 dict(node_type='company')):
        assert client.post('/departments/map/position', json={**node, 'map_x': 0, 'map_y': 998.25}).json() == {'ok': True}
    with SessionLocal() as session:
        assert session.get(Department, a).map_y == session.get(Employee, person).map_y == 998.25
        assert float(session.get(Setting, 'org_map_root_y').value) == 998.25
    rendered = _rendered_department(client, a)
    assert (rendered['map_x'], rendered['map_y']) == (0, 998.25)
    with TestClient(client.app) as signed_out:
        assert signed_out.post('/departments/map/reset-layout', follow_redirects=False).status_code == 303
    assert client.post('/departments/map/reset-layout').json() == {'ok': True}
    assert client.post('/departments/map/reset-layout').json() == {'ok': True}
    with SessionLocal() as session:
        department, employee = session.get(Department, a), session.get(Employee, person)
        assert (department.map_x, department.map_y, employee.map_x, employee.map_y) == (None,) * 4
        assert session.get(Setting, 'org_map_root_x') is session.get(Setting, 'org_map_root_y') is None
        assert session.query(OrgRelation).count() == 1
        assert session.query(EmployeeDepartment).count() == 3
    rendered = _rendered_department(client, a)
    assert rendered['map_x'] is rendered['map_y'] is None


def test_map_write_routes_require_superuser(client, sample):
    from app import accounts

    a, b, _, person, _ = sample
    accounts.create_user('map-viewer', 'map-viewer-test-password', 'user', 'test')
    with TestClient(client.app) as viewer:
        viewer.post('/login', data={'username': 'map-viewer', 'password': 'map-viewer-test-password'})
        for path, body in (
            ('position', dict(node_type='department', department_id=a, map_x=23, map_y=57)),
            ('assign', dict(department_id=b, employee_id=person)),
            ('relation', _edge(a, b)),
            ('relation/1/delete', {}),
            ('reset-layout', {}),
        ):
            assert viewer.post(f'/departments/map/{path}', json=body, follow_redirects=False).status_code == 403


def test_deleting_department_only_cleans_up_its_relations(client, sample):
    a, b, c, person, _ = sample
    route = '/departments/map/relation'
    for parent, child in [(a, b), (b, c), (a, c)]:
        assert client.post(route, json=_edge(parent, child)).status_code == 200
    assert client.post(f'/departments/{b}/delete', follow_redirects=False).status_code == 303
    with SessionLocal() as session:
        assert session.get(Department, b) is None
        assert session.get(Employee, person) is not None
        assert {(edge.source_id, edge.target_id) for edge in session.query(OrgRelation)} == {(a, c)}


def test_explicit_head_changes_and_inactive_target(client, sample):
    a, b, c, person, head = sample
    assign = '/departments/map/assign'
    body = dict(department_id=b, employee_id=person)
    assert client.post(assign, json={**body, 'is_primary': True}).status_code == 200
    with SessionLocal() as session:
        assert session.query(EmployeeDepartment).filter_by(department_id=b, is_primary=True).one().employee_id == person
        assert session.query(EmployeeDepartment).filter_by(department_id=a, is_primary=True).one().employee_id == person
    assert client.post(f'/departments/{b}/head', data={'employee_id': head}, follow_redirects=False).status_code == 303
    with SessionLocal() as session:
        assert session.query(EmployeeDepartment).filter_by(department_id=b, is_primary=True).one().employee_id == head
        session.get(Department, b).active = False
        session.commit()
    assert client.post(assign, json={**body, 'move_from_department_id': a}).status_code == 400
    with SessionLocal() as session:
        assert session.query(EmployeeDepartment).filter_by(department_id=a, employee_id=person).one().is_primary


def test_only_real_move_without_new_coordinates_unpins_employee(client, sample):
    a, b, c, person, head = sample
    with SessionLocal() as session:
        for row in (session.get(Employee, person), session.get(Employee, head), session.get(Department, b)):
            row.map_x, row.map_y = 20, 30
        session.commit()
    route = '/departments/map/assign'
    body = dict(employee_id=person, department_id=b)
    assert client.post(route, json=body).json() == {'ok': True}
    assert client.post(route, json={**body, 'move_from_department_id': b}).json() == {'ok': True}
    with SessionLocal() as session:
        employee = session.get(Employee, person)
        assert (employee.map_x, employee.map_y) == (20, 30)
    assert client.post(route, json={**body, 'move_from_department_id': a}).json() == {'ok': True}
    with SessionLocal() as session:
        employee = session.get(Employee, person)
        assert (employee.map_x, employee.map_y) == (None, None)
        for row in (session.get(Employee, head), session.get(Department, b)):
            assert (row.map_x, row.map_y) == (20, 30)
