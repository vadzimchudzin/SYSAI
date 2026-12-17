"""The agent can show its linked employee's current picture without panel cookies or a signed URL."""
import base64

from app import avatars, storage
from app.db import Employee, SessionLocal
from app.net.models import NetAgent

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/aXkAAAAASUVORK5CYII=")
PATH = "/agents/api/employee-photo"


def test_linked_photo_replaced_removed_and_scoped(client, net_agent, monkeypatch):
    headers = net_agent["headers"]
    assert client.get(PATH).status_code == 401
    assert client.get(PATH, headers=headers).status_code == 204
    with SessionLocal() as s:
        employee = Employee(name="Тест", photo_key="avatars/test.png")
        other = Employee(name="Тест", photo_key="avatars/other.png")
        s.add_all([employee, other])
        s.flush()
        s.get(NetAgent, net_agent["id"]).employee_id = employee.id
        s.commit()
        eid, other_id, url = employee.id, other.id, avatars.employee_url(employee)

    reads = []

    def read(key, limit):
        assert limit == avatars.MAX_BYTES + 1
        reads.append(key)
        return PNG

    monkeypatch.setattr(storage, "get_bytes", read)
    first = client.get(f"{PATH}?employee_id={other_id}", headers=headers)
    assert first.content == PNG and first.headers["content-type"] == "image/png"
    assert "no-store" in first.headers["cache-control"]
    conditional = {**headers, "If-None-Match": first.headers["etag"]}
    assert client.get(PATH, headers=conditional).status_code == 304
    assert reads == ["avatars/test.png"]
    for path in ["/agents", "/agents/swarm", f"/agents/{net_agent['id']}"]:
        page = client.get(path).text
        assert url in page and "avatars/test.png" not in page and f"/avatars/employee/{other_id}?" not in page
    with SessionLocal() as s:
        employee = s.get(Employee, eid)
        employee.photo_key = "avatars/replaced.png"
        assert url != avatars.employee_url(employee)
        s.commit()
    second = client.get(PATH, headers=conditional)
    assert second.status_code == 200 and second.headers["etag"] != first.headers["etag"]
    assert reads[-1] == "avatars/replaced.png"
    monkeypatch.setattr(storage, "get_bytes", lambda *a, **kw: b"broken")
    assert client.get(PATH, headers=headers).status_code == 503
    with SessionLocal() as s:
        s.get(Employee, eid).photo_key = ""
        s.commit()
    assert client.get(PATH, headers=conditional).status_code == 204


def test_employee_photo_in_meeting_and_staff_tools(client, monkeypatch):
    from app import bitrix_sync
    from app.db import Meeting, Task

    # The employee matching table is only visible when Bitrix24 is configured.
    monkeypatch.setattr(bitrix_sync, "configured", lambda: True)
    with SessionLocal() as s:
        employee = Employee(name="Анна Пример", photo_key="avatars/test.png", telegram_chat_id="123")
        s.add(employee)
        s.flush()
        meeting = Meeting(title="План", status="done", report={"title": "План"},
                          participants={"people": [{"employee_id": employee.id}]})
        s.add(meeting)
        s.flush()
        s.add(Task(meeting_id=meeting.id, title="Проверить заявку", assignee_id=employee.id))
        s.commit()
        eid, mid, url = employee.id, meeting.id, avatars.employee_url(employee)
    for path in [f"/meetings/{mid}", "/memory", f"/memory/people/{eid}", "/settings", "/integrations", "/ai/autonomy"]:
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.text.count(f'src="{url}"') >= (3 if path.startswith("/meetings/") else 1), path
        assert "avatars/test.png" not in response.text
