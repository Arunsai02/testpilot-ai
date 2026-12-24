"""Shared agent services used by the API, scheduler, and MCP server.

Explore / generate / run jobs live here (synchronous; callers wrap them in a
thread when they want background execution) so every entry point gets the
same SSRF guard, caps, audit log, visual diffing, alert comparison, and
Slack summary behaviour.
"""
import json
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.orm import Session

from . import explorer, generator, integrations, llm, runner, visual
from .models import (
    Alert, AuditLog, Bug, Page, Project, ProjectMember, Run, SessionLocal,
    TestCase, TestResult,
)
from .openapi_util import parse_openapi
from .ssrf import UnsafeURLError, validate_url

ROLE_RANK = {"viewer": 1, "editor": 2, "owner": 3}


# ---------- permissions ----------
def project_role(db: Session, project: Project, user) -> str | None:
    if user is None:
        return None
    if project.owner_id == user.id:
        return "owner"
    member = (
        db.query(ProjectMember)
        .filter(
            ProjectMember.project_id == project.id,
            (ProjectMember.user_id == user.id)
            | (ProjectMember.email == user.email.lower()),
        )
        .first()
    )
    return member.role if member else None


def claim_invites(db: Session, user) -> int:
    """Link pending email invites to a user who just registered/logged in."""
    pending = (
        db.query(ProjectMember)
        .filter(ProjectMember.email == user.email.lower(), ProjectMember.user_id.is_(None))
        .all()
    )
    for member in pending:
        member.user_id = user.id
        member.status = "active"
    if pending:
        db.commit()
    return len(pending)


# ---------- audit / logging ----------
def audit(db: Session, project_id, run_id, tool: str, detail: str):
    db.add(AuditLog(project_id=project_id, run_id=run_id, tool=tool, detail=detail[:1000]))
    db.commit()


def make_logger(db: Session, run: Run):
    def log(message: str):
        steps = json.loads(run.step_log or "[]")
        steps.append(f"{datetime.now(timezone.utc).strftime('%H:%M:%S')} {message}")
        run.step_log = json.dumps(steps[-200:])
        db.commit()

    return log


def upsert_bug(db: Session, project: Project, run_id, title, severity, repro, expected, actual,
               screenshot="", seeded_bug_id=""):
    existing = (
        db.query(Bug)
        .filter(Bug.project_id == project.id, Bug.status == "open")
        .filter((Bug.seeded_bug_id == seeded_bug_id) if seeded_bug_id else (Bug.title == title))
        .first()
    )
    if existing:
        return existing
    bug = Bug(
        project_id=project.id, run_id=run_id, title=title, severity=severity,
        repro_steps=repro, expected=expected, actual=actual,
        screenshot=screenshot, seeded_bug_id=seeded_bug_id,
    )
    db.add(bug)
    db.commit()
    return bug


# ---------- explore ----------
def explore_job(project_id: int, run_id: int):
    db = SessionLocal()
    try:
        project = db.get(Project, project_id)
        run = db.get(Run, run_id)
        run.status = "running"
        db.commit()
        log = make_logger(db, run)
        audit_fn = lambda tool, detail: audit(db, project_id, run_id, tool, detail)  # noqa: E731
        log(f"Exploring {project.target_url} (max {project.max_pages} pages, same-domain only)")
        pages, mode = explorer.explore(project.target_url, project.max_pages, run_id, log, audit_fn)
        db.query(Page).filter(Page.project_id == project_id).delete()
        visual_results = []
        for p in pages:
            db.add(Page(
                project_id=project_id, url=p["url"], status_code=p["status_code"], title=p["title"],
                links=json.dumps(p["links"]), forms=json.dumps(p["forms"]),
                buttons=json.dumps(p["buttons"]), images=json.dumps(p["images"]),
                console_errors=json.dumps(p["console_errors"]),
                network_errors=json.dumps(p["network_errors"]), screenshot=p["screenshot"],
            ))
            db.commit()
            # Visual regression: baseline on first sight, pixel-diff afterwards.
            try:
                outcome = visual.process_page_screenshot(
                    db, project, run_id, p["url"], p["screenshot"], audit_fn
                )
                if outcome:
                    visual_results.append(outcome)
                    if outcome["changed"]:
                        log(f"🖼 Visual change on {p['url']}: "
                            f"{outcome['diff_ratio'] * 100:.2f}% pixels differ from baseline")
            except Exception as exc:  # visual diff must never fail exploration
                log(f"Visual diff skipped for {p['url']}: {exc}")
            if p["status_code"] >= 400:
                upsert_bug(db, project, run_id, f"Broken page/link: {p['url']} returned {p['status_code']}",
                           "medium", f"1. Open {p['url']}", "HTTP status < 400",
                           f"HTTP {p['status_code']}", p["screenshot"],
                           "B1" if "/sample-app/missing-page" in p["url"] else "")
            for err in p["console_errors"]:
                upsert_bug(db, project, run_id, f"Console error on {p['url']}", "medium",
                           f"1. Open {p['url']}\n2. Open browser console", "No console errors", err,
                           p["screenshot"],
                           "B2" if p["url"].rstrip("/").endswith("/sample-app") else "")
        broken = sum(1 for p in pages if p["status_code"] >= 400)
        console = sum(len(p["console_errors"]) for p in pages)
        visual_changed = sum(1 for v in visual_results if v["changed"])
        run.summary = json.dumps({
            "mode": mode, "pages": len(pages), "broken": broken,
            "console_errors": console, "visual_changed": visual_changed,
            "visual_checked": len(visual_results),
        })
        run.status = "done"
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        log(f"Exploration done ({mode} mode): {len(pages)} pages, {broken} broken, "
            f"{console} console errors, {visual_changed} visual changes")
    except Exception as exc:
        run = db.get(Run, run_id)
        if run:
            run.status = "failed"
            run.summary = json.dumps({"error": str(exc)})
            db.commit()
    finally:
        db.close()


# ---------- generate ----------
class GenerateError(ValueError):
    pass


def generate_cases_for_project(db: Session, project: Project) -> dict:
    pages = [
        {
            "url": p.url, "title": p.title, "links": json.loads(p.links or "[]"),
            "forms": json.loads(p.forms or "[]"), "buttons": json.loads(p.buttons or "[]"),
            "images": json.loads(p.images or "[]"),
        }
        for p in db.query(Page).filter(Page.project_id == project.id).all()
    ]
    spec = None
    openapi_text = project.openapi_text
    if not openapi_text and project.openapi_url:
        try:
            validate_url(project.openapi_url)
            resp = httpx.get(project.openapi_url, timeout=15, follow_redirects=False, trust_env=False)
            resp.raise_for_status()
            openapi_text = resp.text
        except UnsafeURLError as exc:
            raise GenerateError(str(exc)) from exc
        except Exception as exc:
            raise GenerateError(f"Could not fetch OpenAPI document: {exc}") from exc
    if openapi_text:
        try:
            spec = parse_openapi(openapi_text)
        except Exception as exc:
            raise GenerateError(f"Invalid OpenAPI document: {exc}") from exc
    if not pages and not spec:
        raise GenerateError("Explore the site first or provide an OpenAPI document")
    generated, llm_stats = generator.generate_all(
        pages, spec, project.target_url, project.max_tests
    )
    db.query(TestCase).filter(TestCase.project_id == project.id).delete()
    for case in generated:
        db.add(TestCase(
            project_id=project.id, kind=case["kind"], name=case["name"],
            rationale=case["rationale"], steps=json.dumps(case["steps"]),
            enabled=case.get("enabled", True), source=case["source"],
            seeded_bug_id=case.get("seeded_bug_id", ""),
        ))
    project.llm_cases_proposed = (project.llm_cases_proposed or 0) + llm_stats["proposed"]
    project.llm_cases_valid = (project.llm_cases_valid or 0) + llm_stats["valid"]
    db.commit()
    audit(db, project.id, None, "generate_tests",
          f"{len(generated)} cases ({sum(1 for c in generated if c['kind'] == 'ui')} UI, "
          f"{sum(1 for c in generated if c['kind'] == 'api')} API, llm_mode={llm.llm_mode()}, "
          f"llm proposed={llm_stats['proposed']} valid={llm_stats['valid']})")
    return {"generated": len(generated), "llm_mode": llm.llm_mode(), "llm_stats": llm_stats}


# ---------- run + alert comparison ----------
def _failed_names(db: Session, run_id: int) -> set[str]:
    return {
        r.name
        for r in db.query(TestResult)
        .filter(TestResult.run_id == run_id, TestResult.status == "failed")
        .all()
    }


def compare_and_alert(db: Session, project: Project, run: Run) -> Alert | None:
    """Compare this test run's failures with the previous completed test run.

    Monitoring only: manual runs never create alerts. For scheduled /
    monitor-triggered runs, creates an alert when new failures appear (all
    failures count as new on the first monitored run), when failures
    recover, or a regression_ok record when nothing changed so the
    monitoring history shows the comparison happened.
    """
    if run.trigger not in ("scheduled", "monitor"):
        return None
    previous = (
        db.query(Run)
        .filter(
            Run.project_id == project.id, Run.kind == "test",
            Run.status == "done", Run.id < run.id,
        )
        .order_by(Run.id.desc())
        .first()
    )
    current_failed = _failed_names(db, run.id)
    previous_failed = _failed_names(db, previous.id) if previous else set()
    new_failures = sorted(current_failed - previous_failed)
    recovered = sorted(previous_failed - current_failed)
    detail = {
        "previous_run_id": previous.id if previous else None,
        "new_failures": new_failures,
        "recovered": recovered,
        "current_failed": sorted(current_failed),
    }
    if new_failures:
        alert = Alert(
            project_id=project.id, run_id=run.id, kind="new_failures",
            message=(
                f"{len(new_failures)} new failure(s) in run #{run.id}"
                + (f" vs run #{previous.id}" if previous else " (first monitored run)")
                + ": " + "; ".join(new_failures[:5])
            ),
            detail=json.dumps(detail),
        )
    elif recovered:
        alert = Alert(
            project_id=project.id, run_id=run.id, kind="recovered",
            message=f"{len(recovered)} failure(s) recovered in run #{run.id}: "
                    + "; ".join(recovered[:5]),
            detail=json.dumps(detail),
        )
    else:
        alert = Alert(
            project_id=project.id, run_id=run.id, kind="regression_ok",
            message=(
                f"Regression check run #{run.id}: no new failures"
                + (f" vs run #{previous.id}" if previous else "")
                + f" ({len(current_failed)} known failure(s) unchanged)."
            ),
            detail=json.dumps(detail),
        )
    db.add(alert)
    db.commit()
    db.refresh(alert)
    audit(db, project.id, run.id, "alert", f"{alert.kind}: {alert.message[:300]}")
    return alert


def run_job(project_id: int, run_id: int):
    db = SessionLocal()
    ui_executor = None
    try:
        project = db.get(Project, project_id)
        run = db.get(Run, run_id)
        run.status = "running"
        db.commit()
        log = make_logger(db, run)
        audit_fn = lambda tool, detail: audit(db, project_id, run_id, tool, detail)  # noqa: E731
        cases = (
            db.query(TestCase)
            .filter(TestCase.project_id == project_id, TestCase.enabled.is_(True))
            .order_by(TestCase.id)
            .limit(project.max_tests)
            .all()
        )
        log(f"Running {len(cases)} approved test cases (trigger: {run.trigger})")
        ui_executor = runner.make_ui_executor(run_id, log)
        log(f"UI executor mode: {ui_executor.mode}")
        auth_header = (project.auth_header_name or "Authorization", project.auth_header_value)
        counts = {"passed": 0, "failed": 0, "flaky": 0, "error": 0}
        for case in cases:
            outcome = runner.execute_case(case, ui_executor, auth_header, audit_fn)
            counts[outcome["status"]] = counts.get(outcome["status"], 0) + 1
            db.add(TestResult(
                run_id=run_id, test_case_id=case.id, name=case.name, kind=case.kind,
                status=outcome["status"], duration_ms=outcome["duration_ms"],
                detail=outcome["detail"], expected=outcome["expected"], actual=outcome["actual"],
                screenshot=outcome["screenshot"], seeded_bug_id=case.seeded_bug_id,
            ))
            db.commit()
            icon = {"passed": "✓", "failed": "✗", "flaky": "~", "error": "!"}[outcome["status"]]
            log(f"{icon} [{case.kind.upper()}] {case.name} — {outcome['status']}")
            if outcome["status"] == "failed":
                steps = json.loads(case.steps or "{}")
                repro = f"1. Run test case: {case.name}\n2. {case.rationale}"
                if steps.get("url"):
                    repro += f"\n3. Target: {steps['url']}"
                upsert_bug(db, project, run_id, case.name, outcome["severity"], repro,
                           outcome["expected"], outcome["actual"], outcome["screenshot"],
                           case.seeded_bug_id)
        run.summary = json.dumps({**counts, "total": len(cases), "mode": ui_executor.mode})
        run.status = "done"
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        log(f"Run done: {counts}")
        alert = compare_and_alert(db, project, run)
        if alert:
            log(f"🔔 Alert [{alert.kind}]: {alert.message}")
        # Optional Slack run summary — never fails the run.
        if integrations.integration_status()["slack"]["configured"]:
            try:
                integrations.post_slack_summary(
                    project.name, run, {**counts, "total": len(cases)}
                )
                audit(db, project_id, run_id, "slack_summary", "Run summary posted to Slack")
                log("Run summary posted to Slack")
            except Exception as exc:
                audit(db, project_id, run_id, "slack_summary_failed", str(exc)[:300])
                log(f"Slack summary failed: {exc}")
    except Exception as exc:
        run = db.get(Run, run_id)
        if run:
            run.status = "failed"
            run.summary = json.dumps({"error": str(exc)})
            run.finished_at = datetime.now(timezone.utc)
            db.commit()
            if run.trigger in ("scheduled", "monitor"):
                db.add(Alert(
                    project_id=project_id, run_id=run_id, kind="run_failed",
                    message=f"Monitored run #{run_id} failed to execute: {exc}",
                    detail=json.dumps({"error": str(exc)}),
                ))
                db.commit()
    finally:
        if ui_executor is not None:
            try:
                ui_executor.close()
            except Exception:
                pass
        db.close()


def start_test_run(db: Session, project: Project, trigger: str = "manual") -> Run:
    """Create a test run row; caller decides thread vs synchronous execution."""
    enabled = (
        db.query(TestCase)
        .filter(TestCase.project_id == project.id, TestCase.enabled.is_(True))
        .count()
    )
    if enabled == 0:
        raise GenerateError("No enabled test cases — generate and approve cases first")
    run = Run(project_id=project.id, kind="test", status="queued", trigger=trigger)
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def next_monitor_time(project: Project, from_time: datetime | None = None) -> datetime:
    base = from_time or datetime.now(timezone.utc)
    return base + timedelta(hours=max(float(project.monitor_interval_hours or 24), 0.01))
