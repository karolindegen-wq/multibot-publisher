from pathlib import Path
import json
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


def publish_carousel(image_paths: list[str], caption: str) -> dict[str, Any]:
    if len(image_paths) < 2:
        if not image_paths:
            raise ValueError("At least one image is required for Facebook publishing.")
        return publish_photo(image_paths[0], caption)
    if not config.FB_PAGE_ID or not config.FB_PAGE_ACCESS_TOKEN:
        raise ValueError("Configure FB_PAGE_ID and FB_PAGE_ACCESS_TOKEN to publish to Facebook.")
    if len(image_paths) > 10:
        raise ValueError("Facebook carousels support at most 10 images.")
    paths = [Path(path) for path in image_paths]
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Facebook carousel image not found: {missing[0]}")

    photos_url = f"https://graph.facebook.com/{config.FB_GRAPH_VERSION}/{config.FB_PAGE_ID}/photos"
    attached_media = []
    with httpx.Client(timeout=120.0) as client:
        for path in paths:
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            with path.open("rb") as photo:
                response = client.post(
                    photos_url,
                    data={
                        "published": "false",
                        "access_token": config.FB_PAGE_ACCESS_TOKEN,
                    },
                    files={"source": (path.name, photo, content_type)},
                )
            data = response.json()
            if response.is_error or not data.get("id"):
                error = data.get("error", {})
                detail = error.get("message") or response.text[:300]
                raise RuntimeError(
                    f"Facebook carousel image upload failed ({response.status_code}): {detail}"
                )
            attached_media.append({"media_fbid": str(data["id"])})

        feed_url = f"https://graph.facebook.com/{config.FB_GRAPH_VERSION}/{config.FB_PAGE_ID}/feed"
        response = client.post(
            feed_url,
            data={
                "message": caption[:63206],
                "access_token": config.FB_PAGE_ACCESS_TOKEN,
                **{
                    f"attached_media[{index}]": json.dumps(media)
                    for index, media in enumerate(attached_media)
                },
            },
        )
    data = response.json()
    if response.is_error or not data.get("id"):
        error = data.get("error", {})
        detail = error.get("message") or response.text[:300]
        raise RuntimeError(f"Facebook carousel publish failed ({response.status_code}): {detail}")

    post_id = str(data["id"])
    return {
        "success": True,
        "platform": "facebook",
        "media_id": post_id,
        "post_id": post_id,
        "post_url": f"https://www.facebook.com/{post_id}",
        "slide_count": len(attached_media),
        "message": "Carousel published to the configured Facebook Page.",
    }
