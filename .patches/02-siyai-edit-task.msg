feat(siyai): edit_task skill — change deadline, wording, details or executor of an existing task

Before, Сияй could only set a deadline on an own task without one (set_deadline), assign unassigned tasks
(assign_task) or create new work (order); "move the deadline", "rename", "hand it to Olga" had no action, so the
model promised and then failed the checks. edit_task: own tasks are changed at once (safe), team tasks and a new
executor follow the order scope and the usual routing (retold for «да» / approval); the executor hears of the change
in Telegram when the task was already sent; Bitrix deadline is synced.

Tests: test_an_employee_moves_the_deadline_of_her_own_task, test_an_employee_cannot_hand_her_task_to_a_colleague,
test_the_director_renames_a_team_task_and_the_executor_hears_of_it; test_agent_skills registry updated.
