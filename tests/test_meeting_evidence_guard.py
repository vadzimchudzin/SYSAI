import pytest

from app import analyze, pipeline
from app.db import Employee, Meeting, SessionLocal, Task
from test_analysis import EMPLOYEES, MEETING_DATE, empty_report, segment, setup_llm, task


def extract(monkeypatch, lines, *tasks):
    setup_llm(monkeypatch, lambda _: empty_report(tasks=list(tasks)))
    return analyze.analyze([segment(i, line) for i, line in enumerate(lines)],
                           EMPLOYEES, {"report_model": "test"}, MEETING_DATE)


@pytest.mark.parametrize("spoken", ["Анна, не покупаем сервер.", "Если бы Анна купила сервер, было бы проще."])
def test_negative_and_hypothetical_purchase_are_never_autoexecuted(monkeypatch, spoken):
    output = extract(monkeypatch, [spoken], task("Купить сервер", spoken, "00:00"))
    assert output["requires_review"] is True


def test_invented_payment_terms_are_replaced_by_source_quote(monkeypatch):
    spoken = "Анна проверит поставщика."
    invented = dict(task("Проверить поставщика", spoken, "00:00"),
                    description="Купить сервер и внести аванс 50 000 рублей.")
    output = extract(monkeypatch, [spoken], invented)
    assert output["tasks"][0]["description"] == spoken
    assert "50 000" not in str(output)


@pytest.mark.parametrize("evidence, other", [("до пятницы", "Борис ответит до пятницы."),
                                               ("сверит отчёт", "На улице дождь.")])
def test_deadline_from_other_work_or_non_date_is_removed(monkeypatch, evidence, other):
    spoken = "Анна сверит отчёт."
    proposed = dict(task("Сверить отчёт", spoken, "00:00"),
                    deadline="2026-10-09", deadline_quote=evidence)
    output = extract(monkeypatch, [spoken, other], proposed)
    assert output["requires_review"]
    assert not any(row.get("deadline") for row in output["tasks"])


def test_linked_due_date_and_explicit_person_stay_in_draft(monkeypatch):
    spoken = "Анна сверит отчёт до пятницы."
    proposed = dict(task("Сверить отчёт", spoken, "00:00"),
                    deadline="2026-10-09", deadline_quote="до пятницы")
    output = extract(monkeypatch, [spoken], proposed)
    assert output["requires_review"]
    assert output["tasks"][0]["deadline"] == "2026-10-09"
    assert output["tasks"][0]["employee_id"] == 1


def test_unmentioned_employee_is_a_suggestion_not_an_assignment(monkeypatch):
    spoken = "Нужно сверить отчёт."
    output = extract(monkeypatch, [spoken], task("Сверить отчёт", spoken, "00:00", employee_id=2))
    row = output["tasks"][0]
    assert row["employee_id"] is None and not row["assignee_name"]
    assert row["suggested_assignee_id"] == 2
    assert row["suggested_assignee_name"] == "Борис Иванов"


def test_exact_short_duplicates_collapse_but_different_work_stays(monkeypatch):
    anna, boris = "Анна сверит отчёт за май.", "Борис сверит отчёт за июнь."
    first = task("Сверить отчёт", anna, "00:00")
    second = task("Сверить отчёт", boris, "00:05", employee_id=2)
    output = extract(monkeypatch, [anna, boris], first, dict(first, description="выдуманные детали"), second)
    assert [row["quote"] for row in output["tasks"]] == [anna, boris]


@pytest.mark.parametrize("quoted, expected_size", [("Анна сверит отчёт за май.", 0),
                                                    ("Анна сверит отчёт за июнь.", 1)])
def test_cross_meeting_repeat_needs_matching_source_not_just_model_marker(quoted, expected_size):
    old_id = pipeline.create_meeting("old.wav", meeting_date=MEETING_DATE)
    new_id = pipeline.create_meeting("new.wav", meeting_date=MEETING_DATE)
    with SessionLocal() as session:
        owner = Employee(name="Анна")
        session.add(owner)
        session.flush()
        old = Task(title="Сверить отчёт", assignee_id=owner.id, status="in_progress", executor="person",
                   source_quote="Анна сверит отчёт за май.")
        previous_meeting = session.get(Meeting, old_id)
        previous_meeting.tasks.append(old)
        session.commit()
        proposed = dict(task("Сверить отчёт", quoted, "00:00", owner.id), repeat_candidate=True)
        output = pipeline._review_open_task_matches(session, new_id, {"tasks": [proposed]})
        assert output["requires_review"] and len(output["tasks"]) == expected_size
        assert f"#{old.id}" in str(output["assignment_notes"])
