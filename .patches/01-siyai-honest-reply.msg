fix(siyai): answer honestly instead of going silent when actions fail checks twice

agent.decide raised AgentError after the second invalid answer, so the person got nothing and after three attempts
only a generic failure notice. Now invalid actions are dropped and honest_reply explains why; agent_checks still
marks such decisions as failed via decision.dropped.

Checked: pytest tests/test_ai_mode.py tests/test_chat_orders.py tests/test_agent_checks.py tests/test_siyai_confirm.py
tests/test_ai_employee_v2.py — 190 passed; the 9 failures and 39 errors are the same on main in a sandbox without
weasyprint/app/static. Regression: test_an_employee_cannot_approve_even_if_the_model_is_talked_into_it.
