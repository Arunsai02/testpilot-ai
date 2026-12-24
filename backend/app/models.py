from datetime import datetime, timezone

from sqlalchemy import inspect, text
from sqlalchemy import (
    Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, create_engine,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from .config import DATABASE_URL

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(512), nullable=False)
    name = Column(String(120), default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Project(Base):
    __tablename__ = "projects"
    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(200), nullable=False)
    target_url = Column(String(1000), default="")
    openapi_url = Column(String(1000), default="")
    openapi_text = Column(Text, default="")
    permission_confirmed = Column(Boolean, default=False)
    max_pages = Column(Integer, default=10)
    max_tests = Column(Integer, default=50)
    auth_header_name = Column(String(120), default="")
    auth_header_value = Column(String(1000), default="")  # never returned by the API
    is_sample = Column(Boolean, default=False)
    # Scheduled regression monitoring
    monitor_enabled = Column(Boolean, default=False)
    monitor_interval_hours = Column(Float, default=24.0)
    monitor_last_run_at = Column(DateTime(timezone=True), nullable=True)
    monitor_next_run_at = Column(DateTime(timezone=True), nullable=True)
    # LLM generation eval counters (cumulative)
    llm_cases_proposed = Column(Integer, default=0)
    llm_cases_valid = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    runs = relationship("Run", back_populates="project", cascade="all, delete-orphan")
    pages = relationship("Page", back_populates="project", cascade="all, delete-orphan")
    test_cases = relationship("TestCase", back_populates="project", cascade="all, delete-orphan")
    bugs = relationship("Bug", back_populates="project", cascade="all, delete-orphan")
    members = relationship("ProjectMember", back_populates="project", cascade="all, delete-orphan")
    alerts = relationship("Alert", back_populates="project", cascade="all, delete-orphan")
    visual_baselines = relationship("VisualBaseline", back_populates="project", cascade="all, delete-orphan")
    visual_diffs = relationship("VisualDiff", back_populates="project", cascade="all, delete-orphan")


class Run(Base):
    __tablename__ = "runs"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    kind = Column(String(20), default="test")  # explore | test
    trigger = Column(String(20), default="manual")  # manual | scheduled | monitor
    status = Column(String(20), default="queued")  # queued|running|done|failed
    step_log = Column(Text, default="[]")  # JSON list of strings
    summary = Column(Text, default="{}")  # JSON
    started_at = Column(DateTime(timezone=True), default=utcnow)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    project = relationship("Project", back_populates="runs")
    results = relationship("TestResult", back_populates="run", cascade="all, delete-orphan")


class Page(Base):
    __tablename__ = "pages"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    url = Column(String(1000), nullable=False)
    status_code = Column(Integer, default=0)
    title = Column(String(500), default="")
    links = Column(Text, default="[]")
    forms = Column(Text, default="[]")
    buttons = Column(Text, default="[]")
    images = Column(Text, default="[]")
    console_errors = Column(Text, default="[]")
    network_errors = Column(Text, default="[]")
    screenshot = Column(String(500), default="")
    project = relationship("Project", back_populates="pages")


class TestCase(Base):
    __tablename__ = "test_cases"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    kind = Column(String(10), default="ui")  # ui | api
    name = Column(String(500), nullable=False)
    rationale = Column(Text, default="")
    steps = Column(Text, default="{}")  # JSON spec executed by the runner
    enabled = Column(Boolean, default=True)
    source = Column(String(20), default="rules")  # rules | llm
    seeded_bug_id = Column(String(20), default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    project = relationship("Project", back_populates="test_cases")


class TestResult(Base):
    __tablename__ = "test_results"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("runs.id"), nullable=False)
    test_case_id = Column(Integer, ForeignKey("test_cases.id"), nullable=True)
    name = Column(String(500), default="")
    kind = Column(String(10), default="ui")
    status = Column(String(20), default="passed")  # passed|failed|flaky|error
    duration_ms = Column(Integer, default=0)
    detail = Column(Text, default="")
    expected = Column(Text, default="")
    actual = Column(Text, default="")
    screenshot = Column(String(500), default="")
    seeded_bug_id = Column(String(20), default="")
    run = relationship("Run", back_populates="results")


class Bug(Base):
    __tablename__ = "bugs"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    run_id = Column(Integer, nullable=True)
    title = Column(String(500), nullable=False)
    severity = Column(String(20), default="medium")  # critical|high|medium|low
    repro_steps = Column(Text, default="")
    expected = Column(Text, default="")
    actual = Column(Text, default="")
    screenshot = Column(String(500), default="")
    seeded_bug_id = Column(String(20), default="")
    status = Column(String(20), default="open")
    # External tracker link once posted (github | jira); empty until approved+posted
    external_provider = Column(String(20), default="")
    external_id = Column(String(80), default="")
    external_url = Column(String(1000), default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    project = relationship("Project", back_populates="bugs")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, nullable=True)
    run_id = Column(Integer, nullable=True)
    tool = Column(String(80), nullable=False)
    detail = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class ProjectMember(Base):
    """Team sharing: owner invites by email as viewer or editor.

    user_id is linked when the invited email registers/logs in; until then
    the invite is pending (status='invited') and grants access by email match.
    """
    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("project_id", "email"),)
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    email = Column(String(255), nullable=False, index=True)
    role = Column(String(20), default="viewer")  # viewer | editor
    status = Column(String(20), default="invited")  # invited | active
    invited_by = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    project = relationship("Project", back_populates="members")


class Alert(Base):
    """Monitoring alert: new failures vs previous run, recoveries, visual changes."""
    __tablename__ = "alerts"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    run_id = Column(Integer, nullable=True)
    kind = Column(String(30), default="new_failures")
    # new_failures | recovered | regression_ok | run_failed | visual_change
    message = Column(Text, default="")
    detail = Column(Text, default="{}")  # JSON: new/recovered failure names etc.
    acknowledged = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    project = relationship("Project", back_populates="alerts")


class VisualBaseline(Base):
    __tablename__ = "visual_baselines"
    __table_args__ = (UniqueConstraint("project_id", "url"),)
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    url = Column(String(1000), nullable=False)
    screenshot = Column(String(500), default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    project = relationship("Project", back_populates="visual_baselines")


class VisualDiff(Base):
    __tablename__ = "visual_diffs"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    run_id = Column(Integer, nullable=True)
    url = Column(String(1000), nullable=False)
    baseline_screenshot = Column(String(500), default="")
    current_screenshot = Column(String(500), default="")
    diff_ratio = Column(Float, default=0.0)
    changed = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    project = relationship("Project", back_populates="visual_diffs")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema():
    """create_all + add any missing columns to pre-Phase-6 databases.

    SQLite/PostgreSQL compatible enough for additive columns; new tables are
    created by create_all. This keeps an existing local testpilot.db working.
    """
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                col_type = column.type.compile(dialect=engine.dialect)
                conn.execute(text(
                    f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {col_type}'
                ))
