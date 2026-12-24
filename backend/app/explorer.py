"""Observe step: explore a target site.

Primary path: Playwright (real browser — console errors, screenshots).
Fallback path: httpx + BeautifulSoup DOM exploration, used automatically
when no Playwright browser is installed. The fallback still inventories
pages/links/forms/buttons/images, checks broken links, and flags inline
scripts that throw or log console errors.
"""
import os
import asyncio
import sys
import time
from urllib.parse import urldefrag, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from .config import SCREENSHOT_DIR, USE_PLAYWRIGHT
from .ssrf import same_domain, validate_url

USER_AGENT = "TestPilotAI/1.0 (+qa-testing-agent)"


def _inventory(html: str, page_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    links, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = urldefrag(urljoin(page_url, a["href"]))[0]
        if href.startswith(("http://", "https://")) and href not in seen:
            seen.add(href)
            links.append({"url": href, "text": a.get_text(strip=True)[:80]})
    forms = []
    for form in soup.find_all("form"):
        fields = [
            {
                "name": inp.get("name", ""),
                "type": inp.get("type", "text"),
                "required": inp.has_attr("required"),
            }
            for inp in form.find_all(["input", "textarea", "select"])
            if inp.get("name")
        ]
        forms.append(
            {
                "action": urljoin(page_url, form.get("action") or page_url),
                "method": (form.get("method") or "get").lower(),
                "fields": fields,
            }
        )
    buttons = [
        {"text": b.get_text(strip=True)[:60], "type": b.get("type", "submit")}
        for b in soup.find_all("button")
    ]
    images = [
        {"src": urljoin(page_url, img.get("src", "")), "alt": img.get("alt")}
        for img in soup.find_all("img")
    ]
    console_errors = []
    for script in soup.find_all("script"):
        code = script.get_text()
        if "throw new Error" in code or "console.error" in code:
            snippet = code.strip().splitlines()[0][:160] if code.strip() else ""
            console_errors.append(f"Inline script error detected: {snippet}")
    title = soup.title.get_text(strip=True) if soup.title else ""
    return {
        "title": title,
        "links": links,
        "forms": forms,
        "buttons": buttons,
        "images": images,
        "console_errors": console_errors,
    }


def fetch(client: httpx.Client, url: str) -> httpx.Response:
    """GET with manual redirect handling; every hop is SSRF-validated."""
    current = url
    for _ in range(4):
        validate_url(current)
        resp = client.get(current, follow_redirects=False)
        if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
            current = urljoin(current, resp.headers["location"])
            continue
        return resp
    return resp


def explore_http(root_url: str, max_pages: int, log, audit) -> list[dict]:
    pages: list[dict] = []
    queue = [root_url]
    visited: set[str] = set()
    with httpx.Client(timeout=15, headers={"User-Agent": USER_AGENT}, trust_env=False) as client:
        while queue and len(pages) < max_pages:
            url = queue.pop(0)
            if url in visited:
                continue
            visited.add(url)
            audit("crawl_page", url)
            try:
                resp = fetch(client, url)
            except Exception as exc:  # network error is a finding, not a crash
                pages.append(
                    {
                        "url": url, "status_code": 0, "title": "", "links": [], "forms": [],
                        "buttons": [], "images": [], "console_errors": [],
                        "network_errors": [f"{type(exc).__name__}: {exc}"], "screenshot": "",
                    }
                )
                log(f"✗ {url} — network error: {exc}")
                continue
            inv = _inventory(resp.text, url) if "html" in resp.headers.get("content-type", "") else {
                "title": "", "links": [], "forms": [], "buttons": [], "images": [], "console_errors": []
            }
            page = {
                "url": url, "status_code": resp.status_code, "screenshot": "",
                "network_errors": [], **inv,
            }
            pages.append(page)
            log(f"✓ Explored {url} → {resp.status_code} "
                f"({len(inv['links'])} links, {len(inv['forms'])} forms, {len(inv['buttons'])} buttons)")
            for link in inv["links"]:
                if same_domain(link["url"], root_url) and link["url"] not in visited:
                    queue.append(link["url"])
            time.sleep(0.05)  # polite rate limit
    return pages


def explore_playwright(root_url: str, max_pages: int, run_id: int, log, audit) -> list[dict]:
    from playwright.sync_api import sync_playwright

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    pages: list[dict] = []
    queue = [root_url]
    visited: set[str] = set()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(user_agent=USER_AGENT)
        while queue and len(pages) < max_pages:
            url = queue.pop(0)
            if url in visited:
                continue
            visited.add(url)
            validate_url(url)
            audit("crawl_page", url)
            page = context.new_page()
            console_errors: list[str] = []
            network_errors: list[str] = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))
            page.on(
                "response",
                lambda r: network_errors.append(f"{r.status} {r.url}") if r.status >= 400 else None,
            )
            try:
                resp = page.goto(url, wait_until="load", timeout=20000)
                status = resp.status if resp else 0
                html = page.content()
            except Exception as exc:
                pages.append(
                    {
                        "url": url, "status_code": 0, "title": "", "links": [], "forms": [],
                        "buttons": [], "images": [], "console_errors": console_errors,
                        "network_errors": [str(exc)], "screenshot": "",
                    }
                )
                log(f"✗ {url} — browser error: {exc}")
                page.close()
                continue
            shot = os.path.join(SCREENSHOT_DIR, f"run{run_id}_page{len(pages)}.png")
            try:
                page.screenshot(path=shot)
                audit("screenshot", shot)
            except Exception:
                shot = ""
            inv = _inventory(html, url)
            inv["console_errors"] = console_errors or inv["console_errors"]
            pages.append(
                {
                    "url": url, "status_code": status, "screenshot": shot,
                    "network_errors": network_errors, **inv,
                }
            )
            log(f"✓ Explored {url} → {status} "
                f"({len(inv['links'])} links, {len(inv['forms'])} forms, {len(inv['buttons'])} buttons)")
            for link in inv["links"]:
                if same_domain(link["url"], root_url) and link["url"] not in visited:
                    queue.append(link["url"])
            page.close()
            time.sleep(0.05)
        browser.close()
    return pages


def explore(root_url: str, max_pages: int, run_id: int, log, audit) -> tuple[list[dict], str]:
    """Returns (pages, mode) where mode is 'playwright' or 'http'."""
    validate_url(root_url)
    if USE_PLAYWRIGHT != "off":
        try:
            pages = explore_playwright(root_url, max_pages, run_id, log, audit)
            return pages, "playwright"
        except Exception as exc:
            log(f"Playwright unavailable ({type(exc).__name__}); using HTTP/DOM explorer fallback.")
            audit("explorer_fallback", str(exc)[:300])
    return explore_http(root_url, max_pages, log, audit), "http"
