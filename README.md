# TestPilot AI — Autonomous QA + API Testing Agent
**Live Demo:** https://testpilot-ai-nine.vercel.app - demo login: demo@testpilot.test / Password123. Note: backend is on Render free tier, first request may take ~50s to wake.

Give TestPilot a website URL and/or an OpenAPI spec. The agent **explores**
the app, **generates** UI + API test cases, you **approve** them, it **runs**
them (Playwright for UI, HTTP for API), and produces **bug reports** with
severity, steps to reproduce, expected vs actual, and screenshots when a
browser is available.

Agent loop: **Observe → Plan → Approve → Act → Verify → Report**, with an
audit log of every tool call.

## Demo in 60 seconds

1. Start backend + frontend (below), open http://localhost:3000
2. Sign in with the pre-filled demo login: `demo@testpilot.test` / `Password123`
3. Click **“Try the bundled sample app”** — a buggy demo shop served by the
   backend itself, with 7 seeded bugs (broken link, console error, form
   validation bug, API 500, wrong schema, missing auth check, missing alt text)
4. **1. Explore** → watch the live step log crawl pages/forms/links
5. **2. Generate tests** → review the approval list, uncheck/edit anything
6. **3. Run approved** → results, bugs, seeded-bug eval score, exports

Measured on the bundled sample app during development (mock AI): 22 generated
cases (10 UI + 12 API), 14 passed / 8 failed, **7/7 seeded bugs detected,
0 false positives** — in both Playwright and HTTP-fallback modes.

## Run it (Windows PowerShell + VS Code)

Open the `testpilot-ai` folder in VS Code, then two terminals:

**Terminal 1 — backend**
```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
uvicorn app.main:app --reload --port 8000
```
`playwright install chromium` gives real-browser exploration, console-error
capture, and failure screenshots. Without it, TestPilot automatically uses
the built-in HTTP/DOM explorer/runner — the full demo still works, just
without screenshots and real JS execution.

**Terminal 2 — frontend**
```powershell
cd frontend
npm install
npm run dev
```
Open http://localhost:3000 and sign in with the demo login above.

macOS/Linux: same, with `source venv/bin/activate` instead of the
PowerShell activation line.

## Tests
```powershell
cd backend
pip install -r requirements-dev.txt
python -m pytest tests -q
```
Covers auth, the SSRF guard, OpenAPI parsing/generation, schema checks,
secret masking, a full end-to-end run against the bundled sample app
(explore → generate → approve → run → evals → exports), and Phase 6:
scheduler/alert comparison, MCP tools end-to-end, GitHub/Jira/Slack with
mocked HTTP, visual diffing, LLM step validation + validity rate, and team
permission boundaries. No test calls a real external service.
Frontend: `cd frontend && npm run build`.

## What it does

- **Projects** — target URL and/or OpenAPI URL/file upload, permission
  checkbox, page/test caps, optional auth header (stored, only ever shown masked).
- **Explorer** — same-domain crawl with caps; page/link/form/button/image
  inventory; console + network errors; broken-link detection; screenshots
  (Playwright mode); live step log; audit log of agent tool calls.
- **Test generation** — rule-based UI cases (page loads, broken links, form
  validation, image alt text) and API cases from OpenAPI (happy path,
  missing field, invalid type, no-auth, wrong method, unknown-id 404) with
  status/schema/latency assertions. Optional LLM suggestions when
  `OPENAI_API_KEY` or `GEMINI_API_KEY` is set; mock/rules mode otherwise.
- **Approval** — every case can be enabled/disabled/renamed before running.
  Nothing executes without approval. Export generated Playwright test code.
- **Runner** — Playwright UI execution (HTTP/DOM fallback), httpx API
  execution, per-step results, screenshot on failure (browser mode), one
  retry with flaky flagging, bug reports with severity + repro steps.
- **Reports** — run history + pass/fail trends, HTML report export
  (print → PDF), GitHub issue drafts (Markdown).
- **Evals** — seeded-bug benchmark: detection rate + false positives
  computed from real runs against the sample app, plus an LLM generation
  validity rate (proposals that passed step-schema validation).
- **Scheduled monitoring + alerts** — per-project interval (hours); a
  background scheduler re-runs approved tests and records alerts when new
  failures appear vs the previous run (or failures recover). Alerts show in
  the UI with acknowledge; "Regression run now" triggers the same path.
- **Visual regression** — first exploration stores baseline screenshots per
  page; later explorations pixel-diff (Pillow) against them and flag pages
  changed beyond `VISUAL_DIFF_THRESHOLD` (default 1%), with before/after
  images in the UI and a "set as new baseline" action. Playwright mode only;
  HTTP fallback degrades gracefully.
- **Team sharing** — owner invites teammates by email as viewer (read-only)
  or editor (explore/generate/run/monitor). Roles are enforced on every
  project endpoint; pending invites activate when that email registers.
- **Integrations (optional, env-configured)** — create GitHub or Jira issues
  from bugs and post Slack run summaries. All disabled without env config,
  every external post needs a human approval click, tokens are masked
  everywhere and never returned by the API.
- **Richer LLM generation** — with an LLM key set, proposals are executable
  step specs validated against the runner schema (SSRF guard, same-host,
  no destructive actions) and still start disabled until approved.

## MCP server

TestPilot is also an MCP server (official MCP Python SDK, stdio) exposing
`explore_site`, `generate_tests`, `run_tests`, `get_bugs`, and `get_eval` —
same SSRF guard, caps, audit log, and role checks as the web API.
`explore_site` requires `permission_confirmed: true`.

```powershell
cd backend
python mcp_server.py   # stdio; normally launched by your MCP client
```

Example client config (Claude Code / Cursor style) — adjust the paths:

```json
{
  "mcpServers": {
    "testpilot-ai": {
      "command": "python",
      "args": ["C:/path/to/testpilot-ai/backend/mcp_server.py"],
      "env": { "TESTPILOT_MCP_USER_EMAIL": "demo@testpilot.test" }
    }
  }
}
```

Then ask your client e.g. "explore http://localhost:8000/sample-app/ with
TestPilot (I have permission), generate tests, run them, and show the eval".
The backend API does not need to be running for MCP use, except that the
target site itself must be reachable (for the bundled sample app, start the
backend first so it can serve `/sample-app`).

## Stack

Next.js + TypeScript + Tailwind · FastAPI · Playwright (Python) · httpx ·
SQLAlchemy (SQLite default, PostgreSQL via `DATABASE_URL`) · JWT auth ·
Pillow visual diffing · official MCP Python SDK · optional Gemini/OpenAI ·
Docker (backend) · GitHub Actions CI. Deployment prep: `render.yaml` +
`DEPLOYMENT.md` (Neon → Render → Vercel checklist; not deployed).

## Safety rules

- Only test sites you own or have permission for — enforced by a required
  checkbox, same-domain crawling, page/test caps, and polite rate limiting.
- SSRF protection: private/loopback/link-local/reserved IPs and cloud
  metadata endpoints are blocked on every fetch and redirect hop. The only
  exception is the bundled sample app (`/sample-app`, `/sample-api`) on
  localhost, so the self-contained demo works.
- Destructive actions (delete/pay/checkout) are blocked by default; form
  tests use clearly fake data; wrong-method API tests avoid destructive paths.
- Auth headers/tokens are masked in the UI, logs, and reports, and never
  returned by the API. No real credentials anywhere; demo account only.

## Honest limits

- Without `playwright install chromium`, UI exploration/execution uses the
  HTTP/DOM fallback: no real JS execution (console errors are detected from
  throwing inline scripts), and no screenshots.
- LLM-proposed cases are validated executable specs but start disabled —
  a human approves before they can run. Invalid/unsafe proposals are
  dropped and counted in the validity-rate eval.
- The scheduler runs inside the backend process: keep one backend instance
  (or scheduled runs could double-fire; a queued/running guard limits this).
  Screenshots and visual baselines live on the backend filesystem, so they
  reset if the host disk is ephemeral.
- Integrations need your own tokens/webhook in env vars; nothing posts
  externally without an approval click. The MCP server acts as one
  configured user (`TESTPILOT_MCP_USER_EMAIL`, default demo).
- The sample app is intentionally buggy; its 7 seeded bugs are the eval
  ground truth, listed in `backend/app/sample.py`.

## Resume bullets (measured, sample app)

- Built TestPilot AI, an autonomous QA/API testing agent (Next.js, FastAPI,
  Playwright) that explores a web app, generates UI + API test cases from
  the DOM and OpenAPI spec, and runs them after human approval.
- Implemented an observe-plan-approve-act-verify-report agent loop with tool
  calling, audit logs, retry/flaky detection, SSRF protection, and
  screenshot-backed bug reports with severity and repro steps.
- Added a seeded-bug eval harness; on the bundled sample app it detected
  7/7 seeded bugs with 0 false positives across 22 generated cases.
