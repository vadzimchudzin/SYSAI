import pytest
from starlette.datastructures import FormData
from app import ai_reports, settings_store


def form(**changes):
    values = {'present_ai_report': '1', 'ai_report_frequency': 'weekly',
              'ai_report_time': '09:30', 'ai_report_weekday': '0', 'ai_report_recipients': '7'}
    values.update(changes)
    return FormData(values)


def test_report_reuses_persistent_scheduler_settings():
    values = ai_reports.clean(form(), {7})
    settings_store.set_many(values)
    saved = ai_reports.current()
    assert saved['frequency'] == 'weekly'
    assert saved['recipients'] == [7]
    assert saved['hour'] == 9 and saved['minute'] == 30


@pytest.mark.parametrize('changes', [{'ai_report_recipients': '8'}, {'ai_report_time': '25:99'},
                                    {'ai_report_frequency': 'unknown'}, {'ai_report_weekday': '7'}])
def test_invalid_report_never_changes_settings(changes):
    with pytest.raises(ValueError):
        ai_reports.clean(form(**changes), {7})


def test_enabled_report_requires_explicit_recipient():
    f = FormData({'present_ai_report': '1', 'ai_report_frequency': 'weekly',
                  'ai_report_time': '09:30', 'ai_report_weekday': '0'})
    with pytest.raises(ValueError):
        ai_reports.clean(f, {7})


def test_legacy_form_leaves_report_unchanged():
    assert ai_reports.clean(FormData({}), set()) == {}
