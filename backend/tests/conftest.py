import os
import threading
import time

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/testpilot-test.db")
os.environ.setdefault("SCREENSHOT_DIR", "/tmp/testpilot-test-screenshots")
os.environ.setdefault("TESTPILOT_SCHEDULER", "off")  # tests drive the scheduler manually
if os.path.exists("/tmp/testpilot-test.db"):
    os.remove("/tmp/testpilot-test.db")

import httpx
import pytest
import uvicorn

from app.main import app

BASE = "http://127.0.0.1:8765"


@pytest.fixture(scope="session", autouse=True)
def server():
    config = uvicorn.Config(app, host="127.0.0.1", port=8765, log_level="warning")
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        try:
            if httpx.get(f"{BASE}/health", timeout=2, trust_env=False).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    yield BASE
    srv.should_exit = True


@pytest.fixture(scope="session")
def client(server):
    with httpx.Client(base_url=server, timeout=30, trust_env=False) as c:
        yield c


@pytest.fixture(scope="session")
def auth_headers(client):
    resp = client.post(
        "/api/auth/login",
        json={"email": "demo@testpilot.test", "password": "Password123"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def wait_for_run(client, headers, project_id, kind, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        detail = client.get(f"/api/projects/{project_id}", headers=headers).json()
        runs = [r for r in detail["runs"] if r["kind"] == kind]
        if runs and runs[0]["status"] in ("done", "failed"):
            return detail, runs[0]
        time.sleep(0.5)
    raise AssertionError(f"{kind} run did not finish within {timeout}s")
