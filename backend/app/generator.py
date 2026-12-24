"""Plan step: generate test cases from the explored app map + OpenAPI spec.

Rule-based generators are the dependable core; optional LLM suggestions are
added disabled-by-default for human review. Every case carries the exact
step spec the runner executes — no case is a stub.
"""
from urllib.parse import urlparse

from . import llm
from .step_schema import validate_step_spec
from .openapi_util import base_url, example_value, operations, response_schema, success_status

DESTRUCTIVE_WORDS = ("delete", "remove", "pay", "checkout", "purchase", "destroy")


def _seeded_for_ui(url: str, check: str) -> str:
    if "/sample-app/missing-page" in url:
        return "B1"
    if check == "console" and url.rstrip("/").endswith("/sample-app"):
        return "B2"
    if check == "form" and "/sample-app/signup" in url:
        return "B3"
    if check == "alt" and "/sample-app/products" in url:
        return "B7"
    return ""


def _seeded_for_api(method: str, path: str, check: str) -> str:
    if check == "not_found" and path.startswith("/sample-api/orders"):
        return "B4"
    if check == "happy" and method == "get" and path == "/sample-api/products":
        return "B5"
    if check == "no_auth" and path == "/sample-api/admin/users":
        return "B6"
    return ""


def generate_ui_cases(pages: list[dict]) -> list[dict]:
    cases: list[dict] = []
    checked_links: set[str] = set()
    for page in pages:
        url = page["url"]
        cases.append(
            {
                "kind": "ui",
                "name": f"Page loads without errors: {url}",
                "rationale": "Page should return <400 and log no console errors.",
                "steps": {"type": "page_load", "url": url, "check_console": True},
                "source": "rules",
                "seeded_bug_id": _seeded_for_ui(url, "console"),
            }
        )
        for link in page.get("links", []):
            if link["url"] in checked_links:
                continue
            checked_links.add(link["url"])
            cases.append(
                {
                    "kind": "ui",
                    "name": f"Link is not broken: {link['url']}",
                    "rationale": f"Linked from {url}; target should not return 404/500.",
                    "steps": {"type": "link_check", "url": link["url"], "from_page": url},
                    "source": "rules",
                    "seeded_bug_id": _seeded_for_ui(link["url"], "link"),
                }
            )
        for form in page.get("forms", []):
            email_fields = [f for f in form["fields"] if "email" in f["name"].lower()]
            if not email_fields:
                continue
            submit = {}
            for f in form["fields"]:
                if "email" in f["name"].lower():
                    submit[f["name"]] = "not-an-email"
                elif f["type"] == "password":
                    submit[f["name"]] = "TestPilot123!"
                else:
                    submit[f["name"]] = "TestPilot"
            cases.append(
                {
                    "kind": "ui",
                    "name": f"Form rejects invalid email: {form['action']}",
                    "rationale": "Submitting an invalid email must show a validation error, "
                    "not create an account/record.",
                    "steps": {
                        "type": "form_validation",
                        "page_url": url,
                        "action": form["action"],
                        "method": form["method"],
                        "submit": submit,
                    },
                    "source": "rules",
                    "seeded_bug_id": _seeded_for_ui(form["action"], "form"),
                }
            )
        images = page.get("images", [])
        if images:
            cases.append(
                {
                    "kind": "ui",
                    "name": f"Images have alt text: {url}",
                    "rationale": "Every image needs alt text for accessibility/screen readers.",
                    "steps": {"type": "image_alt", "url": url, "images": images},
                    "source": "rules",
                    "seeded_bug_id": _seeded_for_ui(url, "alt"),
                }
            )
    return cases


def _fill_path(path: str, params: list[dict], value_override=None) -> str:
    filled = path
    for p in params:
        if p.get("in") == "path":
            value = value_override if value_override is not None else example_value(p.get("schema") or {})
            filled = filled.replace("{" + p["name"] + "}", str(value))
    return filled


def generate_api_cases(spec: dict, fallback_base: str) -> list[dict]:
    cases: list[dict] = []
    base = base_url(spec, fallback_base)
    for op in operations(spec):
        method, path = op["method"], op["path"]
        url = base + _fill_path(path, op["parameters"])
        ok = success_status(op["responses"]) or 200
        body = example_value(op["request_schema"]) if op["request_schema"] else None

        cases.append(
            {
                "kind": "api",
                "name": f"API {method.upper()} {path} — happy path",
                "rationale": f"Valid request should return {ok} and match the documented schema.",
                "steps": {
                    "type": "api", "method": method, "url": url, "json": body,
                    "use_auth": op["secured"], "expect_status": [ok],
                    "response_schema": response_schema(op["responses"], ok),
                    "max_latency_ms": 3000,
                },
                "source": "rules",
                "seeded_bug_id": _seeded_for_api(method, path, "happy"),
            }
        )

        # Not-found for path-parameter operations that document a 404
        if any(p.get("in") == "path" for p in op["parameters"]) and "404" in op["responses"]:
            cases.append(
                {
                    "kind": "api",
                    "name": f"API {method.upper()} {path} — unknown id returns 404",
                    "rationale": "Requesting a non-existent resource must return 404, not 500.",
                    "steps": {
                        "type": "api", "method": method,
                        "url": base + _fill_path(path, op["parameters"], 999999),
                        "json": None, "use_auth": op["secured"],
                        "expect_status": [404], "response_schema": None, "max_latency_ms": 3000,
                    },
                    "source": "rules",
                    "seeded_bug_id": _seeded_for_api(method, path, "not_found"),
                }
            )

        schema = op["request_schema"] or {}
        required = schema.get("required") or []
        if required and isinstance(body, dict):
            missing = dict(body)
            missing.pop(required[0], None)
            cases.append(
                {
                    "kind": "api",
                    "name": f"API {method.upper()} {path} — missing '{required[0]}' rejected",
                    "rationale": "Omitting a required field must return a 4xx validation error.",
                    "steps": {
                        "type": "api", "method": method, "url": url, "json": missing,
                        "use_auth": op["secured"], "expect_status": [400, 401, 403, 422],
                        "response_schema": None, "max_latency_ms": 3000,
                    },
                    "source": "rules", "seeded_bug_id": "",
                }
            )
            props = schema.get("properties") or {}
            numeric = [k for k in required if (props.get(k) or {}).get("type") in ("number", "integer")]
            if numeric:
                bad = dict(body)
                bad[numeric[0]] = "not-a-number"
                cases.append(
                    {
                        "kind": "api",
                        "name": f"API {method.upper()} {path} — invalid type for '{numeric[0]}' rejected",
                        "rationale": "Sending a string where a number is required must return 4xx.",
                        "steps": {
                            "type": "api", "method": method, "url": url, "json": bad,
                            "use_auth": op["secured"], "expect_status": [400, 401, 403, 422],
                            "response_schema": None, "max_latency_ms": 3000,
                        },
                        "source": "rules", "seeded_bug_id": "",
                    }
                )

        if op["secured"]:
            cases.append(
                {
                    "kind": "api",
                    "name": f"API {method.upper()} {path} — no auth token rejected",
                    "rationale": "Endpoint is documented as secured; unauthenticated calls must get 401/403.",
                    "steps": {
                        "type": "api", "method": method, "url": url, "json": body,
                        "use_auth": False, "expect_status": [401, 403],
                        "response_schema": None, "max_latency_ms": 3000,
                    },
                    "source": "rules",
                    "seeded_bug_id": _seeded_for_api(method, path, "no_auth"),
                }
            )

        wrong = "delete" if method != "delete" else "patch"
        if not any(w in path.lower() for w in DESTRUCTIVE_WORDS):
            cases.append(
                {
                    "kind": "api",
                    "name": f"API {wrong.upper()} {path} — wrong method rejected",
                    "rationale": "Undocumented methods must return 404/405, not succeed.",
                    "steps": {
                        "type": "api", "method": wrong, "url": url, "json": None,
                        "use_auth": op["secured"], "expect_status": [404, 405],
                        "response_schema": None, "max_latency_ms": 3000,
                    },
                    "source": "rules", "seeded_bug_id": "",
                }
            )
    return cases


def generate_all(pages: list[dict], spec: dict | None, target_url: str, max_tests: int):
    """Returns (cases, llm_stats).

    llm_stats = {"proposed": n, "valid": n, "validity_rate": float|None}
    measuring how many LLM proposals passed step-schema validation.
    Valid LLM cases are executable but start disabled (human approval).
    Invalid proposals are dropped and counted — never stored or run.
    """
    cases = generate_ui_cases(pages)
    origin = ""
    if target_url:
        p = urlparse(target_url)
        origin = f"{p.scheme}://{p.netloc}"
    if spec:
        cases += generate_api_cases(spec, origin)
    app_map = {
        "pages": [
            {
                "url": p["url"], "title": p["title"], "forms": p["forms"],
                "links": [link["url"] for link in p.get("links", [])],
                "images": p.get("images", []),
            }
            for p in pages
        ],
        "api_base": base_url(spec, origin) if spec else "",
        "api": [f"{o['method'].upper()} {o['path']}" for o in operations(spec)] if spec else [],
    }
    allowed_hosts = {urlparse(p["url"]).netloc for p in pages if p.get("url")}
    if app_map["api_base"]:
        allowed_hosts.add(urlparse(app_map["api_base"]).netloc)
    if origin:
        allowed_hosts.add(urlparse(origin).netloc)

    proposals = llm.suggest_cases(app_map)
    valid = 0
    for proposal in proposals:
        kind = proposal.get("kind", "ui")
        steps = proposal.get("steps")
        ok, _errors = validate_step_spec(kind, steps, allowed_hosts)
        if not ok:
            continue
        valid += 1
        cases.append(
            {
                "kind": kind,
                "name": f"[LLM] {proposal['name']}",
                "rationale": proposal["rationale"]
                + " (LLM-proposed executable steps, validated; approve to enable.)",
                "steps": steps,
                "source": "llm",
                "seeded_bug_id": "",
                "enabled": False,
            }
        )
    stats = {
        "proposed": len(proposals),
        "valid": valid,
        "validity_rate": round(valid / len(proposals), 3) if proposals else None,
    }
    return cases[:max_tests], stats
