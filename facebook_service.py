from pathlib import Path
import mimetypes
from typing import Any

import httpx

import config


def get_status() -> dict[str, bool]:
    return {
        "page_id_configured": bool(config.FB_PAGE_ID),
        "page_access_token_configured": bool(config.FB_PAGE_ACCESS_TOKEN),
        "configured": bool(config.FB_PAGE_ID and config.FB_PAGE_ACCESS_TOKEN),
    }


def publish_photo(image_path: str, caption: str) -> dict[str, Any]:
    if not config.FB_PAGE_ID or not config.FB_PAGE_ACCESS_TOKEN:
        raise ValueError("Configure FB_PAGE_ID and FB_PAGE_ACCESS_TOKEN to publish to Facebook.")

    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError(f"Facebook photo file not found: {image_path}")

    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    url = f"https://graph.facebook.com/{config.FB_GRAPH_VERSION}/{config.FB_PAGE_ID}/photos"
    with path.open("rb") as photo, httpx.Client(timeout=120.0) as client:
        response = client.post(
            url,
            data={
                "message": caption[:63206],
                "access_token": config.FB_PAGE_ACCESS_TOKEN,
            },
            files={"source": (path.name, photo, content_type)},
        )
    data = response.json()
    if response.is_error or not data.get("id"):
        error = data.get("error", {})
        detail = error.get("message") or response.text[:300]
        raise RuntimeError(f"Facebook photo publish failed ({response.status_code}): {detail}")

    return {
        "success": True,
        "platform": "facebook",
        "media_id": str(data["id"]),
        "post_id": str(data.get("post_id", "")),
        "message": "Photo published to the configured Facebook Page.",
    }
