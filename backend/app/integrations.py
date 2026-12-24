"""Optional GitHub / Jira / Slack integrations.

All disabled unless configured via env vars. Tokens are read from the
environment at call time, sent only to the configured service, and never
returned by the API, logged, or stored. Posting a bug always requires
explicit human approval at the endpoint layer before these are called.

Env:
  GITHUB_TOKEN, GITHUB_REPO (owner/repo)
  JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT_KEY
  SLACK_WEBHOOK_URL
"""
import base64
import os

import httpx

from .security import mask_secret


class IntegrationError(RuntimeError):
    pass


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def integration_status() -> dict:
    """Configured-or-not per integration, with masked hints only."""
    return {
        "github": {
            "configured": bool(_env("GITHUB_TOKEN") and _env("GITHUB_REPO")),
            "repo": _env("GITHUB_REPO"),
            "token_masked": mask_secret(_env("GITHUB_TOKEN")),
        },
        "jira": {
            "configured": bool(
                _env("JIRA_BASE_URL")
                and _env("JIRA_EMAIL")
                and _env("JIRA_API_TOKEN")
                and _env("JIRA_PROJECT_KEY")
            ),
            "base_url": _env("JIRA_BASE_URL"),
            "project_key": _env("JIRA_PROJECT_KEY"),
            "token_masked": mask_secret(_env("JIRA_API_TOKEN")),
        },
        "slack": {
            "configured": bool(_env("SLACK_WEBHOOK_URL")),
            "webhook_masked": mask_secret(_env("SLACK_WEBHOOK_URL")),
        },
    }


def _bug_body(project_name: str, bug) -> str:
    return (
        f"**Severity:** {bug.severity}\n"
        f"**Project:** {project_name}\n\n"
        f"**Steps to reproduce:**\n{bug.repro_steps or 'See test run.'}\n\n"
        f"**Expected:** {bug.expected}\n\n"
        f"**Actual:** {bug.actual}\n\n"
        "_Filed by TestPilot AI after human approval._"
    )


def create_github_issue(project_name: str, bug, client: httpx.Client | None = None) -> dict:
    token, repo = _env("GITHUB_TOKEN"), _env("GITHUB_REPO")
    if not token or not repo:
        raise IntegrationError("GitHub integration is not configured (GITHUB_TOKEN/GITHUB_REPO)")
    owns_client = client is None
    client = client or httpx.Client(timeout=20, trust_env=False)
    try:
        resp = client.post(
            f"https://api.github.com/repos/{repo}/issues",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={
                "title": f"[{bug.severity.upper()}] {bug.title}",
                "body": _bug_body(project_name, bug),
                "labels": ["bug", "testpilot"],
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return {"id": str(data.get("number", "")), "url": data.get("html_url", "")}
    except httpx.HTTPError as exc:
        raise IntegrationError(f"GitHub issue creation failed: {exc}") from exc
    finally:
        if owns_client:
            client.close()


def _adf(text: str) -> dict:
    """Minimal Atlassian Document Format wrapper (one paragraph per line)."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": line}] if line else [],
            }
            for line in text.splitlines()
        ],
    }


def create_jira_issue(project_name: str, bug, client: httpx.Client | None = None) -> dict:
    base = _env("JIRA_BASE_URL").rstrip("/")
    email, token, key = _env("JIRA_EMAIL"), _env("JIRA_API_TOKEN"), _env("JIRA_PROJECT_KEY")
    if not (base and email and token and key):
        raise IntegrationError(
            "Jira integration is not configured "
            "(JIRA_BASE_URL/JIRA_EMAIL/JIRA_API_TOKEN/JIRA_PROJECT_KEY)"
        )
    auth = base64.b64encode(f"{email}:{token}".encode()).decode()
    owns_client = client is None
    client = client or httpx.Client(timeout=20, trust_env=False)
    try:
        resp = client.post(
            f"{base}/rest/api/3/issue",
            headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
            json={
                "fields": {
                    "project": {"key": key},
                    "summary": f"[{bug.severity.upper()}] {bug.title}"[:250],
                    "description": _adf(_bug_body(project_name, bug)),
                    "issuetype": {"name": "Bug"},
                    "labels": ["testpilot"],
                }
            },
        )
        resp.raise_for_status()
        data = resp.json()
        issue_key = data.get("key", "")
        return {"id": issue_key, "url": f"{base}/browse/{issue_key}" if issue_key else ""}
    except httpx.HTTPError as exc:
        raise IntegrationError(f"Jira issue creation failed: {exc}") from exc
    finally:
        if owns_client:
            client.close()


def post_slack_summary(project_name: str, run, counts: dict,
                       client: httpx.Client | None = None) -> dict:
    webhook = _env("SLACK_WEBHOOK_URL")
    if not webhook:
        raise IntegrationError("Slack integration is not configured (SLACK_WEBHOOK_URL)")
    text = (
        f"🧪 *TestPilot AI* — {project_name} run #{run.id if run else '-'} "
        f"({getattr(run, 'trigger', 'manual')})\n"
        f"✅ {counts.get('passed', 0)} passed · ❌ {counts.get('failed', 0)} failed · "
        f"〰️ {counts.get('flaky', 0)} flaky · ⚠️ {counts.get('error', 0)} errors "
        f"of {counts.get('total', 0)} cases"
    )
    owns_client = client is None
    client = client or httpx.Client(timeout=20, trust_env=False)
    try:
        resp = client.post(webhook, json={"text": text})
        resp.raise_for_status()
        return {"posted": True}
    except httpx.HTTPError as exc:
        raise IntegrationError(f"Slack summary failed: {exc}") from exc
    finally:
        if owns_client:
            client.close()
