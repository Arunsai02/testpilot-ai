"""Optional LLM test-case generation. Mock mode (no key) = rules only.

When OPENAI_API_KEY or GEMINI_API_KEY is set, the LLM proposes *executable*
step specs (not just names). Every proposal is validated against
app.step_schema before storage and starts disabled until a human approves.
Any provider failure falls back to rules — the demo never depends on a key.
"""
import json

import httpx

from .config import GEMINI_API_KEY, OPENAI_API_KEY

PROMPT = """You are a QA engineer. Given this web app map (pages, links, forms) and API
operations, propose up to 6 additional executable test cases a human QA would run.
Use ONLY URLs/hosts that appear in the app map. Never propose destructive actions
(delete, pay, checkout).

Reply with ONLY a JSON array. Each item:
{"name": "...", "rationale": "...", "kind": "ui"|"api", "steps": {...}}

steps schemas:
- UI page load: {"type":"page_load","url":"<page url>","check_console":true}
- UI link check: {"type":"link_check","url":"<link url>"}
- UI image alt: {"type":"image_alt","url":"<page url>","images":[{"src":"...","alt":null}]}
- UI form validation: {"type":"form_validation","page_url":"...","action":"...",
  "method":"post","submit":{"email":"not-an-email"}}
- API: {"type":"api","method":"get","url":"<full api url>","json":null,
  "use_auth":false,"expect_status":[200],"response_schema":null,"max_latency_ms":3000}

App map:
{app_map}"""


def llm_mode() -> str:
    if OPENAI_API_KEY:
        return "openai"
    if GEMINI_API_KEY:
        return "gemini"
    return "mock"


def _call_llm(prompt: str) -> str:
    if llm_mode() == "openai":
        resp = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
            json={
                "model": "gpt-4o-mini",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
            },
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]
    resp = httpx.post(
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-1.5-flash:generateContent?key={GEMINI_API_KEY}",
        json={"contents": [{"parts": [{"text": prompt}]}]},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["candidates"][0]["content"]["parts"][0]["text"]


def suggest_cases(app_map: dict) -> list[dict]:
    """Raw LLM proposals (unvalidated). [] in mock mode or on any failure."""
    if llm_mode() == "mock":
        return []
    prompt = PROMPT.format(app_map=json.dumps(app_map)[:6000])
    try:
        text = _call_llm(prompt)
        start, end = text.find("["), text.rfind("]")
        items = json.loads(text[start : end + 1])
        proposals = []
        for item in items:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            proposals.append(
                {
                    "name": str(item["name"])[:200],
                    "rationale": str(item.get("rationale", ""))[:500],
                    "kind": item.get("kind", "ui"),
                    "steps": item.get("steps"),
                }
            )
        return proposals[:6]
    except Exception:
        return []
