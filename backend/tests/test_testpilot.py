import pytest

from app.generator import generate_api_cases
from app.openapi_util import check_schema, parse_openapi
from app.ssrf import UnsafeURLError, validate_url
from tests.conftest import wait_for_run


# ---------- unit: SSRF ----------
@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/admin",
        "http://192.168.1.1/",
        "http://127.0.0.1:8000/api/projects",
        "http://[::1]/",
        "file:///etc/passwd",
        "http://metadata.google.internal/",
    ],
)
def test_ssrf_blocks_private_and_metadata(url):
    with pytest.raises(UnsafeURLError):
        validate_url(url)


def test_ssrf_allows_sample_app_on_localhost():
    assert validate_url("http://127.0.0.1:8000/sample-app/")
    assert validate_url("http://localhost:8000/sample-api/products")


def test_ssrf_allows_public_ip():
    assert validate_url("http://93.184.216.34/")


# ---------- unit: OpenAPI + schema ----------
SPEC = {
    "openapi": "3.0.0",
    "info": {"title": "T", "version": "1"},
    "servers": [{"url": "http://127.0.0.1:8765"}],
    "paths": {
        "/sample-api/products": {
            "get": {"responses": {"200": {"description": "ok"}}},
            "post": {
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["name", "price"],
                                "properties": {
                                    "name": {"type": "string"},
                                    "price": {"type": "number"},
                                },
                            }
                        }
                    }
                },
                "responses": {"201": {"description": "created"}},
            },
        },
        "/sample-api/admin/users": {
            "get": {"security": [{"bearerAuth": []}], "responses": {"200": {"description": "ok"}}}
        },
    },
}


def test_openapi_parse_and_generate():
    spec = parse_openapi(__import__("json").dumps(SPEC))
    cases = generate_api_cases(spec, "")
    names = [c["name"] for c in cases]
    assert any("happy path" in n for n in names)
    assert any("missing 'name'" in n for n in names)
    assert any("invalid type for 'price'" in n for n in names)
    assert any("no auth token" in n for n in names)
    assert any("wrong method" in n for n in names)


def test_schema_check_catches_string_price():
    schema = {
        "type": "object",
        "required": ["products"],
        "properties": {
            "products": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"price": {"type": "number"}},
                },
            }
        },
    }
    errors = check_schema({"products": [{"price": "1999"}]}, schema)
    assert errors and "expected number" in errors[0]
    assert check_schema({"products": [{"price": 1999}]}, schema) == []


# ---------- API: auth + safety ----------
def test_health_and_demo_login(client, auth_headers):
    assert client.get("/health").json()["status"] == "ok"
    me = client.get("/api/auth/me", headers=auth_headers)
    assert me.json()["email"] == "demo@testpilot.test"


def test_project_requires_permission_and_safe_url(client, auth_headers):
    resp = client.post(
        "/api/projects",
        headers=auth_headers,
        json={"name": "x", "target_url": "http://example.com", "permission_confirmed": False},
    )
    assert resp.status_code == 422
    resp = client.post(
        "/api/projects",
        headers=auth_headers,
        json={
            "name": "x",
            "target_url": "http://169.254.169.254/",
            "permission_confirmed": True,
        },
    )
    assert resp.status_code == 422


def test_auth_header_is_masked(client, auth_headers):
    resp = client.post(
        "/api/projects",
        headers=auth_headers,
        json={
            "name": "masked",
            "target_url": "http://127.0.0.1:8765/sample-app/",
            "permission_confirmed": True,
            "auth_header_name": "Authorization",
            "auth_header_value": "Bearer super-secret-token-42",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "super-secret" not in str(body)
    assert body["auth_header_masked"].endswith("42")
    client.delete(f"/api/projects/{body['id']}", headers=auth_headers)


# ---------- end-to-end on the bundled sample app ----------
def test_full_sample_flow(client, auth_headers):
    project = client.post("/api/projects/sample", headers=auth_headers).json()
    pid = project["id"]
    assert project["is_sample"] is True

    assert client.post(f"/api/projects/{pid}/explore", headers=auth_headers).status_code == 200
    detail, run = wait_for_run(client, auth_headers, pid, "explore")
    assert run["status"] == "done", run
    assert run["summary"]["pages"] >= 3
    assert any(p["status_code"] == 404 for p in detail["pages"])  # broken link page

    gen = client.post(f"/api/projects/{pid}/generate", headers=auth_headers).json()
    assert gen["generated"] >= 15

    detail = client.get(f"/api/projects/{pid}", headers=auth_headers).json()
    kinds = {c["kind"] for c in detail["test_cases"]}
    assert kinds == {"ui", "api"}
    # approval screen: disabling a case works
    case_id = detail["test_cases"][0]["id"]
    patched = client.patch(
        f"/api/projects/{pid}/cases/{case_id}", headers=auth_headers, json={"enabled": False}
    ).json()
    assert patched["enabled"] is False
    client.patch(
        f"/api/projects/{pid}/cases/{case_id}", headers=auth_headers, json={"enabled": True}
    )

    assert client.post(f"/api/projects/{pid}/run", headers=auth_headers).status_code == 200
    detail, run = wait_for_run(client, auth_headers, pid, "test")
    assert run["status"] == "done", run
    assert run["summary"]["failed"] >= 5
    assert run["summary"]["passed"] >= 5

    evaluation = detail["evals"]
    assert evaluation["seeded_total"] == 7
    assert evaluation["detected"] >= 6, evaluation
    assert detail["bugs"], "bugs should be reported"
    assert detail["audit_logs"], "agent tool calls should be audited"

    report = client.get(f"/api/projects/{pid}/export/report.html", headers=auth_headers)
    assert report.status_code == 200 and "TestPilot" in report.text
    issues = client.get(f"/api/projects/{pid}/export/issues.md", headers=auth_headers)
    assert issues.status_code == 200 and "Steps to reproduce" in issues.text
    code = client.get(f"/api/projects/{pid}/export/playwright.py", headers=auth_headers)
    assert code.status_code == 200 and "def test_" in code.text
