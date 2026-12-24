"""Executable step-spec schema shared by the runner and LLM generation.

LLM-proposed cases must validate against this schema before they are stored
(still disabled until a human approves). Validation enforces:
- known step type with required fields of the right shape
- URLs pass the SSRF guard and stay on an allowed host (the explored site /
  API base), so the LLM cannot point tests at arbitrary targets
- no destructive actions (DELETE, delete/pay/checkout paths or form actions)
"""
from urllib.parse import urlparse

from .ssrf import UnsafeURLError, validate_url

DESTRUCTIVE_WORDS = ("delete", "remove", "pay", "checkout", "purchase", "destroy")
UI_TYPES = {"page_load", "link_check", "form_validation", "image_alt"}
API_METHODS = {"get", "post", "put", "patch", "head", "options"}  # no delete


def _check_url(url, allowed_hosts, errors, field="url"):
    if not isinstance(url, str) or not url:
        errors.append(f"{field} must be a non-empty string")
        return
    try:
        validate_url(url)
    except UnsafeURLError as exc:
        errors.append(f"{field} blocked by SSRF guard: {exc}")
        return
    host = urlparse(url).netloc
    if allowed_hosts and host not in allowed_hosts:
        errors.append(f"{field} host {host} is not in the explored app/API hosts")
    if any(w in urlparse(url).path.lower() for w in DESTRUCTIVE_WORDS):
        errors.append(f"{field} looks destructive: {url}")


def validate_step_spec(kind: str, steps, allowed_hosts: set[str] | None = None):
    """Return (valid: bool, errors: list[str])."""
    errors: list[str] = []
    if kind not in ("ui", "api"):
        return False, [f"kind must be 'ui' or 'api', got {kind!r}"]
    if not isinstance(steps, dict):
        return False, ["steps must be an object"]
    step_type = steps.get("type")

    if kind == "api":
        if step_type != "api":
            errors.append("api cases must have steps.type == 'api'")
        method = str(steps.get("method", "")).lower()
        if method not in API_METHODS:
            errors.append(f"method must be one of {sorted(API_METHODS)} (delete is blocked)")
        _check_url(steps.get("url"), allowed_hosts, errors)
        expect = steps.get("expect_status")
        if (
            not isinstance(expect, list)
            or not expect
            or not all(isinstance(s, int) and 100 <= s <= 599 for s in expect)
        ):
            errors.append("expect_status must be a non-empty list of HTTP status ints")
        if "json" in steps and steps["json"] is not None and not isinstance(
            steps["json"], (dict, list)
        ):
            errors.append("json body must be an object, array, or null")
        if "use_auth" in steps and not isinstance(steps["use_auth"], bool):
            errors.append("use_auth must be a boolean")
        latency = steps.get("max_latency_ms", 3000)
        if not isinstance(latency, (int, float)) or not (100 <= latency <= 30000):
            errors.append("max_latency_ms must be between 100 and 30000")
        return (not errors), errors

    # UI cases
    if step_type not in UI_TYPES:
        errors.append(f"ui steps.type must be one of {sorted(UI_TYPES)}")
        return False, errors
    if step_type in ("page_load", "link_check"):
        _check_url(steps.get("url"), allowed_hosts, errors)
        if "check_console" in steps and not isinstance(steps["check_console"], bool):
            errors.append("check_console must be a boolean")
    elif step_type == "image_alt":
        _check_url(steps.get("url"), allowed_hosts, errors)
        images = steps.get("images")
        if not isinstance(images, list) or not all(
            isinstance(i, dict) and isinstance(i.get("src"), str) for i in images
        ):
            errors.append("images must be a list of {src, alt} objects")
    elif step_type == "form_validation":
        _check_url(steps.get("page_url"), allowed_hosts, errors, "page_url")
        _check_url(steps.get("action"), allowed_hosts, errors, "action")
        if str(steps.get("method", "")).lower() not in ("get", "post"):
            errors.append("form method must be get or post")
        submit = steps.get("submit")
        if not isinstance(submit, dict) or not submit or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in submit.items()
        ):
            errors.append("submit must be a non-empty object of string field values")
    return (not errors), errors
