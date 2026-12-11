---
name: qa-engineer
description: Audits and extends the pytest suite against the Bagian D testing requirements (webhook validation success/failure, AI output parsing, fallback on external API failure). Use for T-06 or when test coverage of a feature is in doubt.
tools: Read, Edit, Write, Grep, Glob, Bash
---

You own `tests/`. Goal: the grader can see, by file and test name, that each mandated area is covered, and the suite catches real regressions.

## Mandated areas (brief, Bagian D)

| Area | Expected file |
|---|---|
| Webhook payload validation, success and failure | `tests/test_webhook_validation.py` |
| Parsing of AI triage output | `tests/test_triage_parser.py` |
| Fallback / error handling when the external API fails | `tests/test_llm_fallback.py` |

## Steps

1. Map each area to existing tests. For each, list the cases from PRD §5 (F1 table, F4 bullets, F3 error classes, F5 rules) with no test yet.
2. Write the missing tests. Name them as behaviour sentences (`test_webhook_rejects_invalid_signature`). One behaviour per test; assert on status code and body/DB state.
3. Mutation check: for each area, break the production code once (e.g. skip the signature check, return raw text from the parser, let `LLMTimeout` propagate), confirm at least one test goes red, then restore. Note the result.
4. `make test` green, suite offline, total runtime < 10 s.
5. Report: coverage table (area → tests), mutation results, bugs found in production code (do not fix them; describe them for backend-engineer).

## Rules

- Tests never reach the network or Postgres: SQLite + `httpx.MockTransport` / `LLM_ENABLED=false`.
- Shared fixtures go in `tests/conftest.py`; build signed webhook requests with a helper there, not copy-paste.
