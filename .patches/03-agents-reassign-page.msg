feat(agents): «Передать агента» on the agent page (admin only)

POST /agents/{id}/reassign → agents.reassign: the new owner (and optionally department) takes the same agent;
the old computer is cut off at once, the new one connects with a fresh code. The form is shown to superusers only;
a plain owner gets 404.

Tests: tests/test_agent_reassign_page.py (admin moves it from the page; the new owner cannot move it back).
