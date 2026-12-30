"""
Google Sheets & Google Drive integration aligned with multiBot's ContentCalendar schema.

Supports:
- MultiPlatform_Scheduler (header row 7, uses Post_ID + Media_Drive_URL)
- Sheet1 (header row 1, uses Content Title, Image_URL, Caption_Long, etc.)
- Automatic header-row detection in rows 1-10
- Authenticated Google Drive image download via credentials.json (drive.readonly)

Safety rule:
- Syncing FROM Google Sheets NEVER overwrites saved AI versions or approved edits.
- Pushing TO Google Sheets writes to separate AI_* columns by default and only
  overwrites original Content_Title/Description/Hashtags/Caption_Long when the
  user explicitly requests overwrite_original=True.
"""

import io
import json
import re
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlsplit

import httpx

import config
import database

try:
    import gspread
except ImportError:  # pragma: no cover
    gspread = None

try:
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseDownload
except ImportError:  # pragma: no cover
    Credentials = None
    build = None
    MediaIoBaseDownload = None

DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
RENDER_SECRET_CREDENTIALS_FILE = Path("/etc/secrets/credentials.json")

MIME_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def extract_drive_file_id(url: str) -> Optional[str]:
    for pat in (r"/file/d/([a-zA-Z0-9_-]+)", r"[?&]id=([a-zA-Z0-9_-]+)"):
        m = re.search(pat, url or "")
        if m:
            return m.group(1)
    return None


def _get_creds_dict_or_file() -> tuple[Optional[dict[str, Any]], Optional[Path]]:
    if config.GOOGLE_CREDS_JSON:
        try:
            return json.loads(config.GOOGLE_CREDS_JSON), None
        except Exception:
            pass
    configured_paths = (
        config.GOOGLE_CREDS_FILE,
        config.GOOGLE_APPLICATION_CREDENTIALS,
    )
    candidate_paths = [Path(path) for path in configured_paths if path]
    candidate_paths.extend(
        (
            Path(config.BASE_DIR) / "credentials.json",
            RENDER_SECRET_CREDENTIALS_FILE,
        )
    )
    for path in candidate_paths:
        if path.is_file():
            return None, path
    return None, None


def _has_google_creds() -> bool:
    d, p = _get_creds_dict_or_file()
    return d is not None or p is not None


def download_drive_image_bytes(drive_url: str, cache_key: str = "") -> tuple[Optional[bytes], str, str]:
    """
    Download an image from Google Drive using the service account credentials.json
    or GOOGLE_CREDS_JSON environment variable.
    If the file is a video or non-image, fetches its thumbnailLink if available.
    Returns (bytes_or_None, mime_type, info_message).
    """
    file_id = extract_drive_file_id(drive_url)
    if not file_id:
        return None, "", "Not a valid Google Drive URL"
    creds_dict, creds_path = _get_creds_dict_or_file()
    if creds_dict is None and creds_path is None:
        return None, "", "Google credentials missing"
    if Credentials is None or build is None:
        return None, "", "google-api-python-client not installed"

    # Skip obvious placeholder IDs from sample rows
    if len(file_id) < 18:
        return None, "", f"Placeholder Drive ID ({file_id})"

    try:
        if creds_dict is not None:
            creds = Credentials.from_service_account_info(creds_dict, scopes=DRIVE_SCOPES)
        else:
            creds = Credentials.from_service_account_file(str(creds_path), scopes=DRIVE_SCOPES)
        svc = build("drive", "v3", credentials=creds, cache_discovery=False)
        meta = svc.files().get(
            fileId=file_id,
            fields="id,name,mimeType,size,hasThumbnail,thumbnailLink",
        ).execute()
        mime = (meta.get("mimeType") or "").lower()

        if mime.startswith("image/"):
            buf = io.BytesIO()
            req = svc.files().get_media(fileId=file_id)
            downloader = MediaIoBaseDownload(buf, req)
            done = False
            while not done:
                _, done = downloader.next_chunk()
            raw = buf.getvalue()
            if cache_key and raw:
                ext = MIME_TO_EXT.get(mime, ".jpg")
                safe = re.sub(r"[^A-Za-z0-9_-]", "_", cache_key)
                dest = config.UPLOAD_DIR / f"drive_{safe}{ext}"
                dest.write_bytes(raw)
            return raw, mime, f"drive:{meta.get('name', file_id)}"

        return None, mime, f"Drive file is {mime or 'non-image'} ({meta.get('name', file_id)})"
    except Exception as exc:
        return None, "", f"Drive fetch failed: {exc}"


def cache_drive_image_to_disk(product: dict[str, Any]) -> Optional[str]:
    """Download and cache a product's Google Drive image to data/uploads/ if missing locally."""
    drive_url = (product.get("media_drive_url") or "").strip()
    if not drive_url:
        return None
    raw, mime, _info = download_drive_image_bytes(drive_url, cache_key=product.get("post_id", str(product.get("id", ""))))
    if not raw or not mime.startswith("image/"):
        return None
    ext = MIME_TO_EXT.get(mime, ".jpg")
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", product.get("post_id", str(product.get("id", ""))))
    dest = config.UPLOAD_DIR / f"drive_{safe}{ext}"
    if not dest.exists():
        dest.write_bytes(raw)
    database.update_product_image(product["id"], str(dest))
    return str(dest)


def _pick(row_dict: dict[str, str], *keys: str) -> str:
    for k in keys:
        if k in row_dict and str(row_dict[k]).strip():
            return str(row_dict[k]).strip()
    lower_map = {col.lower().replace(" ", "_"): v for col, v in row_dict.items()}
    for k in keys:
        norm = k.lower().replace(" ", "_")
        if norm in lower_map and str(lower_map[norm]).strip():
            return str(lower_map[norm]).strip()
    return ""


def _detect_header_row(all_values: list[list[str]], fallback: int = 1) -> int:
    """Detect the 1-indexed header row by scanning rows 1..10 for known column names."""
    markers = {"post_id", "post id", "content_title", "content title", "description", "scheduled_time"}
    for idx, row in enumerate(all_values[:10], start=1):
        norm = {c.strip().lower() for c in row if c and c.strip()}
        if len(norm & markers) >= 2:
            return idx
    return fallback


def split_media_urls(raw: str) -> list[str]:
    """Split and normalize semicolon-separated Image_URL / Video_URL entries."""
    if not raw:
        return []
    return [
        normalize_media_url(entry.strip())
        for entry in str(raw).split(";")
        if entry.strip()
    ]


def normalize_media_url(url: str) -> str:
    """Normalize legacy Drive share links and resolve filename-only media entries."""
    value = (url or "").strip()
    if not value:
        return ""

    parsed = urlsplit(value)
    if parsed.scheme and parsed.netloc:
        if parsed.netloc.lower() in ("drive.google.com", "www.drive.google.com"):
            share_link = re.fullmatch(
                r"/file/d/([A-Za-z0-9_-]+)/view.*",
                parsed.path,
                flags=re.IGNORECASE,
            )
            open_link = re.fullmatch(r"/open", parsed.path, flags=re.IGNORECASE)
            file_id = share_link.group(1) if share_link else ""
            if open_link:
                file_id = next(
                    iter(re.findall(r"(?:^|&)id=([A-Za-z0-9_-]+)(?:&|$)", parsed.query)),
                    "",
                )
            if file_id:
                return f"https://drive.google.com/uc?export=download&id={file_id}"
        return value

    if config.PUBLIC_BASE_URL:
        filename = quote(value.lstrip("/"), safe="")
        return f"{config.PUBLIC_BASE_URL}/api/sheet1/media/{filename}"
    return value


def verify_public_jpeg_url(url: str) -> None:
    """Require a public HTTPS URL that resolves to valid JPEG bytes."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Media URL must use publicly reachable HTTPS.")

    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        response = client.get(url)
    if response.status_code != 200:
        raise ValueError(f"Public image URL returned HTTP {response.status_code}.")
    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "image/jpeg" or not response.content.startswith(b"\xff\xd8"):
        raise ValueError(
            "Public image URL must return image/jpeg content with a valid JPEG signature."
        )


def split_platforms(raw: str) -> list[str]:
    """Split comma-separated Platforms strings (e.g., 'tiktok, instagram') into normalized keys."""
    if not raw:
        return []
    out: list[str] = []
    for p in str(raw).split(","):
        key = p.strip().lower()
        if key in ("twitter/x", "twitter / x", "x"):
            key = "twitter"
        if key and key not in out:
            out.append(key)
    return out


def map_sheet_row_to_product(
    raw_row: list[str],
    headers: list[str],
    row_num: int,
    tab_name: str = "",
) -> dict[str, Any]:
    row_dict = {headers[i]: (raw_row[i] if i < len(raw_row) else "").strip() for i in range(len(headers)) if headers[i]}
    prefix = re.sub(r"[^A-Za-z0-9]+", "", tab_name or "SHEET1").upper()[:8]
    post_id = _pick(row_dict, "Post_ID", "Post ID", "ID") or f"{prefix}-R{row_num}"

    # Keep FULL comma-separated platform list (e.g. "tiktok, instagram")
    raw_platforms = _pick(row_dict, "Platforms", "Platform")
    platforms_list = split_platforms(raw_platforms)
    platform_str = ", ".join(platforms_list) if platforms_list else raw_platforms

    # Support semicolon-separated multiple URLs in Image_URL (carousel)
    drive_url = _pick(row_dict, "Media_Drive_URL", "Media Drive URL")
    direct_url = _pick(row_dict, "Image_URL", "Image URL", "Media_Direct_URL", "Media Direct URL")
    image_urls = split_media_urls(direct_url)
    if image_urls and all("drive.google.com" in u for u in image_urls) and not drive_url:
        drive_url = image_urls[0]

    # Auto-detect carousel format when multiple images are provided
    fmt = _pick(row_dict, "Format")
    if len(image_urls) > 1 and not any(k in fmt.lower() for k in ("carousel", "multiple", "album")):
        fmt = "Carousel"

    return {
        "post_id": post_id,
        "sheet_row_num": row_num,
        "platform": platform_str,
        "format": fmt,
        "scheduled_time": _pick(row_dict, "Scheduled_Time", "Scheduled Time"),
        "sheet_status": _pick(row_dict, "Status") or "ready",
        "media_drive_url": drive_url,
        "media_direct_url": direct_url,  # Preserves full "; "-separated list
        "original_title": _pick(row_dict, "Content_Title", "Content Title", "Title"),
        "original_description": _pick(row_dict, "Description"),
        "original_hashtags": _pick(row_dict, "Hashtags"),
        "original_caption_long": _pick(row_dict, "Caption_Long", "Caption Long"),
    }


def _open_workbook():
    if gspread is None:
        raise RuntimeError("gspread is not installed. Run `pip install gspread`.")
    creds_dict, creds_path = _get_creds_dict_or_file()
    if creds_dict is not None:
        gc = gspread.service_account_from_dict(creds_dict)
    elif creds_path is not None:
        gc = gspread.service_account(filename=str(creds_path))
    else:
        raise RuntimeError("Google credentials missing. Add credentials.json or set GOOGLE_CREDS_JSON.")
    return gc.open(config.SHEET_NAME)


def _open_scheduler_worksheet(tab_name: Optional[str] = None):
    wb = _open_workbook()
    return wb.worksheet(tab_name or config.SCHEDULER_TAB)


def list_sheet_tabs() -> list[str]:
    wb = _open_workbook()
    return [ws.title for ws in wb.worksheets() if ws.title.lower() != "journal_logs"]


def sync_from_google_sheet(tab_name: Optional[str] = None) -> dict[str, Any]:
    """
    Pull rows from one worksheet tab (or all non-log tabs if tab_name == 'ALL').
    Original & approved versions remain preserved separately in SQLite.
    """
    wb = _open_workbook()
    if tab_name and tab_name.upper() == "ALL":
        target_tabs = [ws.title for ws in wb.worksheets() if ws.title.lower() != "journal_logs"]
    else:
        target_tabs = [tab_name or config.SCHEDULER_TAB]

    total_synced = 0
    total_skipped = 0
    synced_tabs: list[str] = []

    for t in target_tabs:
        ws = wb.worksheet(t)
        all_values = ws.get_all_values()
        if not all_values:
            continue
        header_row = _detect_header_row(all_values, fallback=config.HEADER_ROW if t == config.SCHEDULER_TAB else 1)
        if len(all_values) < header_row:
            continue

        headers = [h.strip() for h in all_values[header_row - 1]]
        if not any(headers):
            continue

        tab_synced = 0
        for offset, raw_row in enumerate(all_values[header_row:], start=header_row + 1):
            if not any(cell.strip() for cell in raw_row):
                total_skipped += 1
                continue
            payload = map_sheet_row_to_product(raw_row, headers, offset, tab_name=t)
            # Skip completely empty placeholder rows with no title, description, or media URL
            if not any(
                (
                    payload["original_title"],
                    payload["original_description"],
                    payload["media_drive_url"],
                    payload["media_direct_url"],
                )
            ):
                total_skipped += 1
                continue
            database.upsert_original_product(payload)
            total_synced += 1
            tab_synced += 1
        if tab_synced:
            synced_tabs.append(f"{t} ({tab_synced})")

    return {
        "synced": total_synced,
        "skipped": total_skipped,
        "sheet": config.SHEET_NAME,
        "tabs": synced_tabs,
        "message": f"Synced {total_synced} row(s) from {', '.join(synced_tabs) or ', '.join(target_tabs)}.",
    }


def push_active_version_to_sheet(product_id: int, overwrite_original: bool = False) -> dict[str, Any]:
    """
    Push the product's active approved version back to Google Sheets.
    By default, writes ONLY to non-destructive companion columns:
      AI_Title, AI_Description, AI_Hashtags, AI_Caption_Long, Active_Source, Discrepancy_Flag
    Only overwrites Content_Title/Description/Hashtags/Caption_Long when overwrite_original=True.
    """
    product = database.get_product_detail(product_id)
    if not product:
        raise ValueError("Product not found")
    row_num = product.get("sheet_row_num")
    if not row_num:
        raise ValueError("This product is not linked to a Google Sheet row number yet.")

    active = product.get("active_version")
    if active:
        title = active["title"]
        desc = active["description"]
        tags = active["hashtags"]
        long_cap = active["caption_long"]
        source = product["active_source"]
        disc_flag = "YES" if active.get("has_discrepancy") else "NO"
    else:
        title = product["original_title"]
        desc = product["original_description"]
        tags = product["original_hashtags"]
        long_cap = product["original_caption_long"]
        source = "original"
        disc_flag = "NO"

    ws = _open_scheduler_worksheet()
    headers = [h.strip() for h in ws.row_values(config.HEADER_ROW)]
    col_map = {h: i + 1 for i, h in enumerate(headers) if h}

    def ensure_col(name: str) -> int:
        if name in col_map:
            return col_map[name]
        new_idx = len(headers) + 1
        ws.update_cell(config.HEADER_ROW, new_idx, name)
        headers.append(name)
        col_map[name] = new_idx
        return new_idx

    updates = {
        "AI_Title": title,
        "AI_Description": desc,
        "AI_Hashtags": tags,
        "AI_Caption_Long": long_cap,
        "Active_Source": source,
        "Discrepancy_Flag": disc_flag,
    }
    for col_name, val in updates.items():
        ws.update_cell(row_num, ensure_col(col_name), val)

    overwritten_cols: list[str] = []
    if overwrite_original:
        orig_targets = [
            (("Content_Title", "Content Title"), title),
            (("Description",), desc),
            (("Hashtags",), tags),
            (("Caption_Long", "Caption Long"), long_cap),
        ]
        for names, val in orig_targets:
            target_col = next((n for n in names if n in col_map), names[0])
            ws.update_cell(row_num, ensure_col(target_col), val)
            overwritten_cols.append(target_col)

    database.log_publish_action(
        post_id=product["post_id"],
        version_id=active["id"] if active else None,
        source_used=source,
        platform=product.get("platform", ""),
        resolved_title=title,
        action="pushed_to_sheet",
        details=f"Pushed to row {row_num} ({'overwrote original columns: ' + ', '.join(overwritten_cols) if overwritten_cols else 'safe AI_* columns only'}).",
    )

    return {
        "row_num": row_num,
        "source": source,
        "overwritten_original_columns": overwritten_cols,
        "message": (
            f"Updated row {row_num} in Google Sheets (original columns overwritten: {', '.join(overwritten_cols)})."
            if overwritten_cols
            else f"Safely pushed to AI_* columns on row {row_num}. Original Google Sheet columns were NOT modified."
        ),
    }
