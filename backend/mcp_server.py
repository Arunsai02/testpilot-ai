"""TestPilot AI MCP server (official MCP Python SDK, stdio transport).

Exposes the agent as MCP tools for clients like Claude Code / Cursor:
  explore_site, generate_tests, run_tests, get_bugs, get_eval

Tools act as TESTPILOT_MCP_USER_EMAIL (default: the seeded demo user) and go
through the exact same services as the web API: SSRF guard, caps, audit log,
role checks (editor required to explore/generate/run, viewer to read), and
explicit permission confirmation before exploring a new site.

Run:  cd backend && python mcp_server.py
Client config example is in the README.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from app import reports, services  # noqa: E402
from app.config import DEMO_EMAIL, DEMO_PASSWORD, MCP_USER_EMAIL  # noqa: E402
from app.models import Bug, Page, Project, Run, SessionLocal, TestCase, TestResult, User, ensure_schema  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.ssrf import UnsafeURLError, validate_url  # noqa: E402

mcp = FastMCP("testpilot-ai")


def _mcp_user(db) -> User:
    ensure_schema()
    user = db.query(User).filter(User.email == MCP_USER_EMAIL.lower()).first()
    if user is None and MCP_USER_EMAIL.lower() == DEMO_EMAIL:
        user = User(email=DEMO_EMAIL, password_hash=hash_password(DEMO_PASSWORD),
                    name="Demo User")
        db.add(user)
        db.commit()
        db.refresh(user)
    if user is None:
        raise ValueError(
            f"MCP user {MCP_USER_EMAIL} does not exist — register it in the web app "
            "or set TESTPILOT_MCP_USER_EMAIL to an existing account"
        )
    return user


def _project_for(db, project_id: int, min_role: str) -> Project:
    user = _mcp_user(db)
    project = db.get(Project, project_id)
    if project is None:
        raise ValueError(f"Project {project_id} not found")
    role = services.project_role(db, project, user)
    if role is None:
        raise ValueError(f"Project {project_id} not found")
    if services.ROLE_RANK[role] < services.ROLE_RANK[min_role]:
        raise ValueError(f"This tool requires the {min_role} role (MCP user is {role})")
    return project


def explore_site_impl(url: str, permission_confirmed: bool = False,
                      name: str = "", openapi_url: str = "",
                      max_pages: int = 10, max_tests: int = 50) -> dict:
    if not permission_confirmed:
        raise ValueError(
            "permission_confirmed must be true: only explore sites you own or "
            "have permission to test"
        )
    validate_url(url)  # SSRF guard (sample-app localhost exception applies)
    if openapi_url:
        validate_url(openapi_url)
    db = SessionLocal()
    try:
        user = _mcp_user(db)
        project = Project(
            owner_id=user.id, name=name or f"MCP exploration of {url}",
            target_url=url, openapi_url=openapi_url, permission_confirmed=True,
            max_pages=max(1, min(max_pages, 50)), max_tests=max(1, min(max_tests, 200)),
            is_sample="/sample-app" in url,
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        run = Run(project_id=project.id, kind="explore", status="queued", trigger="manual")
        db.add(run)
        db.commit()
        db.refresh(run)
        services.audit(db, project.id, run.id, "mcp_explore_site", url)
        services.explore_job(project.id, run.id)
        db.refresh(run)
        pages = db.query(Page).filter(Page.project_id == project.id).all()
        return {
            "project_id": project.id, "run_id": run.id, "status": run.status,
            "summary": json.loads(run.summary or "{}"),
            "pages": [
                {"url": p.url, "status_code": p.status_code, "title": p.title,
                 "links": len(json.loads(p.links or "[]")),
                 "forms": len(json.loads(p.forms or "[]")),
                 "console_errors": json.loads(p.console_errors or "[]")}
                for p in pages
            ],
        }
    finally:
        db.close()


def generate_tests_impl(project_id: int) -> dict:
    db = SessionLocal()
    try:
        project = _project_for(db, project_id, "editor")
        result = services.generate_cases_for_project(db, project)
        cases = db.query(TestCase).filter(TestCase.project_id == project_id).all()
        return {
            **result,
            "cases": [
                {"id": c.id, "kind": c.kind, "name": c.name, "enabled": c.enabled,
                 "source": c.source}
                for c in cases
            ],
            "note": "LLM-proposed cases start disabled; approve them in the web UI "
                    "before they run.",
        }
    finally:
        db.close()


def run_tests_impl(project_id: int) -> dict:
    db = SessionLocal()
    try:
        project = _project_for(db, project_id, "editor")
        run = services.start_test_run(db, project, trigger="manual")
        services.audit(db, project_id, run.id, "mcp_run_tests", "Run started via MCP")
        services.run_job(project_id, run.id)
        db.refresh(run)
        results = db.query(TestResult).filter(TestResult.run_id == run.id).all()
        return {
            "run_id": run.id, "status": run.status,
            "summary": json.loads(run.summary or "{}"),
            "results": [
                {"name": r.name, "kind": r.kind, "status": r.status, "detail": r.detail}
                for r in results
            ],
        }
    finally:
        db.close()


def get_bugs_impl(project_id: int) -> dict:
    db = SessionLocal()
    try:
        _project_for(db, project_id, "viewer")
        bugs = (
            db.query(Bug).filter(Bug.project_id == project_id)
            .order_by(Bug.id.desc()).all()
        )
        return {
            "bugs": [
                {"id": b.id, "title": b.title, "severity": b.severity,
                 "repro_steps": b.repro_steps, "expected": b.expected,
                 "actual": b.actual, "status": b.status,
                 "external_url": b.external_url}
                for b in bugs
            ]
        }
    finally:
        db.close()


def get_eval_impl(project_id: int) -> dict:
    db = SessionLocal()
    try:
        project = _project_for(db, project_id, "viewer")
        bugs = db.query(Bug).filter(Bug.project_id == project_id).all()
        run = (
            db.query(Run).filter(Run.project_id == project_id, Run.kind == "test",
                                 Run.status == "done")
            .order_by(Run.id.desc()).first()
        )
        results = db.query(TestResult).filter(TestResult.run_id == run.id).all() if run else []
        proposed = project.llm_cases_proposed or 0
        valid = project.llm_cases_valid or 0
        return {
            "seeded_bug_eval": reports.eval_summary(bugs, results) if project.is_sample else None,
            "llm_generation_eval": {
                "proposed": proposed, "valid": valid,
                "validity_rate": round(valid / proposed, 3) if proposed else None,
            },
        }
    finally:
        db.close()


@mcp.tool()
def explore_site(url: str, permission_confirmed: bool = False, name: str = "",
                 openapi_url: str = "", max_pages: int = 10, max_tests: int = 50) -> dict:
    """Explore a website you own/have permission to test (SSRF-guarded, same-domain crawl).

    Creates a TestPilot project and crawls pages/forms/links, returning the
    project_id to use with generate_tests/run_tests. permission_confirmed
    must be true.
    """
    try:
        return explore_site_impl(url, permission_confirmed, name, openapi_url,
                                 max_pages, max_tests)
    except (ValueError, UnsafeURLError) as exc:
        return {"error": str(exc)}


@mcp.tool()
def generate_tests(project_id: int) -> dict:
    """Generate UI + API test cases for an explored project (approval still required)."""
    try:
        return generate_tests_impl(project_id)
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
def run_tests(project_id: int) -> dict:
    """Run the approved (enabled) test cases for a project and return results."""
    try:
        return run_tests_impl(project_id)
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
def get_bugs(project_id: int) -> dict:
    """List bug reports for a project."""
    try:
        return get_bugs_impl(project_id)
    except Exception as exc:
        return {"error": str(exc)}


@mcp.tool()
def get_eval(project_id: int) -> dict:
    """Seeded-bug detection eval + LLM generation validity rate for a project."""
    try:
        return get_eval_impl(project_id)
    except Exception as exc:
        return {"error": str(exc)}


if __name__ == "__main__":
    mcp.run()  # stdio transport
