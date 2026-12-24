"""Scheduled regression monitoring.

A daemon thread polls for projects whose monitor is enabled and due, then
re-runs their approved tests (same caps/SSRF/audit path as manual runs).
Alert comparison happens inside services.run_job. Disable with
TESTPILOT_SCHEDULER=off (tests do this and call run_due_once directly).

Single-instance assumption: run one backend process (or accept that two
instances could both fire; the queued/running guard limits overlap).
"""
import threading
from datetime import datetime, timezone

from . import services
from .config import SCHEDULER_ENABLED, SCHEDULER_POLL_SECONDS
from .models import Project, Run, SessionLocal, TestCase

_stop = threading.Event()
_thread: threading.Thread | None = None


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def due_projects(db, now: datetime | None = None) -> list[Project]:
    now = now or datetime.now(timezone.utc)
    projects = (
        db.query(Project).filter(Project.monitor_enabled.is_(True)).all()
    )
    due = []
    for project in projects:
        next_run = _aware(project.monitor_next_run_at)
        if next_run is None or next_run <= now:
            due.append(project)
    return due


def run_due_once(now: datetime | None = None) -> list[int]:
    """Run every due monitored project synchronously. Returns run ids."""
    now = now or datetime.now(timezone.utc)
    db = SessionLocal()
    run_ids: list[int] = []
    try:
        for project in due_projects(db, now):
            active = (
                db.query(Run)
                .filter(
                    Run.project_id == project.id, Run.kind == "test",
                    Run.status.in_(["queued", "running"]),
                )
                .first()
            )
            enabled = (
                db.query(TestCase)
                .filter(TestCase.project_id == project.id, TestCase.enabled.is_(True))
                .count()
            )
            # Always advance the schedule so a broken project cannot hot-loop.
            project.monitor_last_run_at = now
            project.monitor_next_run_at = services.next_monitor_time(project, now)
            db.commit()
            if active or enabled == 0:
                services.audit(
                    db, project.id, None, "scheduler_skip",
                    "Skipped scheduled run: "
                    + ("another run is active" if active else "no enabled test cases"),
                )
                continue
            run = services.start_test_run(db, project, trigger="scheduled")
            services.audit(
                db, project.id, run.id, "scheduler",
                f"Scheduled regression run started (every "
                f"{project.monitor_interval_hours}h)",
            )
            run_ids.append(run.id)
            services.run_job(project.id, run.id)
        return run_ids
    finally:
        db.close()


def _loop():
    while not _stop.wait(SCHEDULER_POLL_SECONDS):
        try:
            run_due_once()
        except Exception:
            # Scheduler must never crash the API process; next poll retries.
            pass


def start_scheduler():
    global _thread
    if not SCHEDULER_ENABLED or (_thread and _thread.is_alive()):
        return None
    _stop.clear()
    _thread = threading.Thread(target=_loop, daemon=True, name="testpilot-scheduler")
    _thread.start()
    return _thread


def stop_scheduler():
    _stop.set()
