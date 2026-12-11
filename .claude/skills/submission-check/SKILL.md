---
name: submission-check
description: Audit the repo against the study-case submission checklist and Bagian C/D requirements before sending
disable-model-invocation: true
---

Audit the repo against `docs/brief.md`. Check every item; report a table `item | pass/fail | evidence (path, command output)`. Fix nothing until the table is done, then propose fixes for each fail.

1. Structure: `/backend`, `/frontend`, `/tests`, `docker-compose.yml`, `.env.example`, `README.md`, `REVIEW_NOTES.md`, `AI_USAGE.md` exist and none is a stub (search for `TODO`, `TBD`, `(isi`).
2. `make verify` prints `verify: OK`.
3. Tests: at least one passing test for each of webhook validation success, webhook validation failure, AI output parsing, fallback on external API failure. Cite test names from `.venv/bin/pytest -v` output.
4. Docker: `docker compose up --build -d`, all services healthy/running, `curl -s localhost:8080/api/incidents` returns JSON, then `docker compose down`.
5. REVIEW_NOTES.md is written by the candidate: only check that the file exists and no `[nama kandidat]` / `[jawaban kandidat]` placeholder remains. Do not rewrite its content.
6. AI_USAGE.md covers assistant used, at least 3 real prompts, AI-generated areas, at least 2 bugs fixed by hand, each traceable to `docs/TASK_TRACKER.md` or the code.
7. README: every command in it runs as written; env var table matches `.env.example`.
8. Secrets: `git ls-files` contains no `.env`; `git grep -nI -e "LLM_API_KEY=." -e "sk-"` finds only placeholders.
9. `docs/TASKS.md`: every task `[x]`, or the remaining ones listed in the report.
