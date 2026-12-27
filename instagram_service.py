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

from pathlib import Path
from typing import Any, Optional

from PIL import Image

import config

IG_MEDIA_DIR = config.DATA_DIR / "ig_media"
IG_MEDIA_DIR.mkdir(parents=True, exist_ok=True)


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
    if not session_path:
        raise FileNotFoundError(
            "Instagram session.json not found. Place session.json in newAi/ or keep it in ../multiBot/."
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
    cl.load_settings(str(session_path))
    return cl, session_path


def get_status(verify_live: bool = False) -> dict[str, Any]:
    session_path = resolve_session_path()
    if not session_path:
        return {
            "session_found": False,
            "session_path": "",
            "connected": False,
            "username": "",
            "full_name": "",
            "error": "No session.json found.",
        }
    result: dict[str, Any] = {
        "session_found": True,
        "session_path": str(session_path),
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


def publish_photo(image_path: str, caption: str, output_stem: str = "ig_photo") -> dict[str, Any]:
    jpeg_path = prepare_instagram_jpeg(image_path, output_stem=output_stem)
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


def publish_carousel(image_paths: list[str], caption: str, output_stem: str = "ig_carousel") -> dict[str, Any]:
    """
    Upload multiple images as an Instagram Carousel (`album_upload`).
    Falls back cleanly to single `photo_upload` if only 1 image is provided.
    All slides are normalized to a matching 4:5 (1080x1350) or square canvas so
    Instagram accepts mixed-aspect product photos in one album cleanly.
    """
    if not image_paths:
        raise ValueError("At least one image is required for Instagram publishing.")
    if len(image_paths) == 1:
        return publish_photo(image_paths[0], caption, output_stem=output_stem)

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
