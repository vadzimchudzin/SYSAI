"""Сияй: whom she answers at any hour, replies in a few messages like a person, her name as in Telegram, her chain on
the A2A map (the person, the memory, the base, the model, the skills, the agents she asked)."""
import datetime as dt

import pytest

from app import agent, ai_agents, ai_character, ai_presence, ai_talk, settings_store, userbot
from app.db import ConversationMessage, SessionLocal
from tests.test_ai_mode import FakeModel, incoming, make_meeting  # noqa: F401  the same fakes as the AI-mode tests
from tests.test_ai_mode import tgacc, model  # noqa: F401  fixtures

NIGHT = dt.datetime(2026, 12, 1, 23, 30, tzinfo=dt.timezone.utc)


# ----------------------------------------------------------------------------- a reply as a person writes it
def test_paragraphs_become_messages_and_the_smile_goes_alone():
    parts = ai_talk.split_reply("Привет! Да, видела смету.\n\nСейчас гляну, что там с цифрами, и напишу)))", True)
    assert parts == ["Привет! Да, видела смету.", "Сейчас гляну, что там с цифрами, и напишу", ")))"]


def test_a_list_or_an_off_switch_stays_one_message():
    listy = "Вот что осталось:\n\n- смета\n- договор"
    assert ai_talk.split_reply(listy, True) == [listy]
    assert ai_talk.split_reply("Раз\n\nДва)))", False) == ["Раз\n\nДва)))"]


def test_a_closing_bracket_of_a_note_is_no_smile():
    assert ai_talk.split_reply("Задачу перенесла на завтра (см. задачу 5)", True) == ["Задачу перенесла на завтра (см. задачу 5)"]


def test_too_many_paragraphs_are_kept_to_four():
    parts = ai_talk.split_reply("\n\n".join(f"Мысль {i}" for i in range(7)), True)
    assert len(parts) == ai_talk.MAX_PARTS and parts[-1].startswith("Мысль 3")


# ----------------------------------------------------------------------------- whom she answers at any hour
def test_the_director_is_answered_at_night_others_wait_for_working_hours():
    settings_store.set_many({"quiet_from_hour": 21, "quiet_to_hour": 9, "quiet_days": [5, 6],
                             "ai_talk": {"anytime": ["director", "reviewer", "admin"], "others": "work"}})
    assert ai_talk.wait_until({"director": True}, NIGHT) is None
    assert ai_talk.wait_until({"reviewer": True}, NIGHT) is None
    assert ai_talk.wait_until({"employee_id": 3}, NIGHT) is not None
    saturday = dt.datetime(2026, 12, 5, 12, 0, tzinfo=dt.timezone.utc)
    assert ai_talk.wait_until({"employee_id": 3}, saturday) is not None   # working hours only: not on a day off
    settings_store.set_many({"ai_talk": {"anytime": [], "others": "night"}})
    assert ai_talk.wait_until({"employee_id": 3}, saturday) is None       # the old rule: only the night holds
    assert ai_talk.wait_until({"director": True}, NIGHT) is not None      # the director unticked: the night holds too


def test_the_form_of_her_tab():
    got = ai_talk.clean({"talk_anytime_director": "1", "talk_anytime_admin": "1", "talk_others": "work", "talk_split": "1"})
    assert got == {"anytime": ["director", "admin"], "others": "work", "split": True}


def test_an_anytime_chat_passes_the_quiet_hours(tgacc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(userbot, "quiet_until", lambda *a, **kw: NIGHT)
    with pytest.raises(userbot.QuietHours):
        userbot.send_message("@ivan", "ночью", answering=True)
    with ai_talk.anytime_for("@boss"):
        with pytest.raises(userbot.QuietHours):
            userbot.send_message("@ivan", "другому — нет", answering=True)
        assert userbot.send_message("@boss", "директору — сразу", answering=True)["message_id"]
    assert tgacc.sent[-1][1] == "директору — сразу"


def test_a_reply_goes_as_a_few_messages(tgacc, model):  # noqa: F811
    make_meeting(task_status="sent")
    model.decisions.append({"reply": "Привет, Иван!\n\nСмету видела, всё ок)))", "actions": []})
    agent.handle_incoming(incoming(text="привет, ну что там со сметой?"))
    texts = [m[1] for m in tgacc.sent]
    assert texts[-3:] == ["Привет, Иван!", "Смету видела, всё ок", ")))"]
    with SessionLocal() as s:
        mine = [m.text for m in s.query(ConversationMessage).filter_by(role="assistant").order_by(ConversationMessage.id)]
    assert mine[-3:] == texts[-3:]


# ----------------------------------------------------------------------------- her manner and her name
def test_the_manner_takes_the_sample_and_initiative():
    c = ai_character.clean({"char_initiative": "5", "char_sample": "— привет)) как ты?\n— норм, а ты?"})
    text = ai_character.manner(c)
    assert "как ты?" in text and "не факты" in text
    assert "сама узнаёшь, как дела" in text
    assert "ИИ-сотрудница" in text and "грубит" in text


def test_her_name_is_the_telegram_one(tgacc):  # noqa: F811
    assert userbot.display_name() == "Алексей Помощник"
    tgacc.whoami = lambda: {"id": 1, "name": "Сияй", "first_name": "Сияй", "username": "", "phone": ""}
    assert userbot.refresh_me(force=True)["name"] == "Сияй"
    assert userbot.display_name() == "Сияй" and settings_store.get("userbot_me")["name"] == "Сияй"


def test_without_an_account_she_is_siyai(monkeypatch):
    monkeypatch.setattr(userbot, "_state", {"me": None, "error": "", "connected": False})
    settings_store.set_many({"userbot_me": {}})
    assert userbot.display_name() == "Сияй"


# ----------------------------------------------------------------------------- the agents and the A2A chain
def test_she_asks_only_when_the_message_is_about_agents():
    assert ai_agents.wanted("что сейчас делает агент Ивана?")
    assert ai_agents.wanted("как там opo-ivanov", ["opo-ivanov"])
    assert not ai_agents.wanted("как дела со сметой?")


def test_her_chain_for_the_map():
    at = dt.datetime(2026, 12, 1, 16, 0, tzinfo=dt.timezone.utc)
    rows = [(5, "42", at, "agent_done", {"name": "Иван", "director": True, "model": "openai/gpt-x", "base_hits": 2,
                                          "agents_seen": [7, 9],
                                          "decision": {"recalled": "смета", "actions": [{"type": "remind"}]},
                                          "outcomes": [{"done": True}]})]
    got = ai_presence.chain(rows, {"42": at + dt.timedelta(seconds=20)}, at + dt.timedelta(seconds=25),
                            boss=False, visible={7})
    ids = {n["id"] for n in got["nodes"]}
    assert {"ai:person:директор", "ai:dialog", "ai:base", "model:openai/gpt-x", "ai:skill:remind"} <= ids
    assert all(u["a"] == f"agent:{ai_presence.AI_ID}" for u in got["uses"])
    assert [lk["b"] for lk in got["links"]] == ["agent:7"]          # an agent the viewer does not see is not drawn
    assert "Иван" not in str(got)                                    # who wrote: a superuser only
    assert any(f["text"].startswith("ответила") for f in got["log"])
    boss = ai_presence.chain(rows, {}, at, boss=True)
    assert any(n["name"] == "Иван" for n in boss["nodes"])


def test_her_star_joins_the_field():
    from app.net import a2a
    flow = {"links": [], "map": {"nodes": [{"id": "model:openai/gpt-x", "group": "model", "name": "gpt-x", "w": 3,
                                            "live": False}], "uses": [], "logs": {}, "agents": {}, "feed": []}}
    ai = {"active": True, "id": -1, "name": "Сияй", "doing": "отвечает", "photo": "", "initials": "С",
          "nodes": [{"id": "model:openai/gpt-x", "group": "model", "name": "gpt-x", "w": 1, "live": True},
                    {"id": "ai:dialog", "group": "memory", "name": "Память разговора", "w": 1, "live": True}],
          "uses": [{"a": "agent:-1", "b": "ai:dialog", "w": 1}], "links": [{"a": "agent:-1", "b": "agent:7", "kind": "a2a"}],
          "log": [{"key": "ai1", "at": "2026-12-01T16:00:00+00:00", "agent": -1, "to": "ai:dialog", "text": "x"}]}
    card = a2a.with_ai(flow, ai)
    assert card["agent_id"] == -1 and card["ai"] and card["name"] == "Сияй"
    model_node = next(n for n in flow["map"]["nodes"] if n["id"] == "model:openai/gpt-x")
    assert model_node["w"] == 4 and model_node["live"]
    assert flow["links"][0]["b"] == "agent:7" and flow["map"]["logs"]["-1"] and "-1" in flow["map"]["agents"]


def test_the_director_can_give_her_a_sample_and_initiative():
    from app import agent_skills
    for field, value in (("sample", "— привет)) как сам?"), ("initiative", "5")):
        action = {"type": "sysai_change", "area": "character", "field": field, "value": value}
        assert agent_skills.sysai_change_error(action, agent_skills.Person(director=True)) == ""
        agent_skills.apply_sysai_change(action, "директор")
    c = ai_character.current()
    assert c["sample"] == "— привет)) как сам?" and c["initiative"] == 5


def test_one_audience_per_person_the_highest_flag_decides():
    """`_accept` sets the flags cumulatively: a director is a reviewer too. Unticking «Директор» must hold him."""
    settings_store.set_many({"quiet_from_hour": 21, "quiet_to_hour": 9,
                             "ai_talk": {"anytime": ["reviewer"], "others": "work"}})
    director = {"director": True, "reviewer": True, "full_access": True}
    assert ai_talk.roles_of(director) == {"director"}
    assert ai_talk.wait_until(director, NIGHT) is not None
    assert ai_talk.wait_until({"reviewer": True, "full_access": True}, NIGHT) is None
    settings_store.set_many({"ai_talk": {"anytime": ["full"], "others": "work"}})
    assert ai_talk.wait_until(director, NIGHT) is not None and ai_talk.wait_until({"full_access": True}, NIGHT) is None


def test_a_retry_sends_the_parts_cut_the_first_time(tgacc, model, monkeypatch):  # noqa: F811
    """The splitting switch changed between a failed send and the retry: the rest of the first cut goes, nothing twice."""
    make_meeting(task_status="sent")
    model.decisions.append({"reply": "Первое.\n\nВторое.\n\nИ третье, последнее)))", "actions": []})
    real = userbot.send_message
    calls = {"n": 0}

    def flaky(chat, text, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise userbot.telegram.TelegramError("сеть")
        return real(chat, text, **kw)
    monkeypatch.setattr(userbot, "send_message", flaky)
    agent.handle_incoming(incoming(text="как дела?"))
    settings_store.set_many({"ai_talk": {"split": False}})
    monkeypatch.setattr(userbot, "send_message", real)
    with SessionLocal() as s:
        row_id = s.query(ConversationMessage).filter_by(role="user", status="agent_pending").one().id
    agent.process(row_id)  # the retry
    texts = [m[1] for m in tgacc.sent]
    assert texts[-4:] == ["Первое.", "Второе.", "И третье, последнее", ")))"]


def test_an_action_not_run_yet_draws_no_thread():
    at = dt.datetime(2026, 12, 1, 16, 0, tzinfo=dt.timezone.utc)
    rows = [(6, "42", at, "agent_pending", {"employee_id": 3, "decision": {"actions": [{"type": "remind"}]},
                                             "outcomes": []})]
    got = ai_presence.chain(rows, {}, at)
    assert not any(n["id"] == "ai:skill:remind" for n in got["nodes"])


# ----------------------------------------------------------------------------- regressions of 2026-12-02
def test_the_director_writes_at_night_and_she_answers_at_once(tgacc, model, monkeypatch):  # noqa: F811
    """The whole way at night: accepted, not queued for the morning, every part past the quiet hours."""
    morning = NIGHT + dt.timedelta(hours=7)
    monkeypatch.setattr(userbot, "quiet_until", lambda *a, **kw: morning)
    settings_store.set_many({"director_chat_ids": ["@boss"],
                             "ai_talk": {"anytime": ["director", "admin"], "others": "work"}})
    model.decisions.append({"reply": "Да, тут)\n\nЧто нужно?", "actions": []})
    agent.handle_incoming(incoming(user_id=77, username="boss", text="ты тут?", message_id=31))
    assert [m[1] for m in tgacc.sent][-2:] == ["Да, тут)", "Что нужно?"]
    before = len(tgacc.sent)
    model.decisions.append({"reply": "утром", "actions": []})
    agent.handle_incoming(incoming(user_id=42, username="ivan", text="привет", message_id=32))
    assert len(tgacc.sent) == before  # an ordinary employee waits for the morning


def test_an_observer_can_be_answered_at_any_hour():
    settings_store.set_many({"ai_talk": {"anytime": ["observer"], "others": "work"}})
    observer = {"observer": True, "full_access": True}
    assert ai_talk.roles_of(observer) == {"observer"}
    assert ai_talk.wait_until(observer, NIGHT) is None
    assert "observer" in ai_talk.clean({"talk_anytime_observer": "1"})["anytime"]


def test_one_model_for_ordinary_messages_on_both_pages():
    """The «ИИ-сотрудник» field of the settings and the «Лёгкий» level of her tab are one value."""
    from app import model_tiers
    model_tiers.set_light("openai/gpt-5-mini")
    assert model_tiers.models()["light"] == "openai/gpt-5-mini" == settings_store.get("agent_model")
    got = model_tiers.clean({"tier_light": "google/gemini-3-flash", "tier_base": "light", "tier_max": "medium"})
    assert got["agent_model"] == "google/gemini-3-flash"
    settings_store.set_many(got)
    assert model_tiers.models()["light"] == settings_store.get("agent_model") == "google/gemini-3-flash"


def test_long_reply_and_confirmation_fit_telegram_without_loss():
    for text in ('Список задач\n' + 'Подробный пункт. ' * 700, '🙂' * 5000):
        parts = ai_talk.split_reply(text, enabled=False)
        assert ''.join(parts) == text.strip()
        assert all(len(p.encode('utf-16-le')) // 2 <= 3800 for p in parts)


def test_by_default_an_employee_who_writes_on_a_day_off_is_answered():
    """«Сияй не отвечает в выходные»: without a saved choice only the night holds an answer to an employee."""
    settings_store.set_many({"quiet_from_hour": 21, "quiet_to_hour": 9, "quiet_days": [5, 6], "ai_talk": {}})
    saturday = dt.datetime(2026, 12, 5, 12, 0, tzinfo=dt.timezone.utc)
    assert ai_talk.current()["others"] == "night"
    assert ai_talk.wait_until({"employee_id": 3}, saturday) is None
    assert ai_talk.wait_until({"employee_id": 3}, NIGHT) is not None
