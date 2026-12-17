"""The cabinet uses the same guarded photo URL, including fragments and map data."""
import json
import re

from app import avatars
from app.db import Department, Employee, EmployeeDepartment, MeetingAlert, SessionLocal


def test_employee_photos_across_cabinet(client):
    key = "avatars/employee-private.png"
    with SessionLocal() as db:
        person = Employee(name="Анна Орлова", photo_key=key)
        other = Employee(name="Михаил Волков")
        dept = Department(name="Проектирование")
        db.add_all([person, other, dept])
        db.flush()
        db.add(EmployeeDepartment(employee_id=person.id, department_id=dept.id))
        db.add(MeetingAlert(recipients=[person.id, other.id]))
        db.commit()
        eid, other_id, photo = person.id, other.id, avatars.employee_url(person)

    assert photo.startswith(f"/avatars/employee/{eid}?v=")
    for path, copies in [(f"/employees?edit={eid}", 2), (f"/employees/panel?edit={eid}", 1),
                         ("/departments?view=list", 1), ("/organization", 1), ("/reminders", 2)]:
        response = client.get(path)
        assert response.status_code == 200
        assert key not in response.text
        assert f"/avatars/employee/{other_id}" not in response.text
        assert response.text.count(f'src="{photo}"') == copies, path
        assert "АО" in response.text
        if path == "/organization":
            raw = re.search(r'<script type="application/json" id="org-map-data">(.*?)</script>', response.text, re.S)[1]
            photos = {e["id"]: e["photo"] for e in json.loads(raw)["employees"]}
            assert photos[eid] == photo and photos[other_id] == ""
            assert "МВ" in response.text
