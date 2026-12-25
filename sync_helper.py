"""
Drop-in sync helper for multiBot automatic scheduled publishing.

Usage inside `multiBot/main.py` (no manual approval required at publish time!):

    import sys
    sys.path.append(r"c:\\Users\\WEB3\\Documents\\Bluetooth\\newAi")
    from sync_helper import resolve_publish_payload

    # Inside run_cycle(), before constructing PostPayload:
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

Resolution priority (strictly automatic once saved & scheduled):
1. Latest approved/saved active version in AI Caption Studio SQLite DB.
2. Original Google Sheet row values (Content_Title / Description / Hashtags / Caption_Long).
"""

import argparse
import json
from pathlib import Path
from typing import Any, Optional

import database


def _pick_row(row: dict[str, Any], *keys: str) -> str:
    for k in keys:
        if k in row and str(row[k]).strip():
            return str(row[k]).strip()
    return ""


def resolve_publish_payload(
    row: dict[str, Any],
    db_path: Optional[Path | str] = None,
    log_access: bool = True,
) -> dict[str, Any]:
    """
    Resolve the final publishing copy for a scheduled Google Sheet row.

    - Uses the latest saved approved or edited version automatically when available.
    - Selects the matching platform-specific caption when present.
    - Never overwrites the original Google Sheet data.
    - Requires ZERO manual approval at publishing time.
    """
    database.init_db(db_path)

    post_id = _pick_row(row, "Post_ID", "Post ID", "post_id")
    platform = _pick_row(row, "Platform", "platform").lower()
    if platform == "x":
        platform = "twitter"

    fallback = {
        "post_id": post_id,
        "platform": platform,
        "source": "original_sheet",
        "version_id": None,
        "title": _pick_row(row, "Content_Title", "Content Title", "title"),
        "description": _pick_row(row, "Description", "description"),
        "hashtags": _pick_row(row, "Hashtags", "hashtags"),
        "caption_long": _pick_row(row, "Caption_Long", "Caption Long", "caption_long"),
        "platform_caption": "",
        "has_discrepancy": False,
    }

    if not post_id:
        return fallback

    product = database.get_product_by_post_id(post_id, db_path=db_path)
    if not product or not product.get("publish_ready"):
        return fallback

    active = product.get("active_version")
    if active and product.get("active_source") in ("ai_improved", "user_edited"):
        platform_caps = active.get("platform_captions") or {}
        resolved = {
            "post_id": post_id,
            "platform": platform,
            "source": product["active_source"],
            "version_id": active["id"],
            "title": active.get("title") or fallback["title"],
            "description": active.get("description") or fallback["description"],
            "hashtags": active.get("hashtags") or fallback["hashtags"],
            "caption_long": active.get("caption_long") or fallback["caption_long"],
            "platform_caption": platform_caps.get(platform, ""),
            "has_discrepancy": bool(active.get("has_discrepancy")),
        }
    else:
        resolved = {
            "post_id": post_id,
            "platform": platform,
            "source": "original",
            "version_id": None,
            "title": product.get("original_title") or fallback["title"],
            "description": product.get("original_description") or fallback["description"],
            "hashtags": product.get("original_hashtags") or fallback["hashtags"],
            "caption_long": product.get("original_caption_long") or fallback["caption_long"],
            "platform_caption": "",
            "has_discrepancy": False,
        }

    if log_access:
        database.log_publish_action(
            post_id=post_id,
            version_id=resolved["version_id"],
            source_used=resolved["source"],
            platform=platform,
            resolved_title=resolved["title"],
            action="resolved_for_publish",
            details="Resolved automatically for scheduled publishing (no manual prompt).",
            db_path=db_path,
        )
    return resolved


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect AI Caption Studio publish resolutions for multiBot")
    parser.add_argument("--list", action="store_true", help="List all products and their active publishing source")
    parser.add_argument("--check", type=str, default="", help="Resolve payload for a specific Post_ID")
    args = parser.parse_args()

    database.init_db()
    if args.check:
        res = resolve_publish_payload({"Post_ID": args.check}, log_access=False)
        print(json.dumps(res, indent=2))
    else:
        items = database.list_products()
        for item in items:
            print(
                f"{item['post_id']:12} | {item['platform']:10} | source={item['active_source']:12} "
                f"| ready={item['publish_ready']} | title={item.get('active_title') or item.get('original_title')}"
            )
