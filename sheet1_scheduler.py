"""
Sheet1 Multi-Platform Carousel & Scheduled_Time Publisher.

Reads commands and rules strictly from Google Sheets `ContentCalendar` -> `Sheet1`
(header row 1):
- `Scheduled_Time`: executes due & older/past-dated rows immediately (`now >= dt`).
- `Platforms`: comma-separated platforms, e.g. `"tiktok, instagram"`.
- `Image_URL`: semicolon-separated image URLs, e.g. `"url1; url2"` (carousel / multi-image).
- `Video_URL`: optional video URL (used instead of images when present).
- `Format`: Single Image / Carousel / Multiple Images / Video / Reel.
- Per-platform columns (`Instagram`, `TikTok`, ...): writes `"success"` or `"fail"`.
- `Journal_Log`: appends timestamped execution details.
- `Published_URL`, `Result`, `Status`: updated automatically after execution.

Uses the latest saved/approved caption from AI Caption Studio via
`sync_helper.resolve_publish_payload()` without requiring manual approval at publish time.
"""

import argparse
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import httpx

import config
import database
import facebook_service
import instagram_service
import media_converter
import sheets_service
import sync_helper
import threads_service
import tiktok_service
import youtube_service

SHEET_TAB = "Sheet1"

PLATFORM_COLUMN_MAP = {
    "instagram": "Instagram",
    "facebook": "Facebook",
    "threads": "Threads",
    "pinterest": "Pinterest",
    "tiktok": "TikTok",
    "youtube": "YouTube",
    "twitter": "Twitter/X",
    "x": "Twitter/X",
}

DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
)

TEMP_MEDIA_DIR = config.DATA_DIR / "sheet1_media"
TEMP_MEDIA_DIR.mkdir(parents=True, exist_ok=True)


def parse_scheduled_time(raw: str) -> Optional[datetime]:
    val = (raw or "").strip()
    if not val:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            continue
    return None


def download_media_url(url: str, dest_stem: str, expect_video: bool = False) -> str:
    """Download a single image or video URL (supports Google Drive & public HTTPS)."""
    u = (url or "").strip()
    if not u:
        raise ValueError("Empty media URL")

    if "drive.google.com" in u:
        if not expect_video:
            raw, mime, info = sheets_service.download_drive_image_bytes(u, cache_key=dest_stem)
            if raw and mime.startswith("image/"):
                ext = sheets_service.MIME_TO_EXT.get(mime, ".jpg")
                dest = TEMP_MEDIA_DIR / f"{dest_stem}{ext}"
                dest.write_bytes(raw)
                return str(dest)
            raise RuntimeError(f"Could not download image from Drive URL ({info})")
        # Video from Google Drive
        file_id = sheets_service.extract_drive_file_id(u)
        creds_dict, creds_path = sheets_service._get_creds_dict_or_file()
        from google.oauth2.service_account import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaIoBaseDownload
        import io
        if creds_dict is not None:
            creds = Credentials.from_service_account_info(creds_dict, scopes=sheets_service.DRIVE_SCOPES)
        else:
            creds = Credentials.from_service_account_file(str(creds_path), scopes=sheets_service.DRIVE_SCOPES)
        svc = build("drive", "v3", credentials=creds, cache_discovery=False)
        dest = TEMP_MEDIA_DIR / f"{dest_stem}.mp4"
        with io.FileIO(str(dest), "wb") as fh:
            downloader = MediaIoBaseDownload(fh, svc.files().get_media(fileId=file_id))
            done = False
            while not done:
                _, done = downloader.next_chunk()
        return str(dest)

    # Direct HTTP(S) URL
    headers = {"User-Agent": "Mozilla/5.0 (compatible; MultiBotPublisher/1.0)"}
    with httpx.Client(timeout=30.0, follow_redirects=True, headers=headers) as client:
        resp = client.get(u)
        resp.raise_for_status()
        ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if expect_video:
            ext = ".mp4"
        else:
            ext = sheets_service.MIME_TO_EXT.get(ctype, ".jpg")
        dest = TEMP_MEDIA_DIR / f"{dest_stem}{ext}"
        dest.write_bytes(resp.content)
        return str(dest)


def _format_caption(resolved: dict[str, Any], max_chars: int = 2200) -> str:
    if resolved.get("platform_caption"):
        return resolved["platform_caption"][:max_chars]
    parts = [p.strip() for p in (resolved.get("title", ""), resolved.get("description", ""), resolved.get("hashtags", "")) if p and p.strip()]
    return "\n\n".join(parts)[:max_chars]


def _append_journal(existing: str, entry: str) -> str:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {entry}"
    return f"{existing}\n{line}".strip()[:1000] if existing else line[:1000]


def fetch_due_sheet1_rows(allowed_platforms: Optional[set[str]] = None) -> tuple[Any, dict[str, int], list[dict[str, Any]]]:
    """
    Fetch Sheet1 rows where Scheduled_Time <= now (past-dated & due rows execute immediately!)
    and at least one target platform has not yet recorded 'success'.
    """
    ws = sheets_service._open_scheduler_worksheet(SHEET_TAB)
    all_values = ws.get_all_values()
    if not all_values:
        return ws, {}, []

    headers = [h.strip() for h in all_values[0]]
    col_map = {h: idx + 1 for idx, h in enumerate(headers) if h}
    now = datetime.now()
    due: list[dict[str, Any]] = []

    for row_num, raw_row in enumerate(all_values[1:], start=2):
        if not any(c.strip() for c in raw_row):
            continue
        row = {headers[i]: (raw_row[i] if i < len(raw_row) else "").strip() for i in range(len(headers)) if headers[i]}
        sched_str = row.get("Scheduled_Time", "")
        sched_dt = parse_scheduled_time(sched_str)
        if not sched_dt or now < sched_dt:
            continue

        platforms = sheets_service.split_platforms(row.get("Platforms", ""))
        if allowed_platforms:
            platforms = [p for p in platforms if p in allowed_platforms]
        if not platforms:
            continue

        # Only keep platforms that haven't already succeeded
        pending_platforms = []
        for p in platforms:
            col_name = PLATFORM_COLUMN_MAP.get(p)
            existing_val = row.get(col_name, "").strip().lower() if col_name else ""
            if existing_val != "success":
                pending_platforms.append(p)
        if not pending_platforms:
            continue

        image_urls = sheets_service.split_media_urls(row.get("Image_URL", ""))
        video_urls = sheets_service.split_media_urls(row.get("Video_URL", ""))
        fmt_raw = row.get("Format", "")
        is_carousel = len(image_urls) > 1 or any(k in fmt_raw.lower() for k in ("carousel", "multiple", "album"))

        due.append({
            "row_num": row_num,
            "post_id": f"SHEET1-R{row_num}",
            "scheduled_time": sched_str,
            "scheduled_dt": sched_dt.isoformat(),
            "raw_row": row,
            "pending_platforms": pending_platforms,
            "all_platforms": sheets_service.split_platforms(row.get("Platforms", "")),
            "image_urls": image_urls,
            "video_urls": video_urls,
            "format": "Carousel" if is_carousel else (fmt_raw or ("Video" if video_urls else "Single Image")),
            "is_carousel": is_carousel,
            "title": row.get("Content Title", ""),
        })

    return ws, col_map, due


def run_sheet1_cycle(
    allowed_platforms: Optional[set[str]] = None,
    dry_run: bool = False,
    limit: Optional[int] = None,
    tiktok_mode: str = "inbox_draft",
) -> dict[str, Any]:
    """Execute one Sheet1 scheduling cycle."""
    database.init_db()
    ws, col_map, due = fetch_due_sheet1_rows(allowed_platforms=allowed_platforms)
    if limit and limit > 0:
        due = due[:limit]

    summary: list[dict[str, Any]] = []
    for item in due:
        row_num = item["row_num"]
        post_id = item["post_id"]
        row = item["raw_row"]
        pending = item["pending_platforms"]

        if dry_run:
            summary.append({
                "row_num": row_num,
                "post_id": post_id,
                "scheduled_time": item["scheduled_time"],
                "title": item["title"],
                "pending_platforms": pending,
                "format": item["format"],
                "image_count": len(item["image_urls"]),
                "video_count": len(item["video_urls"]),
                "image_urls": item["image_urls"],
                "status": "DRY_RUN",
            })
            continue

        # Download media once per row
        image_paths: list[str] = []
        video_path = ""
        media_error = ""
        try:
            if item["video_urls"]:
                video_path = download_media_url(item["video_urls"][0], f"r{row_num}_vid", expect_video=True)
            else:
                for idx, u in enumerate(item["image_urls"], start=1):
                    path = download_media_url(u, f"r{row_num}_img_{idx}", expect_video=False)
                    image_paths.append(path)
        except Exception as exc:
            media_error = f"Media download failed: {exc}"

        journal_notes: list[str] = []
        published_urls: list[str] = []
        platform_outcomes: dict[str, str] = {}

        for plat in pending:
            col_name = PLATFORM_COLUMN_MAP.get(plat)
            if media_error:
                platform_outcomes[plat] = "fail"
                journal_notes.append(f"{plat}=fail ({media_error[:140]})")
                if col_name and col_name in col_map:
                    ws.update_cell(row_num, col_map[col_name], "fail")
                continue

            resolved = sync_helper.resolve_publish_payload(
                {
                    "Post_ID": post_id,
                    "Platform": "instagram" if plat in ("facebook", "threads") else plat,
                    "Content_Title": row.get("Content Title", ""),
                    "Description": row.get("Description", ""),
                    "Hashtags": row.get("Hashtags", ""),
                    "Caption_Long": row.get("Caption_Long", ""),
                }
            )
            caption = _format_caption(resolved)

            try:
                if plat == "instagram":
                    if video_path:
                        res = instagram_service.publish_reel(video_path, caption)
                    elif len(image_paths) > 1 or item["is_carousel"]:
                        res = instagram_service.publish_carousel(image_paths, caption, output_stem=post_id)
                    elif image_paths:
                        res = instagram_service.publish_photo(image_paths[0], caption, output_stem=post_id)
                    else:
                        raise ValueError("No Image_URL or Video_URL provided.")
                    platform_outcomes[plat] = "success"
                    if res.get("post_url"):
                        published_urls.append(res["post_url"])
                    journal_notes.append(f"instagram=success ({res.get('media_type')}, {res.get('post_url') or res.get('media_pk')})")

                elif plat in ("facebook", "threads"):
                    if video_path or len(image_paths) != 1:
                        raise ValueError(
                            f"{plat.title()} scheduled publishing currently requires exactly one image."
                        )
                    if plat == "facebook":
                        res = facebook_service.publish_photo(image_paths[0], caption)
                    else:
                        direct_urls = item["image_urls"]
                        if len(direct_urls) == 1 and direct_urls[0].startswith("https://") and "drive.google.com" not in direct_urls[0]:
                            threads_image_url = direct_urls[0]
                        else:
                            product = database.get_product_by_post_id(post_id)
                            if not product or not config.PUBLIC_BASE_URL:
                                raise ValueError(
                                    "Threads requires a public HTTPS image URL. For Drive or local media, "
                                    "sync the product and configure PUBLIC_BASE_URL."
                                )
                            threads_image_url = (
                                f"{config.PUBLIC_BASE_URL}/api/products/{product['id']}/image"
                            )
                        res = threads_service.publish_photo(threads_image_url, caption)
                    platform_outcomes[plat] = "success"
                    journal_notes.append(
                        f"{plat}=success (media_id={res.get('media_id')})"
                    )

                elif plat == "tiktok":
                    if video_path:
                        tt_video = video_path
                    elif image_paths:
                        tt_video = media_converter.photos_to_slideshow_mp4(image_paths, output_name=post_id, seconds_per_slide=3)
                    else:
                        raise ValueError("No Image_URL or Video_URL provided.")

                    if tiktok_mode == "inbox_draft":
                        res = tiktok_service.publish_video_to_inbox_draft(tt_video)
                    else:
                        res = tiktok_service.publish_video_file(tt_video, caption)
                    platform_outcomes[plat] = "success"
                    journal_notes.append(f"tiktok=success ({tiktok_mode}, id={res.get('publish_id')})")

                elif plat == "youtube":
                    yt_video = video_path
                    if not yt_video and image_paths:
                        yt_video = media_converter.photos_to_slideshow_mp4(
                            image_paths,
                            output_name=f"youtube_{post_id}",
                            seconds_per_slide=3 if len(image_paths) > 1 else 5,
                        )
                    if not yt_video:
                        raise ValueError(
                            "YouTube requires Video_URL or at least one Image_URL to create a slideshow."
                        )
                    yt_title = (resolved.get("title") or item["title"] or post_id).strip()[:100]
                    yt_description = "\n\n".join(
                        part.strip()
                        for part in (
                            resolved.get("description", ""),
                            resolved.get("hashtags", ""),
                        )
                        if part and part.strip()
                    )[:5000]
                    res = youtube_service.publish_video(
                        video_path=yt_video,
                        title=yt_title,
                        description=yt_description,
                    )
                    platform_outcomes[plat] = "success"
                    if res.get("video_url"):
                        published_urls.append(str(res["video_url"]))
                    journal_notes.append(
                        f"youtube=success ({res.get('privacy_status')}, {res.get('video_url')})"
                    )

                else:
                    raise NotImplementedError(f"Platform '{plat}' publisher not yet connected in Sheet1 runner.")

                if col_name and col_name in col_map:
                    ws.update_cell(row_num, col_map[col_name], "success")
                database.log_publish_action(
                    post_id=post_id,
                    version_id=resolved.get("version_id"),
                    source_used=resolved.get("source", "original"),
                    platform=plat,
                    resolved_title=resolved.get("title", ""),
                    action=f"sheet1_{plat}_success",
                    details=journal_notes[-1],
                )
            except Exception as exc:
                err_str = str(exc)[:180]
                platform_outcomes[plat] = "fail"
                journal_notes.append(f"{plat}=fail ({err_str})")
                if col_name and col_name in col_map:
                    ws.update_cell(row_num, col_map[col_name], "fail")
                database.log_publish_action(
                    post_id=post_id,
                    version_id=resolved.get("version_id"),
                    source_used=resolved.get("source", "original"),
                    platform=plat,
                    resolved_title=resolved.get("title", ""),
                    action=f"sheet1_{plat}_fail",
                    details=err_str,
                )

        # Update Journal_Log, Published_URL, Result, Status on Sheet1
        if "Journal_Log" in col_map:
            updated_log = _append_journal(row.get("Journal_Log", ""), " | ".join(journal_notes))
            ws.update_cell(row_num, col_map["Journal_Log"], updated_log)

        if published_urls and "Published_URL" in col_map:
            existing_pub = row.get("Published_URL", "").strip()
            combined = "; ".join(dict.fromkeys([u for u in (existing_pub, *published_urls) if u]))
            ws.update_cell(row_num, col_map["Published_URL"], combined)

        ok_count = sum(1 for v in platform_outcomes.values() if v == "success")
        fail_count = sum(1 for v in platform_outcomes.values() if v == "fail")
        if ok_count > 0 and fail_count == 0:
            result_val, status_val = "success", "published"
        elif ok_count > 0 and fail_count > 0:
            result_val, status_val = "partial", "partial"
        else:
            result_val, status_val = "fail", "failed"

        if "Result" in col_map:
            ws.update_cell(row_num, col_map["Result"], result_val)
        if "Status" in col_map:
            ws.update_cell(row_num, col_map["Status"], status_val)

        summary.append({
            "row_num": row_num,
            "post_id": post_id,
            "title": item["title"],
            "format": item["format"],
            "outcomes": platform_outcomes,
            "result": result_val,
            "journal": " | ".join(journal_notes),
        })

    return {
        "sheet_tab": SHEET_TAB,
        "matched": len(due),
        "dry_run": dry_run,
        "results": summary,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ContentCalendar Sheet1 Scheduled Publisher")
    parser.add_argument("--platforms", type=str, default="", help="Comma-separated filter (e.g., instagram or tiktok,instagram)")
    parser.add_argument("--dry-run", action="store_true", help="List due/past-dated Sheet1 rows without posting")
    parser.add_argument("--once", action="store_true", help="Run one cycle and exit")
    parser.add_argument("--limit", type=int, default=0, help="Max rows to process in one cycle (0 = all)")
    parser.add_argument("--tiktok-mode", type=str, default="inbox_draft", choices=("inbox_draft", "photo_as_video"))
    parser.add_argument("--interval", type=int, default=60, help="Polling interval in seconds when watching")
    args = parser.parse_args()

    allowed = set(sheets_service.split_platforms(args.platforms)) if args.platforms else None
    res = run_sheet1_cycle(
        allowed_platforms=allowed,
        dry_run=args.dry_run,
        limit=args.limit or None,
        tiktok_mode=args.tiktok_mode,
    )
    print(f"[Sheet1] Matched due rows: {res['matched']} (dry_run={res['dry_run']})")
    for r in res["results"]:
        print(" ", r)

    if not args.once and not args.dry_run:
        print(f"Watching Sheet1 every {args.interval}s (Ctrl+C to stop)...")
        while True:
            time.sleep(args.interval)
            try:
                tick = run_sheet1_cycle(allowed_platforms=allowed, tiktok_mode=args.tiktok_mode)
                if tick["matched"]:
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] Processed {tick['matched']} due row(s)")
                    for r in tick["results"]:
                        print(" ", r)
            except Exception as exc:
                print(f"⚠️ Cycle error: {exc}")
