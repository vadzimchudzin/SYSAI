"""Choices made by tapping: day chips, people chips and quick picks instead of checkbox squares."""
import re
from pathlib import Path

from app import settings_store

CSS = (Path(__file__).resolve().parents[1] / "app" / "static" / "style.css").read_text(encoding="utf-8")
JS = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")


def test_reminder_days_are_tapped_and_have_quick_picks(client):
    page = client.get("/reminders").text
    assert page.count('<label class="day"><input type="checkbox" name="weekdays"') == 7
    for label, values in (("Будни", "0,1,2,3,4"), ("Каждый день", "all"), ("Выходные", "5,6")):
        assert f'data-pick-for="weekdays" data-pick-set="{values}">{label}<' in page
    assert 'data-pick-for="recipients" data-pick-set="all">Всех<' in page


def test_settings_days_are_chips_and_the_digest_day_is_one_tap(client):
    settings_store.set_many({"ai_employee": True})  # quiet days live in the AI-employee group
    page = client.get("/settings").text
    assert page.count('<label class="day"><input type="checkbox" name="quiet_days"') == 7
    assert len(re.findall(r'<input type="radio" name="digest_weekday" value="\d"', page)) == 7
    assert '<select name="digest_weekday">' not in page


def test_settings_still_save_the_days(client):
    settings_store.set_many({"ai_employee": True})
    client.post("/settings", data={"present_quiet_days": "1", "quiet_days": ["5", "6"], "digest_weekday": "4"})
    page = client.get("/settings").text
    assert re.search(r'name="quiet_days" value="5" checked', page) and re.search(r'name="quiet_days" value="6" checked', page)
    assert not re.search(r'name="quiet_days" value="0" checked', page)
    assert re.search(r'name="digest_weekday" value="4" checked', page)


def test_a_picker_never_shows_the_checkbox_square():
    # the global custom checkbox comes later in the file and once won over «.chip input {display:none}»
    rule = CSS.index(":is(.chip, .day, .person, .toggle, .radio-cards label, .seg-switch label) > input")
    assert rule > CSS.index("input[type=checkbox], input[type=radio] { appearance: none;")
    assert "opacity: 0" in CSS[rule:rule + 400]
    assert "[data-pick-set]" in JS and "dataset.pickFor" in JS
