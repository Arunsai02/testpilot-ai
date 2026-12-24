# TestPilot AI — Copilot instructions

Autonomous QA + API testing agent. Next.js/TypeScript/Tailwind frontend,
FastAPI backend, Playwright (Python) UI exploration/execution with an
HTTP/DOM fallback, httpx API tests, SQLAlchemy (SQLite default,
PostgreSQL via `DATABASE_URL`), JWT auth.

## Architecture
- `backend/app/main.py` — API routes + role enforcement, seed demo user.
- `backend/app/services.py` — shared explore/generate/run jobs, alert comparison,
  permission helpers (used by API, scheduler, and MCP — keep behaviour in one place).
- `backend/app/scheduler.py` — scheduled regression monitoring thread.
- `backend/app/visual.py` — Pillow visual-regression baselines/diffs.
- `backend/app/integrations.py` — GitHub/Jira/Slack (env-configured, approval-gated).
- `backend/app/step_schema.py` — executable step-spec validation (LLM proposals).
- `backend/mcp_server.py` — MCP server (official SDK) exposing agent tools.
- `backend/app/explorer.py` — Observe: Playwright crawler + HTTP/DOM fallback.
- `backend/app/generator.py` — Plan: rule-based UI/API test generation (+ optional LLM).
- `backend/app/runner.py` — Act/Verify: UI + API executors, one retry, flaky flag.
- `backend/app/reports.py` — Report: HTML report, GitHub issues, Playwright export, evals.
- `backend/app/sample.py` — bundled buggy sample shop + API (7 seeded bugs, eval ground truth).
- `backend/app/ssrf.py` — SSRF guard. NEVER weaken it. Only exception: bundled
  sample app paths on localhost.
- `frontend/app/page.tsx` — single-page UI (login, projects, approval, results, bugs, evals).

## Rules
- Nothing runs without human approval: generated cases are editable/enable-disable first.
- Destructive actions (delete/pay/checkout) stay blocked by default.
- Secrets (auth headers, API keys) are masked in API responses, logs, and reports. Never commit `.env`.
- Mock AI mode must always work with no API key; LLM failures fall back to rules.
- Every agent tool call goes through the audit log.
- Keep caps: max pages, max tests, same-domain crawl, request timeouts.
- No invented metrics — eval numbers come from real runs against the seeded bugs.
- Roles: viewer < editor < owner, enforced on every project endpoint via
  `project_or_404(db, id, user, min_role)`. Non-members get 404.
- External posting (GitHub/Jira/Slack) always needs explicit human approval;
  integration tokens come from env only and stay masked.
- LLM proposals must pass `step_schema.validate_step_spec` and start disabled.

## Run / test
- Backend: `cd backend && pip install -r requirements.txt && uvicorn app.main:app --reload`
- Playwright browser: `playwright install chromium` (optional; fallback works without it)
- Frontend: `cd frontend && npm install && npm run dev`
- Tests: `cd backend && pip install -r requirements-dev.txt && python -m pytest tests -q`
- Demo login: `demo@testpilot.test` / `Password123`
