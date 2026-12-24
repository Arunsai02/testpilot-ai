# TestPilot AI — deployment checklist (prep only, not deployed)

Target shape: **Neon** (PostgreSQL) → **Render** (FastAPI backend, Docker) →
**Vercel** (Next.js frontend). Nothing here deploys automatically; work
through it when you're ready and have given the go-ahead.

## 1. Database — Neon
- [ ] Create a Neon project + database.
- [ ] Copy the pooled connection string; it looks like
      `postgresql://user:password@ep-....neon.tech/dbname?sslmode=require`.
- [ ] This becomes the backend `DATABASE_URL`. Tables (including Phase 6
      tables/columns) are created/added automatically on backend startup
      (`ensure_schema`), so no manual migration step is needed for v1.
- Note: SQLite is fine locally; use Neon in production so data survives
  Render restarts. Screenshots/baselines live on the backend filesystem —
  on Render's free tier that disk is ephemeral, so visual baselines may
  reset on redeploy (they re-create on the next exploration).

## 2. Backend — Render
- [ ] New → Blueprint → point at this repo (`render.yaml` at repo root), or
      New → Web Service → Docker, root directory `backend`.
- [ ] The Dockerfile installs Playwright + Chromium, so browser mode and
      screenshots work in production. Free-tier memory is tight: keep
      project caps modest (max pages/tests) or upgrade the plan.
- [ ] Set env vars (see table below). `JWT_SECRET` can be Render-generated.
- [ ] Health check path: `/health`. Note the service URL, e.g.
      `https://testpilot-ai-backend.onrender.com`.
- [ ] Scheduler: the monitoring thread runs inside the backend process.
      Keep **one instance** so scheduled runs don't double-fire.

## 3. Frontend — Vercel
- [ ] Import the repo, set **Root Directory** to `frontend`.
- [ ] Env var: `NEXT_PUBLIC_API_URL=https://<your-render-service>.onrender.com`
      (no trailing slash). Redeploy after changing it — it's baked in at
      build time.
- [ ] Back on Render, set `FRONTEND_ORIGINS=https://<your-vercel-app>.vercel.app`
      so CORS allows the deployed frontend, then restart the backend.

## Environment variables
| Variable | Where | Required | Notes |
|---|---|---|---|
| `DATABASE_URL` | Render | Yes (prod) | Neon PostgreSQL string; SQLite default locally |
| `JWT_SECRET` | Render | Yes | Long random string; never the dev default |
| `FRONTEND_ORIGINS` | Render | Yes (prod) | Comma-separated allowed CORS origins |
| `NEXT_PUBLIC_API_URL` | Vercel | Yes | Backend URL, no trailing slash |
| `TESTPILOT_USE_PLAYWRIGHT` | Render | No | `auto` (default) or `off` for HTTP fallback |
| `TESTPILOT_SCHEDULER` | Render | No | `on` (default) / `off` |
| `VISUAL_DIFF_THRESHOLD` | Render | No | Changed-pixel fraction, default `0.01` |
| `OPENAI_API_KEY` / `GEMINI_API_KEY` | Render | No | Enables LLM test generation; mock mode otherwise |
| `GITHUB_TOKEN` + `GITHUB_REPO` | Render | No | Enables approval-gated GitHub issue creation |
| `JIRA_BASE_URL` + `JIRA_EMAIL` + `JIRA_API_TOKEN` + `JIRA_PROJECT_KEY` | Render | No | Enables approval-gated Jira issue creation |
| `SLACK_WEBHOOK_URL` | Render | No | Enables run-summary posting |
| `TESTPILOT_MCP_USER_EMAIL` | Local/MCP host | No | User the MCP server acts as (default demo) |

## 4. Smoke test after deploying
- [ ] `GET https://<backend>/health` → `{"status":"ok"}`
- [ ] Open the Vercel URL, sign in with the demo login, create the sample
      project, Explore → Generate → Run; expect 7/7 seeded bugs.
- [ ] Enable monitoring on the sample project, run regression now, confirm
      an alert appears.
- [ ] Change the demo password story before sharing publicly: the seeded
      demo account is for demos only — register your own account and treat
      the demo login as public.

## Safety reminders
- Only point TestPilot at sites you own or have permission to test; the
  SSRF guard blocks private/metadata addresses but is not a licence.
- Integration tokens live only in env vars; posting bugs always needs a
  human click (approval) in the UI.
- Do not commit `.env` files or real tokens (`.gitignore` already covers them).
