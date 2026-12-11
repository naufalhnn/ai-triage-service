---
name: build-task
description: Run one backlog task end to end (dispatch owner agent, verify, update TASKS and the tracker). Usage /build-task T-03
disable-model-invocation: true
---

Run task `$ARGUMENTS` from `docs/TASKS.md`.

1. Read the task block. If a task it depends on is not `[x]`, run `make task-block T=$ARGUMENTS R="<what blocks it>"`, then stop and tell the user.
2. Run `make task-start T=$ARGUMENTS`. This stamps the start time in `docs/TASK_TRACKER.md` and marks the task `[~]` in `docs/TASKS.md`.
3. Dispatch the owner agent named in the task (Agent tool, `subagent_type` = owner). Brief it with: the task ID, the full task block, the PRD section it names, and "finish with `make verify` printing `verify: OK`". For `owner: main session`, do the work yourself.
4. When it reports back, run `make verify` yourself. Red: send the failure output back to the same agent (SendMessage) and repeat until green.
5. Dispatch `release-reviewer` on the diff of this task (`git diff` plus untracked files). Send blocker/major findings back to the owner agent; repeat step 4.
6. Run `make task-done T=$ARGUMENTS R="<one-line result: what was built, test count>"`. Log notable moments during the task (verify went red, review findings sent back) with `make task-note T=$ARGUMENTS R="..."` as they happen. Record any bug the review or verify loop caught in agent output as a `task-note`.
7. Tell the user: what was built, test count, review findings fixed, and the next unblocked task.
