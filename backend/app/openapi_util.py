"""OpenAPI parsing and schema helpers (JSON or YAML specs)."""
import json

import yaml

HTTP_METHODS = ("get", "post", "put", "patch", "delete")


def parse_openapi(text: str) -> dict:
    text = text.strip()
    if not text:
        raise ValueError("Empty OpenAPI document")
    try:
        spec = json.loads(text)
    except json.JSONDecodeError:
        spec = yaml.safe_load(text)
    if not isinstance(spec, dict) or "paths" not in spec:
        raise ValueError("Not an OpenAPI document: missing 'paths'")
    return spec


def operations(spec: dict) -> list[dict]:
    """Flatten spec into [{path, method, operation, parameters, request_schema, responses, secured}]"""
    ops = []
    global_security = spec.get("security")
    for path, item in (spec.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method in HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            params = list(item.get("parameters") or []) + list(op.get("parameters") or [])
            request_schema = None
            body = op.get("requestBody") or {}
            content = (body.get("content") or {}).get("application/json") or {}
            if isinstance(content.get("schema"), dict):
                request_schema = content["schema"]
            ops.append(
                {
                    "path": path,
                    "method": method,
                    "summary": op.get("summary") or f"{method.upper()} {path}",
                    "parameters": params,
                    "request_schema": request_schema,
                    "responses": op.get("responses") or {},
                    "secured": bool(op.get("security", global_security)),
                }
            )
    return ops


def base_url(spec: dict, fallback: str = "") -> str:
    servers = spec.get("servers") or []
    if servers and isinstance(servers[0], dict) and servers[0].get("url"):
        url = servers[0]["url"]
        if url.startswith("http"):
            return url.rstrip("/")
    return fallback.rstrip("/")


def example_value(schema: dict):
    """Build a plausible valid value from a JSON schema fragment."""
    if not isinstance(schema, dict):
        return "test"
    if "example" in schema:
        return schema["example"]
    if "default" in schema:
        return schema["default"]
    if schema.get("enum"):
        return schema["enum"][0]
    t = schema.get("type", "string")
    if t == "object":
        props = schema.get("properties") or {}
        required = schema.get("required") or list(props.keys())
        return {k: example_value(props.get(k, {})) for k in required}
    if t == "array":
        return [example_value(schema.get("items") or {})]
    if t == "integer":
        return 1
    if t == "number":
        return 9.99
    if t == "boolean":
        return True
    fmt = schema.get("format", "")
    if fmt == "email":
        return "testpilot@example.test"
    if fmt in ("date-time",):
        return "2026-01-01T00:00:00Z"
    if fmt == "date":
        return "2026-01-01"
    return "TestPilot sample"


def check_schema(value, schema: dict, path: str = "$") -> list[str]:
    """Minimal JSON-schema check: types, required keys, nested objects/arrays.
    Returns a list of human-readable violations (empty = valid)."""
    errors: list[str] = []
    if not isinstance(schema, dict) or not schema:
        return errors
    t = schema.get("type")
    if t == "object":
        if not isinstance(value, dict):
            return [f"{path}: expected object, got {type(value).__name__}"]
        for key in schema.get("required") or []:
            if key not in value:
                errors.append(f"{path}.{key}: required property missing")
        for key, sub in (schema.get("properties") or {}).items():
            if key in value:
                errors.extend(check_schema(value[key], sub, f"{path}.{key}"))
    elif t == "array":
        if not isinstance(value, list):
            return [f"{path}: expected array, got {type(value).__name__}"]
        item_schema = schema.get("items") or {}
        for i, item in enumerate(value[:20]):
            errors.extend(check_schema(item, item_schema, f"{path}[{i}]"))
    elif t == "string":
        if not isinstance(value, str):
            errors.append(f"{path}: expected string, got {type(value).__name__} ({value!r})")
    elif t == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(f"{path}: expected integer, got {type(value).__name__} ({value!r})")
    elif t == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            errors.append(f"{path}: expected number, got {type(value).__name__} ({value!r})")
    elif t == "boolean":
        if not isinstance(value, bool):
            errors.append(f"{path}: expected boolean, got {type(value).__name__} ({value!r})")
    return errors


def success_status(responses: dict) -> int | None:
    codes = sorted(int(c) for c in responses.keys() if str(c).isdigit() and 200 <= int(c) < 300)
    return codes[0] if codes else None


def response_schema(responses: dict, status: int) -> dict | None:
    entry = responses.get(str(status)) or responses.get(status) or {}
    content = (entry.get("content") or {}).get("application/json") or {}
    schema = content.get("schema")
    return schema if isinstance(schema, dict) else None
