"""Phase 6 tests: monitoring/alerts, MCP, integrations (mocked), visual diff,
LLM step validation, team permissions. No real external service is called."""
import asyncio
import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from PIL import Image

from app import generator, integrations, scheduler, services, visual
from app.models import Alert, Bug, Project, Run, SessionLocal, TestCase, TestResult, User
from app.step_schema import validate_step_spec
from tests.conftest import wait_for_run


def register(client, label):
    email = f"{label}-{uuid.uuid4().hex[:8]}@example.test"
    resp = client.post("/api/auth/register", json={"email": email, "password": "Password123"})
    assert resp.status_code == 200, resp.text
    return email, {"Authorization": f"Bearer {resp.json()['token']}"}


# ---------- LLM step-schema validation ----------
def test_step_schema_accepts_executable_specs():
    ok, errors = validate_step_spec(
        "ui", {"type": "page_load", "url": "http://127.0.0.1:8765/sample-app/",
               "check_console": True}, {"127.0.0.1:8765"})
    assert ok, errors
    ok, errors = validate_step_spec(
        "api", {"type": "api", "method": "get",
                "url": "http://127.0.0.1:8765/sample-api/products",
                "expect_status": [200], "use_auth": False}, {"127.0.0.1:8765"})
    assert ok, errors


@pytest.mark.parametrize("kind,steps", [
    ("ui", {"type": "page_load", "url": "http://169.254.169.254/latest/meta-data/"}),
    ("ui", {"type": "page_load", "url": "https://evil.example/phish"}),  # wrong host
    ("ui", {"type": "form_validation", "page_url": "http://127.0.0.1:8765/sample-app/",
            "action": "http://127.0.0.1:8765/sample-app/delete-account",
            "method": "post", "submit": {"email": "x@y.z"}}),  # destructive
    ("api", {"type": "api", "method": "delete",
             "url": "http://127.0.0.1:8765/sample-api/products",
             "expect_status": [200]}),  # delete blocked
    ("api", {"type": "api", "method": "get",
             "url": "http://127.0.0.1:8765/sample-api/products",
             "expect_status": "200"}),  # wrong shape
    ("ui", {"type": "manual", "note": "look around"}),  # not executable
])
def test_step_schema_rejects_unsafe_or_invalid(kind, steps):
    ok, errors = validate_step_spec(kind, steps, {"127.0.0.1:8765"})
    assert not ok and errors


def test_llm_generation_validity_rate(monkeypatch):
    proposals = [
        {"name": "Products API returns 200", "rationale": "core endpoint", "kind": "api",
         "steps": {"type": "api", "method": "get",
                   "url": "http://127.0.0.1:8765/sample-api/products",
                   "expect_status": [200], "use_auth": False}},
        {"name": "SSRF attempt", "rationale": "bad", "kind": "ui",
         "steps": {"type": "page_load", "url": "http://169.254.169.254/"}},
        {"name": "Delete everything", "rationale": "bad", "kind": "api",
         "steps": {"type": "api", "method": "delete",
                   "url": "http://127.0.0.1:8765/sample-api/products",
                   "expect_status": [200]}},
    ]
    monkeypatch.setattr(generator.llm, "suggest_cases", lambda app_map: proposals)
    pages = [{"url": "http://127.0.0.1:8765/sample-app/", "title": "Shop",
              "links": [], "forms": [], "buttons": [], "images": []}]
    cases, stats = generator.generate_all(pages, None, pages[0]["url"], 50)
    assert stats == {"proposed": 3, "valid": 1, "validity_rate": 0.333}
    llm_cases = [c for c in cases if c["source"] == "llm"]
    assert len(llm_cases) == 1
    assert llm_cases[0]["enabled"] is False  # human approval still required
    assert llm_cases[0]["steps"]["type"] == "api"  # executable, not a stub


# ---------- visual diff ----------
def _png(path, color, size=(100, 100)):
    Image.new("RGB", size, color).save(path)
    return str(path)


def test_visual_diff_ratio_and_threshold(tmp_path):
    base = _png(tmp_path / "base.png", (255, 255, 255))
    same = _png(tmp_path / "same.png", (255, 255, 255))
    half = Image.new("RGB", (100, 100), (255, 255, 255))
    for x in range(50):
        for y in range(100):
            half.putpixel((x, y), (0, 0, 0))
    half.save(tmp_path / "half.png")
    assert visual.diff_images(base, same)["diff_ratio"] == 0
    result = visual.diff_images(base, str(tmp_path / "half.png"))
    assert result["diff_ratio"] == pytest.approx(0.5, abs=0.01)
    assert result["changed"] is True


def test_visual_baseline_then_change_creates_alert(client, auth_headers, tmp_path, monkeypatch):
    monkeypatch.setattr(visual, "SCREENSHOT_DIR", str(tmp_path))
    project = client.post("/api/projects/sample", headers=auth_headers).json()
    db = SessionLocal()
    try:
        proj = db.get(Project, project["id"])
        shot1 = _png(tmp_path / "shot1.png", (255, 255, 255))
        out = visual.process_page_screenshot(db, proj, None, "http://x.test/", shot1)
        assert out["status"] == "baseline_created"
        shot2 = _png(tmp_path / "shot2.png", (0, 0, 0))
        out = visual.process_page_screenshot(db, proj, None, "http://x.test/", shot2)
        assert out["changed"] is True and out["diff_ratio"] == pytest.approx(1.0)
        alerts = db.query(Alert).filter(Alert.project_id == proj.id,
                                        Alert.kind == "visual_change").all()
        assert len(alerts) == 1
        # Graceful degradation: no screenshot (HTTP fallback) is a no-op.
        assert visual.process_page_screenshot(db, proj, None, "http://x.test/", "") is None
    finally:
        db.close()
        client.delete(f"/api/projects/{project['id']}", headers=auth_headers)


# ---------- integrations (mocked HTTP, never real) ----------
class _FakeBug:
    title = "Broken thing"
    severity = "high"
    repro_steps = "1. Open page"
    expected = "Works"
    actual = "500"


def test_integrations_disabled_without_env(monkeypatch):
    for var in ("GITHUB_TOKEN", "GITHUB_REPO", "JIRA_BASE_URL", "JIRA_EMAIL",
                "JIRA_API_TOKEN", "JIRA_PROJECT_KEY", "SLACK_WEBHOOK_URL"):
        monkeypatch.delenv(var, raising=False)
    status = integrations.integration_status()
    assert not any(v["configured"] for v in status.values())
    with pytest.raises(integrations.IntegrationError):
        integrations.create_github_issue("P", _FakeBug())
    with pytest.raises(integrations.IntegrationError):
        integrations.create_jira_issue("P", _FakeBug())
    with pytest.raises(integrations.IntegrationError):
        integrations.post_slack_summary("P", None, {})


def test_integrations_mocked_http_and_masking(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "fake-github-token-for-tests")
    monkeypatch.setenv("GITHUB_REPO", "acme/widgets")
    monkeypatch.setenv("JIRA_BASE_URL", "https://acme.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "qa@acme.test")
    monkeypatch.setenv("JIRA_API_TOKEN", "jira-secret-9876")
    monkeypatch.setenv("JIRA_PROJECT_KEY", "TP")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T/B/secret")
    status = integrations.integration_status()
    assert all(v["configured"] for v in status.values())
    assert "fake-github-token" not in json.dumps(status)
    assert "jira-secret" not in json.dumps(status)
    assert "hooks.slack.com/services/T/B/secret" not in json.dumps(status)

    seen = {}

    def handler(request):
        seen[request.url.host] = request
        if "api.github.com" in str(request.url):
            assert request.headers["Authorization"] == "Bearer fake-github-token-for-tests"
            return httpx.Response(201, json={"number": 42,
                                             "html_url": "https://github.com/acme/widgets/issues/42"})
        if "atlassian.net" in str(request.url):
            assert request.headers["Authorization"].startswith("Basic ")
            return httpx.Response(201, json={"key": "TP-7"})
        return httpx.Response(200, text="ok")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gh = integrations.create_github_issue("Proj", _FakeBug(), client=client)
    assert gh == {"id": "42", "url": "https://github.com/acme/widgets/issues/42"}
    jira = integrations.create_jira_issue("Proj", _FakeBug(), client=client)
    assert jira == {"id": "TP-7", "url": "https://acme.atlassian.net/browse/TP-7"}

    class _Run:
        id = 5
        trigger = "scheduled"

    assert integrations.post_slack_summary(
        "Proj", _Run(), {"passed": 3, "failed": 1, "total": 4}, client=client
    ) == {"posted": True}
    slack_body = json.loads(seen["hooks.slack.com"].content)
    assert "3 passed" in slack_body["text"] and "1 failed" in slack_body["text"]


# ---------- alert comparison + scheduler ----------
def _make_project_with_run(db, owner, failures, trigger="manual"):
    project = Project(owner_id=owner.id, name="alert-test", target_url="http://x.test/",
                      permission_confirmed=True)
    db.add(project)
    db.commit()
    db.refresh(project)
    run = Run(project_id=project.id, kind="test", status="done", trigger=trigger,
              summary="{}", step_log="[]")
    db.add(run)
    db.commit()
    db.refresh(run)
    for name in failures:
        db.add(TestResult(run_id=run.id, name=name, kind="ui", status="failed"))
    db.commit()
    return project, run


def test_alert_comparison_new_and_recovered(client, auth_headers):
    db = SessionLocal()
    try:
        owner = db.query(User).filter(User.email == "demo@testpilot.test").first()
        project, run1 = _make_project_with_run(db, owner, ["A fails"])
        alert = services.compare_and_alert(db, project, run1)
        assert alert is None  # manual first run: no alert spam
        run2 = Run(project_id=project.id, kind="test", status="done",
                   trigger="scheduled", summary="{}", step_log="[]")
        db.add(run2)
        db.commit()
        db.refresh(run2)
        db.add(TestResult(run_id=run2.id, name="A fails", kind="ui", status="failed"))
        db.add(TestResult(run_id=run2.id, name="B fails", kind="ui", status="failed"))
        db.commit()
        alert = services.compare_and_alert(db, project, run2)
        assert alert.kind == "new_failures"
        assert json.loads(alert.detail)["new_failures"] == ["B fails"]
        run3 = Run(project_id=project.id, kind="test", status="done",
                   trigger="scheduled", summary="{}", step_log="[]")
        db.add(run3)
        db.commit()
        db.refresh(run3)
        db.add(TestResult(run_id=run3.id, name="A fails", kind="ui", status="failed"))
        db.commit()
        alert = services.compare_and_alert(db, project, run3)
        assert alert.kind == "recovered"
        assert json.loads(alert.detail)["recovered"] == ["B fails"]
        db.delete(project)
        db.commit()
    finally:
        db.close()


def test_scheduler_runs_due_projects_and_advances(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler.services, "run_job",
                        lambda pid, rid: calls.append((pid, rid)))
    db = SessionLocal()
    try:
        owner = db.query(User).filter(User.email == "demo@testpilot.test").first()
        project = Project(
            owner_id=owner.id, name="sched-test", target_url="http://x.test/",
            permission_confirmed=True, monitor_enabled=True, monitor_interval_hours=6,
            monitor_next_run_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        db.add(TestCase(project_id=project.id, kind="ui", name="case",
                        steps='{"type":"page_load","url":"http://x.test/"}', enabled=True))
        db.commit()
        pid = project.id
    finally:
        db.close()
    run_ids = scheduler.run_due_once()
    assert len(run_ids) == 1 and calls and calls[0][0] == pid
    db = SessionLocal()
    try:
        project = db.get(Project, pid)
        next_run = project.monitor_next_run_at
        if next_run.tzinfo is None:
            next_run = next_run.replace(tzinfo=timezone.utc)
        assert next_run > datetime.now(timezone.utc)
        run = db.get(Run, run_ids[0])
        assert run.trigger == "scheduled"
        db.delete(project)
        db.commit()
    finally:
        db.close()


# ---------- teams + monitoring + approval gates (API end-to-end) ----------
def test_teams_monitoring_and_integration_gates(client, auth_headers, monkeypatch):
    for var in ("GITHUB_TOKEN", "GITHUB_REPO", "SLACK_WEBHOOK_URL"):
        monkeypatch.delenv(var, raising=False)
    viewer_email, viewer = register(client, "viewer")
    editor_email, editor = register(client, "editor")
    _, stranger = register(client, "stranger")

    project = client.post("/api/projects/sample", headers=auth_headers).json()
    pid = project["id"]
    assert project["role"] == "owner"

    # Stranger cannot even see it; invites are owner-only.
    assert client.get(f"/api/projects/{pid}", headers=stranger).status_code == 404
    assert client.post(f"/api/projects/{pid}/members", headers=viewer,
                       json={"email": editor_email, "role": "editor"}).status_code == 404

    m1 = client.post(f"/api/projects/{pid}/members", headers=auth_headers,
                     json={"email": viewer_email, "role": "viewer"})
    assert m1.status_code == 200 and m1.json()["status"] == "active"
    m2 = client.post(f"/api/projects/{pid}/members", headers=auth_headers,
                     json={"email": editor_email, "role": "editor"})
    assert m2.status_code == 200

    # Pending invite is claimed on registration.
    pending_email = f"pending-{uuid.uuid4().hex[:8]}@example.test"
    inv = client.post(f"/api/projects/{pid}/members", headers=auth_headers,
                      json={"email": pending_email, "role": "viewer"}).json()
    assert inv["status"] == "invited"
    resp = client.post("/api/auth/register",
                       json={"email": pending_email, "password": "Password123"})
    pending_headers = {"Authorization": f"Bearer {resp.json()['token']}"}
    shared = client.get("/api/projects", headers=pending_headers).json()
    assert any(p["id"] == pid and p["role"] == "viewer" for p in shared)

    # Viewer reads but cannot act; editor can.
    detail = client.get(f"/api/projects/{pid}", headers=viewer)
    assert detail.status_code == 200 and detail.json()["project"]["role"] == "viewer"
    assert client.post(f"/api/projects/{pid}/explore", headers=viewer).status_code == 403
    assert client.put(f"/api/projects/{pid}/monitor", headers=viewer,
                      json={"enabled": True, "interval_hours": 24}).status_code == 403
    assert client.delete(f"/api/projects/{pid}", headers=editor).status_code == 403

    assert client.post(f"/api/projects/{pid}/explore", headers=editor).status_code == 200
    detail, run = wait_for_run(client, editor, pid, "explore")
    assert run["status"] == "done"
    assert client.post(f"/api/projects/{pid}/generate", headers=editor).status_code == 200
    detail = client.get(f"/api/projects/{pid}", headers=viewer).json()
    case_id = detail["test_cases"][0]["id"]
    assert client.patch(f"/api/projects/{pid}/cases/{case_id}", headers=viewer,
                        json={"enabled": False}).status_code == 403

    assert client.post(f"/api/projects/{pid}/run", headers=editor).status_code == 200
    detail, run = wait_for_run(client, editor, pid, "test")
    assert run["status"] == "done"
    assert detail["evals"]["detected"] == 7, detail["evals"]
    assert detail["evals"]["false_positives"] == 0

    # Monitoring: enable + regression run-now produces an alert comparison.
    mon = client.put(f"/api/projects/{pid}/monitor", headers=editor,
                     json={"enabled": True, "interval_hours": 24})
    assert mon.status_code == 200 and mon.json()["enabled"] is True
    assert mon.json()["next_run_at"]
    before = len(client.get(f"/api/projects/{pid}/alerts", headers=viewer).json())
    assert client.post(f"/api/projects/{pid}/monitor/run-now", headers=editor).status_code == 200
    detail, run = wait_for_run(client, editor, pid, "test")
    assert run["status"] == "done" and run["trigger"] == "monitor"
    alerts = client.get(f"/api/projects/{pid}/alerts", headers=viewer).json()
    assert len(alerts) > before
    assert alerts[0]["kind"] in ("new_failures", "recovered", "regression_ok")
    ack = client.post(f"/api/projects/{pid}/alerts/{alerts[0]['id']}/ack", headers=editor)
    assert ack.status_code == 200 and ack.json()["acknowledged"] is True
    assert client.post(f"/api/projects/{pid}/alerts/{alerts[0]['id']}/ack",
                       headers=viewer).status_code == 403

    # Integration posting gates: approval required, then disabled-without-env.
    bug_id = detail["bugs"][0]["id"]
    assert client.post(f"/api/projects/{pid}/bugs/{bug_id}/github", headers=editor,
                       json={"approved": False}).status_code == 422
    assert client.post(f"/api/projects/{pid}/bugs/{bug_id}/github", headers=editor,
                       json={"approved": True}).status_code == 409
    assert client.post(f"/api/projects/{pid}/bugs/{bug_id}/github", headers=viewer,
                       json={"approved": True}).status_code == 403
    assert client.post(f"/api/projects/{pid}/integrations/slack/summary", headers=editor,
                       json={"approved": True}).status_code == 409
    status = client.get("/api/integrations/status", headers=viewer).json()
    assert status["github"]["configured"] is False

    # Visual: baselines exist in Playwright mode; graceful empty in fallback.
    visual_info = detail["visual"]
    assert "baselines" in visual_info and "diffs" in visual_info

    # Owner removes a member; access disappears.
    members = client.get(f"/api/projects/{pid}/members", headers=auth_headers).json()
    viewer_member = next(m for m in members if m["email"] == viewer_email)
    assert client.delete(f"/api/projects/{pid}/members/{viewer_member['id']}",
                         headers=auth_headers).status_code == 200
    assert client.get(f"/api/projects/{pid}", headers=viewer).status_code == 404

    client.delete(f"/api/projects/{pid}", headers=auth_headers)


# ---------- MCP server ----------
def test_mcp_tools_listed_and_permission_gate():
    import mcp_server

    tools = asyncio.run(mcp_server.mcp.list_tools())
    names = {t.name for t in tools}
    assert names == {"explore_site", "generate_tests", "run_tests", "get_bugs", "get_eval"}
    denied = mcp_server.explore_site("http://127.0.0.1:8765/sample-app/",
                                     permission_confirmed=False)
    assert "error" in denied and "permission" in denied["error"]
    ssrf = mcp_server.explore_site("http://169.254.169.254/", permission_confirmed=True)
    assert "error" in ssrf


def test_mcp_end_to_end_sample(client, auth_headers):
    import mcp_server

    explored = mcp_server.explore_site_impl(
        "http://127.0.0.1:8765/sample-app/", permission_confirmed=True,
        name="MCP sample", openapi_url="http://127.0.0.1:8765/sample-app/openapi.json",
    )
    pid = explored["project_id"]
    assert explored["status"] == "done" and explored["summary"]["pages"] >= 3
    generated = mcp_server.generate_tests_impl(pid)
    assert generated["generated"] >= 15
    ran = mcp_server.run_tests_impl(pid)
    assert ran["status"] == "done" and ran["summary"]["failed"] >= 5
    bugs = mcp_server.get_bugs_impl(pid)
    assert bugs["bugs"]
    evaluation = mcp_server.get_eval_impl(pid)
    assert evaluation["seeded_bug_eval"]["detected"] == 7
    assert evaluation["seeded_bug_eval"]["false_positives"] == 0
    assert "llm_generation_eval" in evaluation
    client.delete(f"/api/projects/{pid}", headers=auth_headers)
