# multibot-caption-studio

## AI Caption Studio

A FastAPI + SQLite web app that improves existing Google Sheets product information using image analysis and AI **without ever discarding or silently overwriting your original content**.

## Features

- **Primary Source of Truth:** Syncs `Content Title` / `Content_Title`, `Description`, `Hashtags`, and `Caption_Long` from Google Sheets (`ContentCalendar` / `MultiPlatform_Scheduler`, header row `7`).
- **Separate Original vs. AI Versions in SQLite:** Every AI generation and manual edit is saved as its own version in `content_versions`. Original fields are never auto-overwritten.
- **8-Step AI Workflow:** Reads original info → analyzes product image → compares image vs. text → improves title → improves description (preserving confirmed facts) → improves hashtags → generates platform-specific captions (Instagram, Facebook, TikTok, Twitter/X, LinkedIn, Pinterest, Threads, Snapchat, YouTube) → saves separately.
- **Content Enhancement Guardrails:**
  - Strict system prompt rules prevent inventing specs, condition, brand, price, or availability.
  - Automatic post-check (`guardrails.py`) flags dropped original prices/specs and newly invented claims.
  - Conflicting details between original text and the product image are **flagged in a Discrepancy Review Banner** instead of silently changing the facts.
- **3 User Controls in the Studio:**
  1. **Improve Existing Content**
  2. **Generate From Image**
  3. **Generate Everything**
- **Automatic Scheduled Publishing Integration (`sync_helper.py`):** Once you save and approve a version, `multiBot` resolves and publishes the latest approved/edited version automatically with **zero manual approval required at publishing time**.
- **Independent Meta Publishing:** Instagram, Facebook Pages, and Threads are separate destinations. Selecting multiple targets publishes separately through each platform API; Instagram session publishing does not trigger or imply Facebook/Threads publishing.
- **Provider Support:** Supports **Google Gemini** (`GEMINI_API_KEY`) and **OpenAI** (`OPENAI_API_KEY`), with a built-in deterministic **local mock fallback** (including Pillow color/discrepancy analysis) when no API key is set.

## Quick Start

```powershell
# 1. Optional: configure API keys & Google Sheets path
Copy-Item .env.example .env

# 2. Run the app
uvicorn app:app --reload --port 8000
```

Open http://localhost:8000 in your browser. Click **Load Demo** to test 3 sample products immediately (including a spelling-fix listing, a red-vs-blue discrepancy listing, and a blank listing for *Generate From Image*).

To publish directly to Facebook Pages and Threads, configure `FB_PAGE_ID`, `FB_PAGE_ACCESS_TOKEN`, `THREADS_USER_ID`, and `THREADS_ACCESS_TOKEN`. Set `FB_GRAPH_VERSION` to a currently supported Graph API version. Threads photo publishing also requires a public HTTPS image URL; when media is local or in Drive, set `PUBLIC_BASE_URL` to the publicly reachable app URL. Facebook and Threads publishing currently supports one image per post; configure the corresponding API permissions and tokens in Meta's developer tools. The studio has separate **Post to Facebook Page** and **Post to Threads** actions, and the Sheet1 scheduler publishes each platform explicitly listed in `Platforms`.

## YouTube Data API v3

The project-root `credentials.json` is a Google service-account key for Sheets/Drive, not a YouTube OAuth client. Keep it unchanged. In Google Cloud Console, enable **YouTube Data API v3**, create a separate **Web application** OAuth client, and add this exact authorized redirect URI: `https://multibot-caption-studio.onrender.com/api/youtube/callback`.

In Render **Environment**, set `YOUTUBE_CLIENT_ID` and `YOUTUBE_CLIENT_SECRET`, then deploy. Click **Connect YouTube** in the app and authorize the channel. The callback page displays the refresh token once; add it to Render as `YOUTUBE_REFRESH_TOKEN`, save, and redeploy. The defaults are category `22` and privacy `unlisted`. Keep all credentials private and never commit them.

The studio's **Post to YouTube** action converts selected product image(s) to a short MP4 slideshow and uploads it. For Sheet1 automation, add `youtube` to `Platforms`, include a `YouTube` status column, and provide either a `Video_URL` or one or more `Image_URL` values. The scheduler uploads the video directly or creates a slideshow, then records the result and video link. Dry-run with `/api/sheet1/run-due` before publishing. The web service does not poll automatically: call that endpoint from an external scheduler or run `python sheet1_scheduler.py` as a persistent process. Google may restrict uploads from an unverified API project to private visibility until it passes the YouTube API audit.

## Connecting to `multiBot` (Drop-In Sync)

In `../multiBot/main.py`, import `resolve_publish_payload` inside `run_cycle()` right before building `PostPayload`:

```python
import sys
sys.path.append(r"c:\Users\WEB3\Documents\Bluetooth\newAi")
from sync_helper import resolve_publish_payload

resolved = resolve_publish_payload(row)
payload = PostPayload(
    post_id=post_id,
    platform=platform_raw,
    fmt=row.get("Format", ""),
    title=resolved["title"],
    description=resolved["description"],
    hashtags=resolved["hashtags"],
    media_path=temp_file if os.path.exists(temp_file) else "",
    media_url=row.get("Media_Direct_URL", "") or drive_url,
)
```

Inspect resolved payloads from the command line anytime:

```powershell
python sync_helper.py --list
python sync_helper.py --check POST-101
```

## Safe Google Sheets Write-Back

Pushing from the Studio writes to non-destructive companion columns by default:
`AI_Title`, `AI_Description`, `AI_Hashtags`, `AI_Caption_Long`, `Active_Source`, `Discrepancy_Flag`.

Original columns (`Content_Title`, `Description`, `Hashtags`, `Caption_Long`) are only overwritten if you explicitly check the authorization box in the UI (or pass `overwrite_original=True`).

## Running Tests

```powershell
pytest -v
```
