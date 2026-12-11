import uuid

from app.db import Department, Employee, EmployeeDepartment, SessionLocal


def test_organization_entry_opens_map_and_renders_manager_once(client):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as session:
        first = Department(name=f"Технический отдел {suffix}")
        second = Department(name=f"ОПО {suffix}")
        manager = Employee(name=f"Заместитель {suffix}", position="Заместитель директора")
        session.add_all([first, second, manager])
        session.flush()
        session.add_all([
            EmployeeDepartment(employee_id=manager.id, department_id=first.id,
                               role="Руководитель", is_primary=True),
            EmployeeDepartment(employee_id=manager.id, department_id=second.id,
                               role="Руководитель", is_primary=True),
        ])
        session.commit()
        manager_id = manager.id

    redirect = client.get("/organization", follow_redirects=False)
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/departments?view=map"
    response = client.get("/organization")
    assert response.status_code == 200
    assert response.url.path == "/departments" and response.url.params["view"] == "map"
    assert 'id="org-map-canvas"' in response.text
    assert 'id="org-map-data"' in response.text
    assert f"Технический отдел {suffix}" in response.text
    assert f"ОПО {suffix}" in response.text
    # The manager is rendered once as a graph node, not duplicated per department.
    assert response.text.count(f'data-node-key="employee:{manager_id}"') == 1


def test_organization_entry_requires_superuser(client):
    from fastapi.testclient import TestClient

    from app import accounts

    accounts.create_user("org-viewer", "org-viewer-test-password", "user", "test")
    with TestClient(client.app) as other:
        signed_out = other.get("/organization", follow_redirects=False)
        assert signed_out.status_code == 303
        assert signed_out.headers["location"] == "/login"
        other.post("/login", data={"username": "org-viewer", "password": "org-viewer-test-password"})
        assert other.get("/organization", follow_redirects=False).status_code == 403


def test_drag_assignment_creates_membership_without_duplicating_employee(client):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as session:
        first = Department(name=f"Отдел A {suffix}")
        second = Department(name=f"Отдел B {suffix}")
        employee = Employee(name=f"Сотрудник {suffix}")
        session.add_all([first, second, employee])
        session.commit()
        first_id, second_id, employee_id = first.id, second.id, employee.id

    first_response = client.post(
        f"/api/org/departments/{first_id}/members/{employee_id}",
        json={"is_head": True, "role": "Заместитель директора"},
    )
    second_response = client.post(
        f"/api/org/departments/{second_id}/members/{employee_id}",
        json={"is_head": True},
    )
    assert first_response.status_code == 200
    assert second_response.status_code == 200

    with SessionLocal() as session:
        employee = session.get(Employee, employee_id)
        assert employee is not None
        assert len(employee.department_memberships) == 2
        assert all(item.is_primary for item in employee.department_memberships)
        assert session.query(Employee).filter_by(name=f"Сотрудник {suffix}").count() == 1


def test_quick_create_saves_full_employee_profile_and_department_assignment(client):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as session:
        department = Department(name=f"Отдел быстрого добавления {suffix}")
        session.add(department)
        session.commit()
        department_id = department.id

    response = client.post("/api/org/employees", json={
        "name": f"Новый инженер {suffix}",
        "position": "Инженер АСУ ТП",
        "aliases": "Инженер, Иван",
        "competencies": "PLC, SCADA",
        "responsibilities": "Разработка и сопровождение",
        "context": "Согласует изменения с руководителем",
        "department_id": department_id,
        "department_role": "Ведущий инженер",
        "department_responsibilities": "Пусконаладка",
        "is_head": True,
    })
    assert response.status_code == 201
    with SessionLocal() as session:
        employee = session.query(Employee).filter_by(name=f"Новый инженер {suffix}").one()
        assert employee.position == "Инженер АСУ ТП"
        assert employee.competencies == "PLC, SCADA"
        assert employee.responsibilities == "Разработка и сопровождение"
        assert employee.context == "Согласует изменения с руководителем"
        assert len(employee.department_memberships) == 1
        membership = employee.department_memberships[0]
        assert membership.department_id == department_id
        assert membership.role == "Ведущий инженер"
        assert membership.responsibilities == "Пусконаладка"
        assert membership.is_primary is True


def test_editing_employee_preserves_primary_and_multiple_department_links(client):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as session:
        first = Department(name=f"Отдел сохранения A {suffix}")
        second = Department(name=f"Отдел сохранения B {suffix}")
        employee = Employee(name=f"Руководитель до правки {suffix}", position="Инженер")
        session.add_all([first, second, employee])
        session.flush()
        session.add_all([
            EmployeeDepartment(employee_id=employee.id, department_id=first.id,
                               role="Начальник первого", is_primary=True),
            EmployeeDepartment(employee_id=employee.id, department_id=second.id,
                               role="Заместитель второго", is_primary=True),
        ])
        session.commit()
        first_id, second_id, employee_id = first.id, second.id, employee.id

    response = client.post("/employees", data={
        "id": str(employee_id),
        "name": f"Руководитель после правки {suffix}",
        "position": "Главный инженер",
        "active": "on",
        "department_ids": [str(first_id), str(second_id)],
        f"department_role_{first_id}": "Руководитель первого отдела",
        f"department_role_{second_id}": "Руководитель второго отдела",
    }, follow_redirects=False)
    assert response.status_code == 303

    with SessionLocal() as session:
        employee = session.get(Employee, employee_id)
        assert employee.name == f"Руководитель после правки {suffix}"
        memberships = {item.department_id: item for item in employee.department_memberships}
        assert set(memberships) == {first_id, second_id}
        assert memberships[first_id].is_primary is True
        assert memberships[second_id].is_primary is True
        assert memberships[first_id].role == "Руководитель первого отдела"
        assert memberships[second_id].role == "Руководитель второго отдела"



def test_drag_move_transfers_membership_and_keeps_employee_record(client):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as session:
        source = Department(name=f"Исходный отдел {suffix}")
        target = Department(name=f"Целевой отдел {suffix}")
        employee = Employee(name=f"Перемещаемый сотрудник {suffix}")
        session.add_all([source, target, employee])
        session.flush()
        session.add(EmployeeDepartment(
            employee_id=employee.id, department_id=source.id,
            role="Старший инженер", responsibilities="Пусконаладка", is_primary=True,
        ))
        session.commit()
        source_id, target_id, employee_id = source.id, target.id, employee.id

    response = client.post(
        f"/api/org/departments/{target_id}/members/{employee_id}",
        json={"move_from_department_id": source_id, "is_head": True},
    )
    assert response.status_code == 200
    assert response.json()["moved"] is True

    with SessionLocal() as session:
        employee = session.get(Employee, employee_id)
        assert employee is not None
        memberships = list(employee.department_memberships)
        assert len(memberships) == 1
        assert memberships[0].department_id == target_id
        assert memberships[0].role == "Старший инженер"
        assert memberships[0].responsibilities == "Пусконаладка"
        assert memberships[0].is_primary is True
        assert session.query(Employee).filter_by(name=f"Перемещаемый сотрудник {suffix}").count() == 1


def test_unassign_removes_department_link_but_keeps_employee_and_other_departments(client):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as session:
        first = Department(name=f"Отдел для снятия {suffix}")
        second = Department(name=f"Сохраняемый отдел {suffix}")
        employee = Employee(name=f"Сотрудник с несколькими отделами {suffix}")
        session.add_all([first, second, employee])
        session.flush()
        session.add_all([
            EmployeeDepartment(employee_id=employee.id, department_id=first.id),
            EmployeeDepartment(employee_id=employee.id, department_id=second.id, is_primary=True),
        ])
        session.commit()
        first_id, second_id, employee_id = first.id, second.id, employee.id

    response = client.post(
        f"/api/org/employees/{employee_id}/unassign",
        json={"department_id": first_id},
    )
    assert response.status_code == 200

    with SessionLocal() as session:
        employee = session.get(Employee, employee_id)
        assert employee is not None
        assert len(employee.department_memberships) == 1
        assert employee.department_memberships[0].department_id == second_id
        assert employee.department_memberships[0].is_primary is True


def test_concurrent_quick_creation_rejects_normalized_duplicate(client):
    from concurrent.futures import ThreadPoolExecutor

    from fastapi.testclient import TestClient

    from app.main import app

    def create(c, name):
        return c.post('/api/org/employees', json={'name': name}, headers={'Accept': 'application/json'})

    names = [f'Synthetic employee {i}' for i in range(40)]
    with TestClient(app) as other, ThreadPoolExecutor(2) as pool:
        other.post('/login', data={'username': 'sysai', 'password': 'pw'})
        assert other.get('/organization').status_code == 200
        for name in names:
            first = pool.submit(create, client, name)
            second = pool.submit(create, other, f' {name.swapcase()} ')
            responses = [first.result(), second.result()]
            assert sorted(r.status_code for r in responses) == [201, 409]
            rejected = next(r for r in responses if r.status_code == 409)
            assert 'уже есть в справочнике' in rejected.json()['detail']
    with SessionLocal() as session:
        saved = [row.name.casefold() for row in session.query(Employee).all()
                 if row.name.casefold().startswith('synthetic employee ')]
        assert sorted(saved) == sorted(name.casefold() for name in names)


def test_quick_create_preserves_existing_same_name_records(client):
    with SessionLocal() as session:
        session.add_all([Employee(name='Existing employee'), Employee(name='EXISTING EMPLOYEE')])
        session.commit()
    assert client.post('/api/org/employees', json={'name': ' Existing Employee '}).status_code == 409
    with SessionLocal() as session:
        assert sorted(row.name for row in session.query(Employee).all()
                      if row.name.casefold() == 'existing employee') == ['EXISTING EMPLOYEE', 'Existing employee']
