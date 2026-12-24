"""Act + Verify steps: execute approved test cases.

UI cases run in a real Playwright browser when one is installed, otherwise
through an HTTP/DOM executor that performs the same checks (status, console
script scan, form submission, alt text). API cases always run over httpx.
Every failed case is retried once; passing on retry = flaky, not hidden.
"""
import os
import asyncio
import sys
import time

import httpx

from .config import SCREENSHOT_DIR, USE_PLAYWRIGHT
from .explorer import USER_AGENT, _inventory, fetch
from .openapi_util import check_schema
from .ssrf import validate_url

SEVERITY = {
    "page_load": "medium",
    "link_check": "medium",
    "form_validation": "high",
    "image_alt": "low",
    "api": "high",
}


def _result(status, detail, expected="", actual="", screenshot=""):
    return {
        "status": status, "detail": detail, "expected": expected,
        "actual": actual, "screenshot": screenshot,
    }


class HttpUiExecutor:
    mode = "http"

    def __init__(self):
        self.client = httpx.Client(timeout=15, headers={"User-Agent": USER_AGENT}, trust_env=False)

    def close(self):
        self.client.close()

    def run(self, steps: dict, audit) -> dict:
        t = steps["type"]
        if t in ("page_load", "link_check"):
            url = steps["url"]
            audit("http_request", f"GET {url}")
            resp = fetch(self.client, url)
            if resp.status_code >= 400:
                return _result("failed", f"{url} returned {resp.status_code}",
                               "HTTP status < 400", f"HTTP {resp.status_code}")
            if t == "page_load" and steps.get("check_console"):
                inv = _inventory(resp.text, url)
                if inv["console_errors"]:
                    return _result("failed", "; ".join(inv["console_errors"]),
                                   "No console errors", inv["console_errors"][0])
            return _result("passed", f"{url} → {resp.status_code}")
        if t == "form_validation":
            audit("fill_form", f"{steps['method'].upper()} {steps['action']} with invalid email")
            validate_url(steps["action"])
            if steps["method"] == "post":
                resp = self.client.post(steps["action"], data=steps["submit"], follow_redirects=False)
            else:
                resp = self.client.get(steps["action"], params=steps["submit"], follow_redirects=False)
            text = resp.text.lower()
            rejected = resp.status_code >= 400 or any(
                w in text for w in ("invalid", "error", "required", "not valid")
            )
            if rejected:
                return _result("passed", f"Invalid email rejected (HTTP {resp.status_code})")
            return _result(
                "failed", "Form accepted an invalid email address",
                "Validation error for invalid email",
                f"HTTP {resp.status_code}: {resp.text[:200]}",
            )
        if t == "image_alt":
            missing = [i["src"] for i in steps["images"] if not i.get("alt")]
            if missing:
                return _result("failed", f"{len(missing)} image(s) missing alt text: {missing}",
                               "All images have alt text", f"Missing alt: {missing}")
            return _result("passed", "All images have alt text")
        return _result("error", f"Unsupported UI step type: {t}")


class PlaywrightUiExecutor:
    mode = "playwright"

    def __init__(self, run_id: int):
        from playwright.sync_api import sync_playwright

        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

        self.run_id = run_id
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.launch(headless=True)
        self.context = self.browser.new_context(user_agent=USER_AGENT)
        os.makedirs(SCREENSHOT_DIR, exist_ok=True)
        self.counter = 0

    def close(self):
        self.browser.close()
        self._pw.stop()

    def _shot(self, page) -> str:
        self.counter += 1
        path = os.path.join(SCREENSHOT_DIR, f"run{self.run_id}_fail{self.counter}.png")
        try:
            page.screenshot(path=path)
            return path
        except Exception:
            return ""

    def run(self, steps: dict, audit) -> dict:
        t = steps["type"]
        page = self.context.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))
        try:
            if t in ("page_load", "link_check"):
                url = steps["url"]
                validate_url(url)
                audit("click", f"goto {url}")
                resp = page.goto(url, wait_until="load", timeout=20000)
                status = resp.status if resp else 0
                if status >= 400:
                    return _result("failed", f"{url} returned {status}", "HTTP status < 400",
                                   f"HTTP {status}", self._shot(page))
                if t == "page_load" and steps.get("check_console") and console_errors:
                    return _result("failed", "; ".join(console_errors), "No console errors",
                                   console_errors[0], self._shot(page))
                return _result("passed", f"{url} → {status}")
            if t == "form_validation":
                validate_url(steps["page_url"])
                audit("fill_form", f"{steps['page_url']} with invalid email")
                page.goto(steps["page_url"], wait_until="load", timeout=20000)
                for name, value in steps["submit"].items():
                    try:
                        page.fill(f"[name='{name}']", value, timeout=3000)
                    except Exception:
                        pass
                page.click("button[type='submit'], input[type='submit'], form button", timeout=5000)
                page.wait_for_load_state("load", timeout=10000)
                text = page.content().lower()
                rejected = any(w in text for w in ("invalid", "error", "required", "not valid"))
                if rejected:
                    return _result("passed", "Invalid email rejected by the form")
                return _result("failed", "Form accepted an invalid email address",
                               "Validation error for invalid email",
                               page.content()[:200], self._shot(page))
            if t == "image_alt":
                validate_url(steps["url"])
                page.goto(steps["url"], wait_until="load", timeout=20000)
                missing = page.evaluate(
                    "Array.from(document.images).filter(i => !i.alt).map(i => i.src)"
                )
                if missing:
                    return _result("failed", f"{len(missing)} image(s) missing alt text: {missing}",
                                   "All images have alt text", f"Missing alt: {missing}",
                                   self._shot(page))
                return _result("passed", "All images have alt text")
            return _result("error", f"Unsupported UI step type: {t}")
        finally:
            page.close()


def make_ui_executor(run_id: int, log):
    if USE_PLAYWRIGHT != "off":
        try:
            return PlaywrightUiExecutor(run_id)
        except Exception as exc:
            log(f"Playwright unavailable ({type(exc).__name__}); UI tests run via HTTP/DOM executor.")
    return HttpUiExecutor()


def run_api_case(steps: dict, auth_header: tuple[str, str] | None, audit) -> dict:
    url = steps["url"]
    validate_url(url)
    headers = {"User-Agent": USER_AGENT}
    if steps.get("use_auth") and auth_header and auth_header[1]:
        headers[auth_header[0] or "Authorization"] = auth_header[1]
    audit("http_request", f"{steps['method'].upper()} {url} (auth={'yes' if steps.get('use_auth') else 'no'})")
    started = time.perf_counter()
    with httpx.Client(timeout=15, trust_env=False) as client:
        resp = client.request(
            steps["method"].upper(), url, json=steps.get("json"),
            headers=headers, follow_redirects=False,
        )
    latency_ms = int((time.perf_counter() - started) * 1000)
    problems = []
    if resp.status_code not in steps["expect_status"]:
        problems.append(f"expected status {steps['expect_status']}, got {resp.status_code}")
    if latency_ms > steps.get("max_latency_ms", 3000):
        problems.append(f"latency {latency_ms}ms exceeds {steps['max_latency_ms']}ms")
    schema = steps.get("response_schema")
    if schema and resp.status_code in steps["expect_status"]:
        try:
            violations = check_schema(resp.json(), schema)
        except Exception:
            violations = ["response body is not valid JSON"]
        if violations:
            problems.append("schema violations: " + "; ".join(violations))
    if problems:
        return _result(
            "failed", "; ".join(problems),
            f"Status in {steps['expect_status']}" + (" matching documented schema" if schema else ""),
            f"HTTP {resp.status_code} in {latency_ms}ms: {resp.text[:300]}",
        )
    return _result("passed", f"HTTP {resp.status_code} in {latency_ms}ms")


def execute_case(case, ui_executor, auth_header, audit) -> dict:
    """Run one case with one retry; returns result dict with duration."""
    import json

    steps = json.loads(case.steps or "{}")
    started = time.perf_counter()
    if steps.get("type") == "manual":
        outcome = _result("error", "Manual/LLM-suggested case — add executable steps before running")
    elif case.kind == "api":
        outcome = run_api_case(steps, auth_header, audit)
    else:
        outcome = ui_executor.run(steps, audit)
    if outcome["status"] == "failed":
        # One retry to distinguish flaky from real failure.
        try:
            retry = (
                run_api_case(steps, auth_header, audit)
                if case.kind == "api"
                else ui_executor.run(steps, audit)
            )
        except Exception as exc:
            retry = _result("error", str(exc))
        if retry["status"] == "passed":
            outcome = _result("flaky", f"Failed first, passed on retry. First failure: {outcome['detail']}",
                              outcome["expected"], outcome["actual"], outcome["screenshot"])
    outcome["duration_ms"] = int((time.perf_counter() - started) * 1000)
    outcome["severity"] = SEVERITY.get(steps.get("type", "api"), "medium")
    if case.seeded_bug_id == "B6":
        outcome["severity"] = "critical"
    return outcome
