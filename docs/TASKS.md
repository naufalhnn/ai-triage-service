# Backlog

Source of truth for task status. Spec lives in `docs/PRD.md`; each task names the PRD section it implements.

Status: `[ ]` todo · `[~]` in progress · `[x]` done · `[!]` blocked (reason inline)

Run tasks with `/build-task T-xx`. Order follows dependencies.

---

## S-01 · Project setup & agent workflow · owner: main session · `[x]`

- Scaffold backend/frontend/tests, Docker, Makefile, PRD, TASKS, CLAUDE.md, subagents, skills, task tracker.

## T-00 · Verify WFLabs API contract · owner: user + backend-engineer · `[x]` OpenAI-compatible, Bearer auth, JSON mode works; facts in PRD §9

- Run `curl -s -H "Authorization: Bearer $LLM_API_KEY" https://api.wflabs.ai.id/v1/models` and one `chat/completions` call.
- Record the confirmed auth header, path, request/response shape, model names, and `response_format` support in PRD §9.
- Done when: PRD §9 rows 1–3 say "confirmed" with the observed facts, and `LLM_MODEL` is set in `.env.example` comment.

## T-01 · Database layer · owner: backend-engineer · `[x]` · PRD §6

- `app/db.py` (engine from `DATABASE_URL`, `SessionLocal`, `Base`, `get_db`), `app/models/incident.py`, `create_all` on startup.
- SQLite must work for tests (`check_same_thread=False`).
- Done when: test creates and reads an `Incident` on SQLite.

## T-02 · Webhook ingest · owner: backend-engineer · `[x]` · PRD §5 F1

- `services/signature.py` (HMAC verify with `hmac.compare_digest` over raw body), `schemas/webhook.py`, `api/webhooks.py`.
- Phone normalised to `+62…` then masked before storage; idempotent on `event_id`; triage scheduled as background task.
- Done when: tests cover 202 valid, 422 per invalid field class, 401 bad/missing signature, 200 duplicate.

## T-03 · LLM client · owner: backend-engineer · `[x]` · PRD §5 F3 · real-call check depends on T-00

- `services/llm_client.py` with injectable `httpx` transport, timeout, bounded retry, `LLMError` hierarchy.
- Done when: unit tests with `httpx.MockTransport` cover success, timeout, 5xx, 429, malformed body.

## T-04 · Parser, fallback, orchestrator · owner: backend-engineer · `[x]` · PRD §5 F2, F4, F5

- `services/triage_parser.py`, `services/fallback.py`, `services/triage.py` (prompt build without full phone, call, parse, fallback, persist).
- Done when: tests cover fenced JSON, bare JSON, invalid enum, non-JSON text, LLM timeout → fallback stored with `triage_source="fallback"` and `state="needs_review"`.

## T-05 · Dashboard API · owner: backend-engineer · `[x]` · PRD §5 F6

- `api/incidents.py`, `api/stats.py`, `schemas/incident.py`.
- Done when: tests cover list filters + pagination, detail 404, PATCH state transitions, retriage, stats counts.

## T-06 · Test suite audit · owner: qa-engineer · `[x]` · Brief Bagian D

- Confirm the three mandated areas each have named, passing tests; add missing edge cases; keep suite offline and < 10 s.
- Done when: `make test` green and README "Testing" table maps each Bagian D requirement to test files.

## T-07 · React dashboard · owner: frontend-engineer · `[x]` · PRD §5 F7

- `src/api.js` (fetch wrapper, relative `/api`), stats cards, incident table, filters, detail panel, polling.
- Done when: `npm run build` and `npm run lint` pass; manual check against running backend with sample webhooks shows all states (loading, empty, error, data).

## T-08 · Docker end-to-end · owner: devops-engineer · `[x]` · PRD §10

- `docker compose up --build` healthy; `scripts/send_sample_webhook.py` (signs payload, sends 3 sample incidents).
- Done when: sample incidents visible at `http://localhost:8080`; backend healthcheck passes; result noted here.

## T-09 · REVIEW_NOTES.md · owner: release-reviewer · `[x]` · Brief Bagian C

- The AI analysis serves as supporting material; the final REVIEW_NOTES.md text is written by the candidate in T-12.

- Answer the three review questions about `OrderStatusController::updateStatus`.
- Done when: every question answered with concrete failure scenarios, and the checklist is actionable (each item verifiable before merge).

## T-10 · README.md + AI_USAGE.md · owner: docs-writer · `[x]` · Brief §3, Bagian D

- README: install, architecture, run, test, env vars, API summary. AI_USAGE: built from `docs/TASK_TRACKER.md` and the code.
- Done when: every command in README was executed successfully in this repo; AI_USAGE lists at least 3 real prompts and at least 2 real AI bugs that were fixed.

## T-11 · Final submission check · owner: main session · `[x]`

- Run `/submission-check`; fix every failing item.

## T-12 · REVIEW_NOTES.md ditulis kandidat · owner: kandidat · `[x]` · Brief Bagian C

- The candidate writes the final answers to the three Bagian C questions in REVIEW_NOTES.md, using the T-09 AI analysis as supporting material. Agents do not edit the final text.
- Done when: no `[jawaban kandidat]` / `[nama kandidat]` placeholder remains (checked by the candidate).
