import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./testpilot.db")
JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-change-me-in-production")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))
# auto = use Playwright if a browser is installed, else HTTP/DOM fallback
USE_PLAYWRIGHT = os.getenv("TESTPILOT_USE_PLAYWRIGHT", "auto").lower()
SCREENSHOT_DIR = os.getenv("SCREENSHOT_DIR", "./screenshots")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
DEMO_EMAIL = "demo@testpilot.test"
DEMO_PASSWORD = "Password123"
# Frontend origins allowed by CORS (comma-separated for multiple)
FRONTEND_ORIGINS = [
    o.strip()
    for o in os.getenv(
        "FRONTEND_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(",")
    if o.strip()
]
# Scheduled monitoring: background thread on/off + poll interval seconds
SCHEDULER_ENABLED = os.getenv("TESTPILOT_SCHEDULER", "on").lower() != "off"
SCHEDULER_POLL_SECONDS = float(os.getenv("TESTPILOT_SCHEDULER_POLL_SECONDS", "30"))
# Visual regression: fraction of changed pixels that counts as a change
VISUAL_DIFF_THRESHOLD = float(os.getenv("VISUAL_DIFF_THRESHOLD", "0.01"))
# MCP server acts as this user (demo user is seeded on API startup)
MCP_USER_EMAIL = os.getenv("TESTPILOT_MCP_USER_EMAIL", DEMO_EMAIL)
