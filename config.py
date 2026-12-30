import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.getenv("DB_PATH", str(DATA_DIR / "caption_studio.db")))

# AI Provider configuration: "auto", "gemini", "openai", or "mock"
AI_PROVIDER = os.getenv("AI_PROVIDER", "auto").strip().lower()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()

# Google Sheets configuration (primary source of truth: Sheet1)
SHEET_NAME = os.getenv("SHEET_NAME", "ContentCalendar").strip()
SCHEDULER_TAB = os.getenv("SCHEDULER_TAB", "Sheet1").strip()
HEADER_ROW = int(os.getenv("SHEET_HEADER_ROW", "1"))
GOOGLE_CREDS_FILE = os.getenv("GOOGLE_CREDS_FILE", "credentials.json").strip()
GOOGLE_APPLICATION_CREDENTIALS = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
GOOGLE_CREDS_JSON = os.getenv("GOOGLE_CREDS_JSON", "").strip()

# Public base URL (e.g., https://your-app.onrender.com) for automatic OAuth callback
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")

# YouTube Data API v3 OAuth and upload defaults
YOUTUBE_CLIENT_ID = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
YOUTUBE_CLIENT_SECRET = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
YOUTUBE_REFRESH_TOKEN = os.getenv("YOUTUBE_REFRESH_TOKEN", "").strip()
YOUTUBE_REDIRECT_URI = os.getenv("YOUTUBE_REDIRECT_URI", "").strip().rstrip("/")
if not YOUTUBE_REDIRECT_URI and PUBLIC_BASE_URL:
    YOUTUBE_REDIRECT_URI = f"{PUBLIC_BASE_URL}/api/youtube/callback"
YOUTUBE_DEFAULT_CATEGORY_ID = os.getenv("YOUTUBE_DEFAULT_CATEGORY_ID", "22").strip()
YOUTUBE_DEFAULT_PRIVACY = os.getenv("YOUTUBE_DEFAULT_PRIVACY", "unlisted").strip().lower()

# TikTok Sandbox / Content Posting API v2
TT_CLIENT_KEY = os.getenv("TT_CLIENT_KEY", "").strip()
TT_CLIENT_SECRET = os.getenv("TT_CLIENT_SECRET", "").strip()
TT_REDIRECT_URI = os.getenv("TT_REDIRECT_URI", "").strip()
TT_ACCESS_TOKEN = os.getenv("TT_ACCESS_TOKEN", "").strip()
TT_REFRESH_TOKEN = os.getenv("TT_REFRESH_TOKEN", "").strip()
TT_PRIVACY_LEVEL = os.getenv("TT_PRIVACY_LEVEL", "SELF_ONLY").strip()

# Facebook Pages and Threads publishing credentials
FB_PAGE_ID = os.getenv("FB_PAGE_ID", "").strip()
FB_PAGE_ACCESS_TOKEN = os.getenv("FB_PAGE_ACCESS_TOKEN", "").strip()
FB_GRAPH_VERSION = os.getenv("FB_GRAPH_VERSION", "v27.0").strip()
THREADS_USER_ID = os.getenv("THREADS_USER_ID", "").strip()
THREADS_ACCESS_TOKEN = os.getenv("THREADS_ACCESS_TOKEN", "").strip()

# Instagram Graph API credentials
INSTAGRAM_ACCOUNT_ID = os.getenv("INSTAGRAM_ACCOUNT_ID", "").strip()
INSTAGRAM_ACCESS_TOKEN = os.getenv("INSTAGRAM_ACCESS_TOKEN", "").strip()
INSTAGRAM_GRAPH_API_BASE_URL = os.getenv(
    "INSTAGRAM_GRAPH_API_BASE_URL",
    f"https://graph.facebook.com/{FB_GRAPH_VERSION}",
).strip().rstrip("/")

# Instagram (instagrapi session.json — falls back to sibling multiBot/session.json)
IG_SESSION_FILE = os.getenv("IG_SESSION_FILE", "").strip()
IG_SESSION_JSON = os.getenv("IG_SESSION_JSON", "").strip()
DEFAULT_IG_SESSIONS = [
    BASE_DIR / "session.json",
    BASE_DIR.parent / "multiBot" / "session.json",
    BASE_DIR.parent / "InstagramBot" / "session.json",
]

# Default platforms matching multiBot adapters
SUPPORTED_PLATFORMS = [
    ("instagram", "Instagram", 2200),
    ("facebook", "Facebook", 63206),
    ("tiktok", "TikTok", 2200),
    ("twitter", "Twitter / X", 280),
    ("linkedin", "LinkedIn", 3000),
    ("pinterest", "Pinterest", 500),
    ("threads", "Threads", 500),
    ("snapchat", "Snapchat", 250),
    ("youtube", "YouTube", 5000),
]


def resolve_active_provider() -> str:
    """Resolve which AI provider will actually execute based on config and keys."""
    if AI_PROVIDER == "mock":
        return "mock"
    if AI_PROVIDER == "gemini":
        return "gemini" if GEMINI_API_KEY else "mock"
    if AI_PROVIDER == "openai":
        return "openai" if OPENAI_API_KEY else "mock"
    # auto
    if GEMINI_API_KEY:
        return "gemini"
    if OPENAI_API_KEY:
        return "openai"
    return "mock"
