import json
import os
import asyncio
import sys
import threading
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import integrations, llm, reports, scheduler, services, visual
from .config import DEMO_EMAIL, DEMO_PASSWORD, FRONTEND_ORIGINS, SCREENSHOT_DIR
from .models import (
    Alert, AuditLog, Bug, Page, Project, ProjectMember, Run, SessionLocal,
    TestCase, TestResult, User, VisualBaseline, VisualDiff, ensure_schema, get_db,
)
from .openapi_util import parse_openapi
from .sample import SEEDED_BUGS
from .sample import router as sample_router
from .security import create_token, current_user, hash_password, mask_secret, verify_password
from .ssrf import UnsafeURLError, validate_url

app = FastAPI(title="TestPilot AI", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(sample_router)

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())


@app.on_event("startup")
def startup():
    ensure_schema()
    db = SessionLocal()
    try:
        if not db.query(User).filter(User.email == DEMO_EMAIL).first():
            db.add(User(email=DEMO_EMAIL, password_hash=hash_password(DEMO_PASSWORD), name="Demo User"))
            db.commit()
    finally:
        db.close()
    scheduler.start_scheduler()


@app.on_event("shutdown")
def shutdown():
    scheduler.stop_scheduler()


# ---------- schemas ----------
class AuthIn(BaseModel):
    email: str
    password: str
    name: str = ""


class ProjectIn(BaseModel):
    name: str
    target_url: str = ""
    openapi_url: str = ""
    openapi_text: str = ""
    permission_confirmed: bool = False
    max_pages: int = 10
    max_tests: int = 50
    auth_header_name: str = ""
    auth_header_value: str = ""


class CasePatch(BaseModel):
    enabled: bool | None = None
    name: str | None = None


class MonitorIn(BaseModel):
    enabled: bool
    interval_hours: float = 24.0


class MemberIn(BaseModel):
    email: str
    role: str = "viewer"


class MemberPatch(BaseModel):
    role: str


class ApprovalIn(BaseModel):
    approved: bool = False


# ---------- helpers ----------
def project_or_404(db: Session, project_id: int, user: User, min_role: str = "viewer"):
    """Role enforcement for every project endpoint.

    Non-members get 404 (project existence is not leaked); members with an
    insufficient role get 403. Roles: viewer < editor < owner.
    """
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    role = services.project_role(db, project, user)
    if role is None:
        raise HTTPException(404, "Project not found")
    if services.ROLE_RANK[role] < services.ROLE_RANK[min_role]:
        raise HTTPException(403, f"This action requires the {min_role} role (you are {role})")
    return project, role


def serialize_project(p: Project, role: str = "owner") -> dict:
    proposed = p.llm_cases_proposed or 0
    valid = p.llm_cases_valid or 0
    return {
        "id": p.id, "name": p.name, "target_url": p.target_url,
        "openapi_url": p.openapi_url, "has_openapi_text": bool(p.openapi_text),
        "permission_confirmed": p.permission_confirmed,
        "max_pages": p.max_pages, "max_tests": p.max_tests,
        "auth_header_name": p.auth_header_name,
        "auth_header_masked": mask_secret(p.auth_header_value),
        "is_sample": p.is_sample, "role": role,
        "monitor": {
            "enabled": bool(p.monitor_enabled),
            "interval_hours": p.monitor_interval_hours,
            "last_run_at": p.monitor_last_run_at.isoformat() if p.monitor_last_run_at else None,
            "next_run_at": p.monitor_next_run_at.isoformat() if p.monitor_next_run_at else None,
        },
        "llm_eval": {
            "proposed": proposed, "valid": valid,
            "validity_rate": round(valid / proposed, 3) if proposed else None,
        },
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


def serialize_member(m: ProjectMember) -> dict:
    return {
        "id": m.id, "email": m.email, "role": m.role, "status": m.status,
        "user_id": m.user_id,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def serialize_alert(a: Alert) -> dict:
    return {
        "id": a.id, "run_id": a.run_id, "kind": a.kind, "message": a.message,
        "detail": json.loads(a.detail or "{}"), "acknowledged": a.acknowledged,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


# ---------- meta / auth ----------
@app.get("/health")
def health():
    return {"status": "ok", "service": "testpilot-ai"}


@app.get("/api/meta")
def meta():
    return {
        "llm_mode": llm.llm_mode(), "seeded_bugs": SEEDED_BUGS,
        "demo_email": DEMO_EMAIL, "integrations": integrations.integration_status(),
    }


@app.post("/api/auth/register")
def register(body: AuthIn, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "Email already registered")
    user = User(email=email, password_hash=hash_password(body.password), name=body.name)
    db.add(user)
    db.commit()
    db.refresh(user)
    services.claim_invites(db, user)
    return {"token": create_token(user), "user": {"id": user.id, "email": user.email, "name": user.name}}


@app.post("/api/auth/login")
def login(body: AuthIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == body.email.strip().lower()).first()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Invalid email or password")
    services.claim_invites(db, user)
    return {"token": create_token(user), "user": {"id": user.id, "email": user.email, "name": user.name}}


@app.get("/api/auth/me")
def me(user: User = Depends(current_user)):
    return {"id": user.id, "email": user.email, "name": user.name}


# ---------- projects ----------
@app.get("/api/projects")
def list_projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    owned = db.query(Project).filter(Project.owner_id == user.id).all()
    shared_ids = [
        m.project_id
        for m in db.query(ProjectMember)
        .filter((ProjectMember.user_id == user.id) | (ProjectMember.email == user.email.lower()))
        .all()
    ]
    shared = (
        db.query(Project).filter(Project.id.in_(shared_ids)).all() if shared_ids else []
    )
    by_id = {p.id: p for p in owned + shared}
    projects = sorted(by_id.values(), key=lambda p: p.id, reverse=True)
    return [serialize_project(p, services.project_role(db, p, user) or "viewer") for p in projects]


@app.post("/api/projects")
def create_project(body: ProjectIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not body.permission_confirmed:
        raise HTTPException(422, "Confirm you own or have permission to test this target")
    if not body.target_url and not body.openapi_url and not body.openapi_text:
        raise HTTPException(422, "Provide a target URL and/or an OpenAPI URL/file")
    for url in (body.target_url, body.openapi_url):
        if url:
            try:
                validate_url(url)
            except UnsafeURLError as exc:
                raise HTTPException(422, str(exc))
    if body.openapi_text:
        try:
            parse_openapi(body.openapi_text)
        except Exception as exc:
            raise HTTPException(422, f"Invalid OpenAPI document: {exc}")
    project = Project(
        owner_id=user.id, name=body.name, target_url=body.target_url,
        openapi_url=body.openapi_url, openapi_text=body.openapi_text,
        permission_confirmed=True,
        max_pages=max(1, min(body.max_pages, 50)),
        max_tests=max(1, min(body.max_tests, 200)),
        auth_header_name=body.auth_header_name, auth_header_value=body.auth_header_value,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return serialize_project(project, "owner")


@app.post("/api/projects/sample")
def create_sample_project(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    base = str(request.base_url).rstrip("/")
    project = Project(
        owner_id=user.id, name="Sample Shop (bundled demo)",
        target_url=f"{base}/sample-app/", openapi_url=f"{base}/sample-app/openapi.json",
        permission_confirmed=True, max_pages=10, max_tests=50, is_sample=True,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return serialize_project(project, "owner")


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, _ = project_or_404(db, project_id, user, "owner")
    db.delete(project)
    db.commit()
    return {"deleted": project_id}


@app.get("/api/projects/{project_id}")
def project_detail(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, role = project_or_404(db, project_id, user, "viewer")
    pages = db.query(Page).filter(Page.project_id == project_id).all()
    cases = db.query(TestCase).filter(TestCase.project_id == project_id).order_by(TestCase.id).all()
    runs = db.query(Run).filter(Run.project_id == project_id).order_by(Run.id.desc()).limit(20).all()
    bugs = db.query(Bug).filter(Bug.project_id == project_id).order_by(Bug.id.desc()).all()
    latest_test_run = next((r for r in runs if r.kind == "test" and r.status == "done"), None)
    results = []
    if latest_test_run:
        results = db.query(TestResult).filter(TestResult.run_id == latest_test_run.id).all()
    audits = (
        db.query(AuditLog).filter(AuditLog.project_id == project_id)
        .order_by(AuditLog.id.desc()).limit(100).all()
    )
    members = db.query(ProjectMember).filter(ProjectMember.project_id == project_id).all()
    alerts = (
        db.query(Alert).filter(Alert.project_id == project_id)
        .order_by(Alert.id.desc()).limit(50).all()
    )
    baselines = db.query(VisualBaseline).filter(VisualBaseline.project_id == project_id).all()
    diffs = (
        db.query(VisualDiff).filter(VisualDiff.project_id == project_id)
        .order_by(VisualDiff.id.desc()).limit(50).all()
    )
    return {
        "project": serialize_project(project, role),
        "pages": [
            {
                "id": p.id, "url": p.url, "status_code": p.status_code, "title": p.title,
                "links": json.loads(p.links or "[]"), "forms": json.loads(p.forms or "[]"),
                "buttons": json.loads(p.buttons or "[]"), "images": json.loads(p.images or "[]"),
                "console_errors": json.loads(p.console_errors or "[]"),
                "network_errors": json.loads(p.network_errors or "[]"),
                "screenshot": os.path.basename(p.screenshot) if p.screenshot else "",
            }
            for p in pages
        ],
        "test_cases": [
            {
                "id": c.id, "kind": c.kind, "name": c.name, "rationale": c.rationale,
                "steps": json.loads(c.steps or "{}"), "enabled": c.enabled,
                "source": c.source, "seeded_bug_id": c.seeded_bug_id,
            }
            for c in cases
        ],
        "runs": [
            {
                "id": r.id, "kind": r.kind, "trigger": r.trigger, "status": r.status,
                "step_log": json.loads(r.step_log or "[]"),
                "summary": json.loads(r.summary or "{}"),
                "started_at": r.started_at.isoformat() if r.started_at else None,
            }
            for r in runs
        ],
        "results": [
            {
                "id": r.id, "name": r.name, "kind": r.kind, "status": r.status,
                "duration_ms": r.duration_ms, "detail": r.detail,
                "expected": r.expected, "actual": r.actual,
                "screenshot": os.path.basename(r.screenshot) if r.screenshot else "",
                "seeded_bug_id": r.seeded_bug_id,
            }
            for r in results
        ],
        "bugs": [
            {
                "id": b.id, "title": b.title, "severity": b.severity,
                "repro_steps": b.repro_steps, "expected": b.expected, "actual": b.actual,
                "screenshot": os.path.basename(b.screenshot) if b.screenshot else "",
                "seeded_bug_id": b.seeded_bug_id, "status": b.status,
                "external_provider": b.external_provider, "external_id": b.external_id,
                "external_url": b.external_url,
            }
            for b in bugs
        ],
        "members": [serialize_member(m) for m in members],
        "alerts": [serialize_alert(a) for a in alerts],
        "visual": {
            "baselines": [
                {"id": b.id, "url": b.url,
                 "screenshot": os.path.basename(b.screenshot) if b.screenshot else ""}
                for b in baselines
            ],
            "diffs": [
                {
                    "id": d.id, "url": d.url, "run_id": d.run_id,
                    "diff_ratio": d.diff_ratio, "changed": d.changed,
                    "created_at": d.created_at.isoformat() if d.created_at else None,
                }
                for d in diffs
            ],
        },
        "integrations": integrations.integration_status(),
        "audit_logs": [
            {"id": a.id, "tool": a.tool, "detail": a.detail,
             "created_at": a.created_at.isoformat() if a.created_at else None}
            for a in audits
        ],
        "evals": reports.eval_summary(bugs, results) if project.is_sample else None,
        "trends": [
            {"run_id": r.id, **json.loads(r.summary or "{}")}
            for r in reversed(runs) if r.kind == "test" and r.status == "done"
        ],
    }


# ---------- explore / generate / run ----------
@app.post("/api/projects/{project_id}/explore")
def explore_project(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, _ = project_or_404(db, project_id, user, "editor")
    if not project.target_url:
        raise HTTPException(422, "Project has no target URL to explore")
    run = Run(project_id=project_id, kind="explore", status="queued", trigger="manual")
    db.add(run)
    db.commit()
    db.refresh(run)
    threading.Thread(target=services.explore_job, args=(project_id, run.id), daemon=True).start()
    return {"run_id": run.id, "status": run.status}


@app.post("/api/projects/{project_id}/generate")
def generate_cases(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, _ = project_or_404(db, project_id, user, "editor")
    try:
        return services.generate_cases_for_project(db, project)
    except services.GenerateError as exc:
        raise HTTPException(422, str(exc))


@app.patch("/api/projects/{project_id}/cases/{case_id}")
def patch_case(project_id: int, case_id: int, body: CasePatch,
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_or_404(db, project_id, user, "editor")
    case = db.get(TestCase, case_id)
    if case is None or case.project_id != project_id:
        raise HTTPException(404, "Test case not found")
    if body.enabled is not None:
        case.enabled = body.enabled
    if body.name:
        case.name = body.name
    db.commit()
    return {"id": case.id, "enabled": case.enabled, "name": case.name}


@app.post("/api/projects/{project_id}/run")
def run_tests(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, _ = project_or_404(db, project_id, user, "editor")
    try:
        run = services.start_test_run(db, project, trigger="manual")
    except services.GenerateError as exc:
        raise HTTPException(422, str(exc))
    threading.Thread(target=services.run_job, args=(project_id, run.id), daemon=True).start()
    enabled = (
        db.query(TestCase)
        .filter(TestCase.project_id == project_id, TestCase.enabled.is_(True))
        .count()
    )
    return {"run_id": run.id, "status": run.status, "cases": enabled}


# ---------- monitoring + alerts ----------
@app.put("/api/projects/{project_id}/monitor")
def set_monitor(project_id: int, body: MonitorIn,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, role = project_or_404(db, project_id, user, "editor")
    if not (0.01 <= body.interval_hours <= 24 * 30):
        raise HTTPException(422, "interval_hours must be between 0.01 and 720")
    project.monitor_enabled = body.enabled
    project.monitor_interval_hours = body.interval_hours
    if body.enabled:
        project.monitor_next_run_at = services.next_monitor_time(project)
    else:
        project.monitor_next_run_at = None
    db.commit()
    services.audit(
        db, project_id, None, "monitor_config",
        f"Monitoring {'enabled' if body.enabled else 'disabled'} "
        f"(every {body.interval_hours}h) by {user.email}",
    )
    return serialize_project(project, role)["monitor"]


@app.post("/api/projects/{project_id}/monitor/run-now")
def monitor_run_now(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Trigger a regression run immediately (same comparison/alert path as scheduled)."""
    project, _ = project_or_404(db, project_id, user, "editor")
    try:
        run = services.start_test_run(db, project, trigger="monitor")
    except services.GenerateError as exc:
        raise HTTPException(422, str(exc))
    project.monitor_last_run_at = datetime.now(timezone.utc)
    if project.monitor_enabled:
        project.monitor_next_run_at = services.next_monitor_time(project)
    db.commit()
    threading.Thread(target=services.run_job, args=(project_id, run.id), daemon=True).start()
    return {"run_id": run.id, "status": run.status, "trigger": "monitor"}


@app.get("/api/projects/{project_id}/alerts")
def list_alerts(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_or_404(db, project_id, user, "viewer")
    alerts = (
        db.query(Alert).filter(Alert.project_id == project_id)
        .order_by(Alert.id.desc()).limit(100).all()
    )
    return [serialize_alert(a) for a in alerts]


@app.post("/api/projects/{project_id}/alerts/{alert_id}/ack")
def ack_alert(project_id: int, alert_id: int,
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_or_404(db, project_id, user, "editor")
    alert = db.get(Alert, alert_id)
    if alert is None or alert.project_id != project_id:
        raise HTTPException(404, "Alert not found")
    alert.acknowledged = True
    db.commit()
    return serialize_alert(alert)


# ---------- team sharing ----------
@app.get("/api/projects/{project_id}/members")
def list_members(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_or_404(db, project_id, user, "viewer")
    members = db.query(ProjectMember).filter(ProjectMember.project_id == project_id).all()
    return [serialize_member(m) for m in members]


@app.post("/api/projects/{project_id}/members")
def invite_member(project_id: int, body: MemberIn,
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, _ = project_or_404(db, project_id, user, "owner")
    email = body.email.strip().lower()
    if body.role not in ("viewer", "editor"):
        raise HTTPException(422, "Role must be viewer or editor")
    if not email or "@" not in email:
        raise HTTPException(422, "Provide a valid email")
    owner = db.get(User, project.owner_id)
    if owner and owner.email.lower() == email:
        raise HTTPException(422, "That user already owns the project")
    member = (
        db.query(ProjectMember)
        .filter(ProjectMember.project_id == project_id, ProjectMember.email == email)
        .first()
    )
    invited_user = db.query(User).filter(User.email == email).first()
    if member is None:
        member = ProjectMember(
            project_id=project_id, email=email, role=body.role, invited_by=user.id,
            user_id=invited_user.id if invited_user else None,
            status="active" if invited_user else "invited",
        )
        db.add(member)
    else:
        member.role = body.role
        if invited_user:
            member.user_id = invited_user.id
            member.status = "active"
    db.commit()
    db.refresh(member)
    services.audit(db, project_id, None, "member_invite",
                   f"{user.email} invited {email} as {body.role}")
    return serialize_member(member)


@app.patch("/api/projects/{project_id}/members/{member_id}")
def patch_member(project_id: int, member_id: int, body: MemberPatch,
                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_or_404(db, project_id, user, "owner")
    if body.role not in ("viewer", "editor"):
        raise HTTPException(422, "Role must be viewer or editor")
    member = db.get(ProjectMember, member_id)
    if member is None or member.project_id != project_id:
        raise HTTPException(404, "Member not found")
    member.role = body.role
    db.commit()
    return serialize_member(member)


@app.delete("/api/projects/{project_id}/members/{member_id}")
def remove_member(project_id: int, member_id: int,
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_or_404(db, project_id, user, "owner")
    member = db.get(ProjectMember, member_id)
    if member is None or member.project_id != project_id:
        raise HTTPException(404, "Member not found")
    db.delete(member)
    db.commit()
    return {"deleted": member_id}


# ---------- visual regression ----------
@app.post("/api/projects/{project_id}/visual/baseline/{page_id}")
def promote_baseline(project_id: int, page_id: int,
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Accept a page's latest screenshot as the new visual baseline."""
    project, _ = project_or_404(db, project_id, user, "editor")
    page = db.get(Page, page_id)
    if page is None or page.project_id != project_id:
        raise HTTPException(404, "Page not found")
    if not page.screenshot or not os.path.isfile(page.screenshot):
        raise HTTPException(422, "No screenshot for this page (Playwright mode required)")
    baseline = visual.promote_to_baseline(db, project, page.url, page.screenshot)
    services.audit(db, project_id, None, "visual_baseline",
                   f"Baseline updated for {page.url} by {user.email}")
    return {"id": baseline.id, "url": baseline.url}


@app.get("/api/projects/{project_id}/visual/image/{diff_id}/{which}")
def visual_image(project_id: int, diff_id: int, which: str,
                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_or_404(db, project_id, user, "viewer")
    diff = db.get(VisualDiff, diff_id)
    if diff is None or diff.project_id != project_id or which not in ("baseline", "current"):
        raise HTTPException(404, "Visual diff image not found")
    path = diff.baseline_screenshot if which == "baseline" else diff.current_screenshot
    if not path or not os.path.isfile(path):
        raise HTTPException(404, "Image file no longer exists")
    return FileResponse(path, media_type="image/png")


# ---------- integrations (approval-gated posting) ----------
@app.get("/api/integrations/status")
def integrations_status(user: User = Depends(current_user)):
    return integrations.integration_status()


def _post_bug(project_id: int, bug_id: int, body: ApprovalIn, provider: str,
              user: User, db: Session):
    project, _ = project_or_404(db, project_id, user, "editor")
    if not body.approved:
        raise HTTPException(422, "Human approval required before posting externally")
    bug = db.get(Bug, bug_id)
    if bug is None or bug.project_id != project_id:
        raise HTTPException(404, "Bug not found")
    if bug.external_provider == provider and bug.external_url:
        return {"provider": provider, "id": bug.external_id, "url": bug.external_url,
                "already_posted": True}
    create = (
        integrations.create_github_issue if provider == "github"
        else integrations.create_jira_issue
    )
    try:
        result = create(project.name, bug)
    except integrations.IntegrationError as exc:
        raise HTTPException(409, str(exc))
    bug.external_provider = provider
    bug.external_id = result["id"]
    bug.external_url = result["url"]
    db.commit()
    services.audit(db, project_id, None, f"{provider}_issue",
                   f"Bug #{bug.id} posted to {provider} by {user.email}: {result['url']}")
    return {"provider": provider, **result, "already_posted": False}


@app.post("/api/projects/{project_id}/bugs/{bug_id}/github")
def post_bug_github(project_id: int, bug_id: int, body: ApprovalIn,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _post_bug(project_id, bug_id, body, "github", user, db)


@app.post("/api/projects/{project_id}/bugs/{bug_id}/jira")
def post_bug_jira(project_id: int, bug_id: int, body: ApprovalIn,
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _post_bug(project_id, bug_id, body, "jira", user, db)


@app.post("/api/projects/{project_id}/integrations/slack/summary")
def slack_summary(project_id: int, body: ApprovalIn,
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, _ = project_or_404(db, project_id, user, "editor")
    if not body.approved:
        raise HTTPException(422, "Human approval required before posting externally")
    run = (
        db.query(Run).filter(Run.project_id == project_id, Run.kind == "test",
                             Run.status == "done")
        .order_by(Run.id.desc()).first()
    )
    if run is None:
        raise HTTPException(422, "No completed test run to summarise yet")
    counts = json.loads(run.summary or "{}")
    try:
        result = integrations.post_slack_summary(project.name, run, counts)
    except integrations.IntegrationError as exc:
        raise HTTPException(409, str(exc))
    services.audit(db, project_id, run.id, "slack_summary",
                   f"Run summary posted to Slack by {user.email}")
    return result


# ---------- exports ----------
@app.get("/api/projects/{project_id}/export/report.html", response_class=HTMLResponse)
def export_report(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, _ = project_or_404(db, project_id, user, "viewer")
    run = (
        db.query(Run).filter(Run.project_id == project_id, Run.kind == "test", Run.status == "done")
        .order_by(Run.id.desc()).first()
    )
    results = db.query(TestResult).filter(TestResult.run_id == run.id).all() if run else []
    bugs = db.query(Bug).filter(Bug.project_id == project_id).all()
    evaluation = reports.eval_summary(bugs, results) if project.is_sample else None
    return reports.html_report(project, run, results, bugs, evaluation)


@app.get("/api/projects/{project_id}/export/issues.md", response_class=PlainTextResponse)
def export_issues(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project, _ = project_or_404(db, project_id, user, "viewer")
    bugs = db.query(Bug).filter(Bug.project_id == project_id).all()
    return reports.github_issues_markdown(project.name, bugs)


@app.get("/api/projects/{project_id}/export/playwright.py", response_class=PlainTextResponse)
def export_playwright(project_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_or_404(db, project_id, user, "viewer")
    cases = db.query(TestCase).filter(TestCase.project_id == project_id).all()
    return reports.playwright_code_export(cases)


@app.get("/api/screenshots/{filename}")
def screenshot(filename: str, user: User = Depends(current_user)):
    safe = os.path.basename(filename)
    path = os.path.join(SCREENSHOT_DIR, safe)
    if not os.path.isfile(path):
        raise HTTPException(404, "Screenshot not found")
    return FileResponse(path, media_type="image/png")
