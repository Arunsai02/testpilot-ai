# TestPilot AI — status + next steps

## Phase 6 — done ✅
1. ✅ Scheduled regression monitoring + alerts (per-project interval,
   background scheduler, new-failure/recovered alerts, alerts UI + ack)
2. ✅ MCP server (`backend/mcp_server.py`, official MCP Python SDK) —
   explore_site / generate_tests / run_tests / get_bugs / get_eval
3. ✅ GitHub / Jira / Slack integrations (env-configured, approval-gated,
   tokens masked, mocked-HTTP tests)
4. ✅ Visual regression diffing (Pillow baselines + pixel diff + before/after UI)
5. ✅ Richer LLM generation (executable step specs, schema-validated,
   disabled until approval, validity-rate eval)
6. ✅ Deployment prep (`render.yaml`, `DEPLOYMENT.md` — not deployed)
7. ✅ Multi-user teams (email invites, viewer/editor roles enforced everywhere)

## Phase 7 ideas (copy a prompt into Copilot Chat in VS Code)

### 1. Deploy it
> Follow DEPLOYMENT.md: Neon database, Render backend from render.yaml,
> Vercel frontend with NEXT_PUBLIC_API_URL. Smoke-test the sample flow on
> the deployed URLs and update the README with the live links.

### 2. Authenticated exploration
> Let a project store login steps (URL + field selectors + env-var
> credentials) so the explorer can sign in before crawling pages behind
> auth. Mask credentials everywhere; add tests with a sample login page.

### 3. Self-healing selectors
> When a UI test fails because an element moved, have the agent propose a
> repaired selector from the current DOM, show the diff for human approval,
> and record heal rate as an eval metric.

### 4. Accessibility + performance audits
> Add axe-core accessibility checks and basic performance budgets (load
> time, largest contentful paint) as generated test cases with bug reports.

### 5. Test data management
> Add per-project test-data sets (JSON) that form/API cases can reference
> with {{placeholders}}, plus setup/teardown API calls around a run.

### 6. Flaky-test quarantine
> Track per-case flakiness across runs; auto-quarantine cases that flake
> above a threshold, surface them in the UI, and exclude them from
> monitoring alerts until a human re-enables them.

### 7. Multi-browser + mobile viewports
> Run UI cases in Chromium/Firefox/WebKit and mobile viewports; visual
> baselines keyed by browser + viewport.
