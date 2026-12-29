"""
Instagram publishing service powered by `instagrapi` (using existing session.json).

Matches the exact locale/country/timezone fingerprint and `qe/expose` patch from
`multiBot/InstagramAdapter.py` to avoid unnecessary Instagram security challenges.

Supports:
- Photo posts (`photo_upload`) — auto-converts PNG/WebP/RGBA to RGB JPEG and
  gently pads extreme aspect ratios to Instagram's accepted 4:5 .. 1.91:1 range.
- Reel uploads (`clip_upload`) — uploads MP4 videos directly (including photo->MP4).
- Automatic cross-posting to your linked Facebook Page when enabled in Meta
  Accounts Center (Sharing across profiles).
"""

import json
from pathlib import Path
import time
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx
from PIL import Image

import config
import sheets_service

IG_MEDIA_DIR = config.DATA_DIR / "ig_media"
IG_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
INSTAGRAM_CONTAINER_POLL_ATTEMPTS = 30
INSTAGRAM_CONTAINER_POLL_INTERVAL = 2


def resolve_public_image_url(image_url: str = "", product_id: Optional[int] = None) -> str:
    source_url = (image_url or "").strip()
    if source_url.startswith("https://") and "drive.google.com" not in source_url.lower():
        return source_url
    if product_id and config.PUBLIC_BASE_URL:
        return f"{config.PUBLIC_BASE_URL}/api/products/{product_id}/image"
    return ""


def _instagram_graph_configured() -> bool:
    return bool(config.INSTAGRAM_ACCOUNT_ID and config.INSTAGRAM_ACCESS_TOKEN)


def _graph_response_data(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _raise_graph_error(response: httpx.Response, data: dict[str, Any], action: str) -> None:
    error = data.get("error", {})
    message = error.get("message") if isinstance(error, dict) else ""
    detail = str(message or response.text[:300])
    raise RuntimeError(
        f"Instagram Graph API {action} failed ({response.status_code}): {detail}"
    )


def _publish_graph_image(image_url: str, caption: str) -> dict[str, Any]:
    if not _instagram_graph_configured():
        raise ValueError(
            "Configure INSTAGRAM_ACCOUNT_ID and INSTAGRAM_ACCESS_TOKEN to publish through the Instagram Graph API."
        )
    parsed_url = urlsplit(image_url)
    if parsed_url.scheme != "https" or not parsed_url.netloc:
        raise ValueError(
            "Instagram Graph API publishing requires a publicly reachable HTTPS image URL."
        )
    sheets_service.verify_public_jpeg_url(image_url)

    base_url = config.INSTAGRAM_GRAPH_API_BASE_URL
    account_id = config.INSTAGRAM_ACCOUNT_ID
    headers = {"Authorization": f"Bearer {config.INSTAGRAM_ACCESS_TOKEN}"}
    with httpx.Client(timeout=30.0) as client:
        create_response = client.post(
            f"{base_url}/{account_id}/media",
            headers=headers,
            data={"image_url": image_url, "caption": (caption or "")[:2200]},
        )
        create_data = _graph_response_data(create_response)
        container_id = create_data.get("id")
        if create_response.is_error or not container_id:
            _raise_graph_error(create_response, create_data, "container creation")

        for attempt in range(INSTAGRAM_CONTAINER_POLL_ATTEMPTS):
            status_response = client.get(
                f"{base_url}/{container_id}",
                headers=headers,
                params={"fields": "status_code"},
            )
            status_data = _graph_response_data(status_response)
            if status_response.is_error:
                _raise_graph_error(status_response, status_data, "container status check")

            status = status_data.get("status_code")
            if status == "FINISHED":
                break
            if status in ("ERROR", "EXPIRED"):
                raise RuntimeError(
                    f"Instagram media container processing failed: {status}."
                )
            if attempt < INSTAGRAM_CONTAINER_POLL_ATTEMPTS - 1:
                time.sleep(INSTAGRAM_CONTAINER_POLL_INTERVAL)
        else:
            raise TimeoutError(
                "Instagram media container did not finish processing within 60 seconds."
            )

        publish_response = client.post(
            f"{base_url}/{account_id}/media_publish",
            headers=headers,
            data={"creation_id": str(container_id)},
        )
        publish_data = _graph_response_data(publish_response)
        media_id = publish_data.get("id")
        if publish_response.is_error or not media_id:
            _raise_graph_error(publish_response, publish_data, "publish")

    media_pk = str(media_id)
    return {
        "success": True,
        "media_type": "photo",
        "media_pk": media_pk,
        "code": "",
        "post_url": "",
        "api": "instagram_graph",
        "message": f"Instagram photo published via Graph API (media ID {media_pk}).",
    }


def _publish_graph_carousel(image_urls: list[str], caption: str) -> dict[str, Any]:
    if not _instagram_graph_configured():
        raise ValueError("Instagram Graph API credentials are not configured.")
    if not 2 <= len(image_urls) <= 10:
        raise ValueError("Instagram carousels require between 2 and 10 images.")
    if any(urlsplit(url).scheme != "https" or not urlsplit(url).netloc for url in image_urls):
        raise ValueError("Instagram Graph API publishing requires publicly reachable HTTPS image URLs.")
    for image_url in image_urls:
        sheets_service.verify_public_jpeg_url(image_url)

    base_url = config.INSTAGRAM_GRAPH_API_BASE_URL
    account_id = config.INSTAGRAM_ACCOUNT_ID
    headers = {"Authorization": f"Bearer {config.INSTAGRAM_ACCESS_TOKEN}"}
    with httpx.Client(timeout=30.0) as client:
        child_ids: list[str] = []
        for image_url in image_urls:
            response = client.post(
                f"{base_url}/{account_id}/media",
                headers=headers,
                data={"image_url": image_url, "is_carousel_item": "true"},
            )
            data = _graph_response_data(response)
            if response.is_error or not data.get("id"):
                _raise_graph_error(response, data, "carousel item creation")
            child_ids.append(str(data["id"]))

        create_response = client.post(
            f"{base_url}/{account_id}/media",
            headers=headers,
            data={
                "media_type": "CAROUSEL",
                "children": ",".join(child_ids),
                "caption": (caption or "")[:2200],
            },
        )
        create_data = _graph_response_data(create_response)
        container_id = create_data.get("id")
        if create_response.is_error or not container_id:
            _raise_graph_error(create_response, create_data, "carousel creation")

        for attempt in range(INSTAGRAM_CONTAINER_POLL_ATTEMPTS):
            status_response = client.get(
                f"{base_url}/{container_id}",
                headers=headers,
                params={"fields": "status_code"},
            )
            status_data = _graph_response_data(status_response)
            if status_response.is_error:
                _raise_graph_error(status_response, status_data, "carousel status check")
            status = status_data.get("status_code")
            if status == "FINISHED":
                break
            if status in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Instagram carousel processing failed: {status}.")
            if attempt < INSTAGRAM_CONTAINER_POLL_ATTEMPTS - 1:
                time.sleep(INSTAGRAM_CONTAINER_POLL_INTERVAL)
        else:
            raise TimeoutError("Instagram carousel processing did not finish within 60 seconds.")

        publish_response = client.post(
            f"{base_url}/{account_id}/media_publish",
            headers=headers,
            data={"creation_id": str(container_id)},
        )
        publish_data = _graph_response_data(publish_response)
        media_id = publish_data.get("id")
        if publish_response.is_error or not media_id:
            _raise_graph_error(publish_response, publish_data, "carousel publish")

    media_pk = str(media_id)
    return {
        "success": True,
        "media_type": "carousel",
        "slide_count": len(child_ids),
        "media_pk": media_pk,
        "code": "",
        "post_url": "",
        "api": "instagram_graph",
        "message": f"Instagram carousel published via Graph API (media ID {media_pk}).",
    }


def resolve_session_path() -> Optional[Path]:
    if config.IG_SESSION_FILE:
        p = Path(config.IG_SESSION_FILE)
        if p.exists():
            return p
    for candidate in config.DEFAULT_IG_SESSIONS:
        if candidate.exists():
            return candidate
    return None


def _build_client():
    from instagrapi import Client

    session_path = resolve_session_path()
    session_json = config.IG_SESSION_JSON
    if not session_json and not session_path:
        raise FileNotFoundError(
            "Instagram session missing. Set IG_SESSION_JSON or configure IG_SESSION_FILE."
        )

    cl = Client()
    cl.set_country("NG")
    cl.set_timezone_offset(3600)
    cl.set_locale("en_GB")
    cl.delay_range = [2, 5]

    orig_req = cl.private_request

    def patched_request(endpoint, *args, **kwargs):
        try:
            return orig_req(endpoint, *args, **kwargs)
        except Exception as e:
            if "qe/expose" in str(e):
                return {"status": "ok"}
            raise

    cl.private_request = patched_request
    if session_json:
        try:
            cl.set_settings(json.loads(session_json))
        except json.JSONDecodeError as exc:
            raise ValueError("IG_SESSION_JSON must contain valid JSON.") from exc
        return cl, "IG_SESSION_JSON"

    cl.load_settings(str(session_path))
    return cl, session_path


def get_status(verify_live: bool = False) -> dict[str, Any]:
    session_path = resolve_session_path()
    session_configured = bool(config.IG_SESSION_JSON or session_path)
    api_configured = bool(config.INSTAGRAM_ACCOUNT_ID and config.INSTAGRAM_ACCESS_TOKEN)
    if not session_configured:
        return {
            "account_id_configured": bool(config.INSTAGRAM_ACCOUNT_ID),
            "access_token_configured": bool(config.INSTAGRAM_ACCESS_TOKEN),
            "configured": api_configured,
            "session_found": False,
            "session_path": "",
            "connected": False,
            "username": "",
            "full_name": "",
            "error": "No session.json found.",
        }
    result: dict[str, Any] = {
        "account_id_configured": bool(config.INSTAGRAM_ACCOUNT_ID),
        "access_token_configured": bool(config.INSTAGRAM_ACCESS_TOKEN),
        "configured": api_configured,
        "session_found": True,
        "session_path": "IG_SESSION_JSON" if config.IG_SESSION_JSON else str(session_path),
        "connected": False,
        "username": "",
        "full_name": "",
        "error": "",
    }
    if not verify_live:
        return result
    try:
        cl, _ = _build_client()
        info = cl.account_info()
        result.update(
            {
                "connected": True,
                "username": getattr(info, "username", ""),
                "full_name": getattr(info, "full_name", ""),
                "pk": str(getattr(info, "pk", "")),
            }
        )
    except Exception as exc:
        result["error"] = str(exc)[:250]
    return result


def prepare_instagram_jpeg(image_path: str, output_stem: str = "ig_photo") -> str:
    """
    Convert any image to an RGB JPEG compliant with Instagram's aspect ratio bounds
    (min 0.8 = 4:5 portrait, max 1.91 = landscape) without awkwardly cropping products.
    """
    src = Path(image_path)
    if not src.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    img = Image.open(src).convert("RGB")
    w, h = img.size
    ratio = w / max(h, 1)

    if ratio < 0.8:
        # Too tall: pad width slightly with soft edge-matched white background
        new_w = int(round(h * 0.8))
        canvas = Image.new("RGB", (new_w, h), (255, 255, 255))
        canvas.paste(img, ((new_w - w) // 2, 0))
        img = canvas
    elif ratio > 1.91:
        # Too wide: pad height slightly
        new_h = int(round(w / 1.91))
        canvas = Image.new("RGB", (w, new_h), (255, 255, 255))
        canvas.paste(img, (0, (new_h - h) // 2))
        img = canvas

    # Resize huge images smoothly (Instagram max recommended width 1440px)
    if img.width > 1440:
        new_h = int(round(img.height * (1440 / img.width)))
        img = img.resize((1440, new_h), Image.Resampling.LANCZOS)

    safe_stem = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in output_stem)
    dest = IG_MEDIA_DIR / f"{safe_stem}.jpg"
    img.save(dest, format="JPEG", quality=92)
    return str(dest)


def publish_photo(
    image_path: str,
    caption: str,
    output_stem: str = "ig_photo",
    image_url: str = "",
) -> dict[str, Any]:
    jpeg_path = prepare_instagram_jpeg(image_path, output_stem=output_stem)
    if _instagram_graph_configured():
        if not image_url:
            raise ValueError(
                "Instagram Graph API publishing requires a public image URL. "
                "Provide a direct public HTTPS URL or configure a public product image URL."
            )
        return _publish_graph_image(image_url, caption)

    cl, session_path = _build_client()
    media = cl.photo_upload(Path(jpeg_path), caption=(caption or "")[:2200])
    media_pk = str(getattr(media, "pk", ""))
    code = getattr(media, "code", "")
    post_url = f"https://www.instagram.com/p/{code}/" if code else ""
    return {
        "success": True,
        "media_type": "photo",
        "media_pk": media_pk,
        "code": code,
        "post_url": post_url,
        "jpeg_path": jpeg_path,
        "session_path": str(session_path),
        "message": f"Instagram photo published!{' ' + post_url if post_url else f' (PK: {media_pk})'}",
    }


def publish_carousel(
    image_paths: list[str],
    caption: str,
    output_stem: str = "ig_carousel",
    image_urls: Optional[list[str]] = None,
) -> dict[str, Any]:
    """
    Upload multiple images as an Instagram Carousel (`album_upload`).
    Falls back cleanly to single `photo_upload` if only 1 image is provided.
    All slides are normalized to a matching 4:5 (1080x1350) or square canvas so
    Instagram accepts mixed-aspect product photos in one album cleanly.
    """
    if not image_paths:
        raise ValueError("At least one image is required for Instagram publishing.")
    if len(image_paths) == 1:
        return publish_photo(
            image_paths[0],
            caption,
            output_stem=output_stem,
            image_url=(image_urls or [""])[0],
        )
    if _instagram_graph_configured():
        return _publish_graph_carousel(
            (image_urls or [])[:10],
            caption,
        )

    slide_paths: list[Path] = []
    safe_stem = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in output_stem)
    target_w, target_h = 1080, 1080
    for idx, img_path in enumerate(image_paths[:10], start=1):
        src = Image.open(img_path).convert("RGB")
        ratio = min(target_w / src.width, target_h / src.height)
        fg_w, fg_h = max(1, int(src.width * ratio)), max(1, int(src.height * ratio))
        fg = src.resize((fg_w, fg_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (target_w, target_h), (255, 255, 255))
        canvas.paste(fg, ((target_w - fg_w) // 2, (target_h - fg_h) // 2))
        dest = IG_MEDIA_DIR / f"{safe_stem}_slide_{idx}.jpg"
        canvas.save(dest, format="JPEG", quality=92)
        slide_paths.append(dest)

    cl, session_path = _build_client()
    media = cl.album_upload(slide_paths, caption=(caption or "")[:2200])
    media_pk = str(getattr(media, "pk", ""))
    code = getattr(media, "code", "")
    post_url = f"https://www.instagram.com/p/{code}/" if code else ""
    return {
        "success": True,
        "media_type": "carousel",
        "slide_count": len(slide_paths),
        "media_pk": media_pk,
        "code": code,
        "post_url": post_url,
        "session_path": str(session_path),
        "message": f"Instagram carousel ({len(slide_paths)} images) published!{' ' + post_url if post_url else f' (PK: {media_pk})'}",
    }


def publish_reel(video_path: str, caption: str) -> dict[str, Any]:
    vp = Path(video_path)
    if not vp.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    cl, session_path = _build_client()
    media = cl.clip_upload(vp, caption=(caption or "")[:2200])
    media_pk = str(getattr(media, "pk", ""))
    code = getattr(media, "code", "")
    post_url = f"https://www.instagram.com/reel/{code}/" if code else ""
    return {
        "success": True,
        "media_type": "reel",
        "media_pk": media_pk,
        "code": code,
        "post_url": post_url,
        "session_path": str(session_path),
        "message": f"Instagram Reel published!{' ' + post_url if post_url else f' (PK: {media_pk})'}",
    }
