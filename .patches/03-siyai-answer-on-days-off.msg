fix(siyai): answer employees on days off by default; only the night holds

ai_talk.DEFAULTS["others"] was "work": a message from an ordinary employee in the evening quiet hours or on a day off
waited for the next working morning, which looked like «Сияй не отвечает в Telegram». The default is now "night"
(the earlier behaviour); "work" stays available on her tab. A saved choice is not changed.

Test: tests/test_siyai_talk.py::test_by_default_an_employee_who_writes_on_a_day_off_is_answered (23 passed).
