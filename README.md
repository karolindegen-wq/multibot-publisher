# AI Caption Studio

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
- **Provider Support:** Supports **Google Gemini** (`GEMINI_API_KEY`) and **OpenAI** (`OPENAI_API_KEY`), with a built-in deterministic **local mock fallback** (including Pillow color/discrepancy analysis) when no API key is set.

## Quick Start

```powershell
# 1. Optional: configure API keys & Google Sheets path
Copy-Item .env.example .env

# 2. Run the app
uvicorn app:app --reload --port 8000
```

Open http://localhost:8000 in your browser. Click **Load Demo** to test 3 sample products immediately (including a spelling-fix listing, a red-vs-blue discrepancy listing, and a blank listing for *Generate From Image*).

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
