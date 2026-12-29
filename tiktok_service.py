"""
TikTok Sandbox / Content Posting API v2 OAuth & test-publish helper.

Supports both:
- Standard OAuth callback: GET /api/tiktok/callback?code=...&state=...
- Manual paste-back flow (no ngrok/tunnel required!): open auth URL, authorize,
  copy redirected URL containing `?code=...`, and POST it to /api/tiktok/exchange.

Saves TT_ACCESS_TOKEN and TT_REFRESH_TOKEN straight into `.env` and updates
runtime config values without restarting the server.
"""

import re
import secrets
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

import config

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
VIDEO_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
INBOX_VIDEO_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
PHOTO_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/content/init/"
STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
CREATOR_INFO_URL = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"

ENV_FILE = config.BASE_DIR / ".env"


def _persist_env_vars(updates: dict[str, str]) -> None:
    try:
        content = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
        for key, val in updates.items():
            if re.search(rf"(?m)^{re.escape(key)}=", content):
                content = re.sub(rf"(?m)^{re.escape(key)}=.*$", f"{key}={val}", content)
            else:
                content = content.rstrip() + f"\n{key}={val}"
        ENV_FILE.write_text(content.strip() + "\n", encoding="utf-8")
    except OSError:
        # Cloud containers may have read-only filesystems; runtime config stays updated in memory.
        pass


def refresh_access_token() -> dict[str, Any]:
    """Refresh an expired 24-hour TT_ACCESS_TOKEN using TT_REFRESH_TOKEN."""
    if not config.TT_CLIENT_KEY or not config.TT_CLIENT_SECRET or not config.TT_REFRESH_TOKEN:
        raise ValueError("TT_CLIENT_KEY, TT_CLIENT_SECRET, and TT_REFRESH_TOKEN are required to refresh.")
    payload = {
        "client_key": config.TT_CLIENT_KEY,
        "client_secret": config.TT_CLIENT_SECRET,
        "grant_type": "refresh_token",
        "refresh_token": config.TT_REFRESH_TOKEN,
    }
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(TOKEN_URL, data=payload, headers=headers)
        data = resp.json()
    if resp.status_code != 200 or not data.get("access_token"):
        err = data.get("error_description") or data.get("error") or resp.text[:300]
        raise RuntimeError(f"TikTok token refresh failed ({resp.status_code}): {err}")
    config.TT_ACCESS_TOKEN = data["access_token"]
    updates = {"TT_ACCESS_TOKEN": data["access_token"]}
    if data.get("refresh_token"):
        config.TT_REFRESH_TOKEN = data["refresh_token"]
        updates["TT_REFRESH_TOKEN"] = data["refresh_token"]
    _persist_env_vars(updates)
    return {
        "success": True,
        "scope": data.get("scope", ""),
        "expires_in": data.get("expires_in"),
    }


def _post_json_with_token_refresh(
    url: str,
    body: dict[str, Any],
    timeout: float = 30.0,
) -> tuple[httpx.Response, dict[str, Any]]:
    with httpx.Client(timeout=timeout) as client:
        def send() -> tuple[httpx.Response, dict[str, Any]]:
            headers = {
                "Authorization": f"Bearer {config.TT_ACCESS_TOKEN}",
                "Content-Type": "application/json; charset=UTF-8",
            }
            response = client.post(url, headers=headers, json=body)
            return response, response.json()

        response, data = send()
        if response.status_code == 401 and config.TT_REFRESH_TOKEN:
            refresh_access_token()
            response, data = send()
        return response, data


def fetch_creator_info() -> dict[str, Any]:
    """Fetch connected TikTok creator profile & allowed privacy levels (auto-refreshes token if expired)."""
    if not config.TT_ACCESS_TOKEN:
        raise ValueError("TT_ACCESS_TOKEN is not configured yet.")

    def _call() -> tuple[int, dict[str, Any]]:
        headers = {
            "Authorization": f"Bearer {config.TT_ACCESS_TOKEN}",
            "Content-Type": "application/json; charset=UTF-8",
        }
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(CREATOR_INFO_URL, headers=headers, json={})
            return resp.status_code, resp.json()

    status_code, data = _call()
    if status_code == 401 and config.TT_REFRESH_TOKEN:
        refresh_access_token()
        status_code, data = _call()

    if status_code != 200 or data.get("error", {}).get("code") != "ok":
        err_obj = data.get("error", {})
        raise RuntimeError(f"creator_info failed ({status_code}): {err_obj.get('code', '')} {err_obj.get('message', '')}".strip())
    return data.get("data", {})


def get_status() -> dict[str, Any]:
    return {
        "client_key_configured": bool(config.TT_CLIENT_KEY),
        "client_secret_configured": bool(config.TT_CLIENT_SECRET),
        "redirect_uri": config.TT_REDIRECT_URI,
        "access_token_configured": bool(config.TT_ACCESS_TOKEN),
        "refresh_token_configured": bool(config.TT_REFRESH_TOKEN),
        "privacy_level": config.TT_PRIVACY_LEVEL or "SELF_ONLY",
    }


def build_auth_url(redirect_uri: Optional[str] = None, scopes: str = "user.info.basic,video.publish,video.upload") -> dict[str, str]:
    if not config.TT_CLIENT_KEY:
        raise ValueError("TT_CLIENT_KEY is not configured in .env")
    redir = (redirect_uri or config.TT_REDIRECT_URI).strip()
    if not redir:
        raise ValueError("Provide a registered HTTPS redirect_uri (or set TT_REDIRECT_URI in .env).")

    if redirect_uri and redirect_uri.strip() != config.TT_REDIRECT_URI:
        config.TT_REDIRECT_URI = redir
        _persist_env_vars({"TT_REDIRECT_URI": redir})

    state = secrets.token_urlsafe(16)
    params = {
        "client_key": config.TT_CLIENT_KEY,
        "scope": scopes,
        "response_type": "code",
        "redirect_uri": redir,
        "state": state,
    }
    return {
        "auth_url": f"{AUTH_URL}?{urlencode(params)}",
        "redirect_uri": redir,
        "state": state,
        "scopes": scopes,
    }


def extract_code_from_input(code_or_url: str) -> str:
    raw = (code_or_url or "").strip()
    if not raw:
        raise ValueError("Authorization code or redirect URL is required.")
    if "code=" in raw:
        parsed = urlparse(raw)
        qs = parse_qs(parsed.query)
        if "code" in qs and qs["code"]:
            return qs["code"][0]
        # Fallback if user pasted just the query string
        qs = parse_qs(raw.lstrip("?"))
        if "code" in qs and qs["code"]:
            return qs["code"][0]
    return raw


def exchange_code_for_token(code_or_url: str, redirect_uri: Optional[str] = None) -> dict[str, Any]:
    if not config.TT_CLIENT_KEY or not config.TT_CLIENT_SECRET:
        raise ValueError("TT_CLIENT_KEY and TT_CLIENT_SECRET must be configured in .env")
    redir = (redirect_uri or config.TT_REDIRECT_URI).strip()
    if not redir:
        raise ValueError("TT_REDIRECT_URI is required to exchange the code.")

    code = extract_code_from_input(code_or_url)
    payload = {
        "client_key": config.TT_CLIENT_KEY,
        "client_secret": config.TT_CLIENT_SECRET,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redir,
    }
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(TOKEN_URL, data=payload, headers=headers)
        data = resp.json()

    if resp.status_code != 200 or not data.get("access_token"):
        err = data.get("error_description") or data.get("error") or resp.text[:300]
        raise RuntimeError(f"TikTok token exchange failed ({resp.status_code}): {err}")

    access_token = data["access_token"]
    refresh_token = data.get("refresh_token", "")
    config.TT_ACCESS_TOKEN = access_token
    config.TT_REFRESH_TOKEN = refresh_token
    config.TT_REDIRECT_URI = redir

    updates = {
        "TT_ACCESS_TOKEN": access_token,
        "TT_REDIRECT_URI": redir,
    }
    if refresh_token:
        updates["TT_REFRESH_TOKEN"] = refresh_token
    _persist_env_vars(updates)

    return {
        "success": True,
        "open_id": data.get("open_id", ""),
        "scope": data.get("scope", ""),
        "expires_in": data.get("expires_in"),
        "refresh_expires_in": data.get("refresh_expires_in"),
        "message": "TikTok access token saved to .env! Ready to publish.",
    }


def publish_photo_from_url(
    image_url: str,
    title: str,
    description: str,
    hashtags: str = "",
    privacy_level: Optional[str] = None,
) -> dict[str, Any]:
    if not config.TT_ACCESS_TOKEN:
        raise ValueError("TT_ACCESS_TOKEN is not configured yet. Authorize TikTok Sandbox first.")
    if not image_url or not image_url.startswith("https://"):
        raise ValueError("TikTok photo posting requires a public HTTPS direct image URL from a verified domain.")

    caption_parts = [p.strip() for p in (description, hashtags) if p and p.strip()]
    full_desc = "\n\n".join(caption_parts)[:4000]
    body = {
        "post_info": {
            "title": (title or "")[:90],
            "description": full_desc,
            "privacy_level": privacy_level or config.TT_PRIVACY_LEVEL or "SELF_ONLY",
            "disable_comment": False,
            "auto_add_music": True,
        },
        "source_info": {
            "source": "PULL_FROM_URL",
            "photo_cover_index": 0,
            "photo_images": [image_url],
        },
        "post_mode": "DIRECT_POST",
        "media_type": "PHOTO",
    }
    resp, data = _post_json_with_token_refresh(PHOTO_INIT_URL, body)

    if resp.status_code != 200 or data.get("error", {}).get("code") != "ok":
        err = data.get("error", {}).get("message") or resp.text[:300]
        raise RuntimeError(f"TikTok photo post failed ({resp.status_code}): {err}")

    return {
        "success": True,
        "publish_id": data["data"]["publish_id"],
        "privacy_level": body["post_info"]["privacy_level"],
    }


def publish_video_file(
    video_path: str,
    caption: str,
    privacy_level: Optional[str] = None,
) -> dict[str, Any]:
    if not config.TT_ACCESS_TOKEN:
        raise ValueError("TT_ACCESS_TOKEN is not configured yet. Authorize TikTok Sandbox first.")
    p = Path(video_path)
    if not p.exists():
        raise ValueError(f"Video file not found: {video_path}")

    file_size = p.stat().st_size
    body = {
        "post_info": {
            "title": (caption or "")[:2200],
            "privacy_level": privacy_level or config.TT_PRIVACY_LEVEL or "SELF_ONLY",
            "disable_duet": False,
            "disable_comment": False,
            "disable_stitch": False,
        },
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": file_size,
            "chunk_size": file_size,
            "total_chunk_count": 1,
        },
    }
    init_res, init_data = _post_json_with_token_refresh(VIDEO_INIT_URL, body)

    if init_res.status_code != 200 or init_data.get("error", {}).get("code") != "ok":
        err_obj = init_data.get("error", {})
        code = err_obj.get("code", "")
        err = err_obj.get("message") or init_res.text[:300]
        if code == "unaudited_client_can_only_post_to_private_accounts":
            err = f"{code}: Set your TikTok Sandbox test account to 'Private account' in TikTok Settings → Privacy and retry."
        elif code:
            err = f"{code}: {err}"
        raise RuntimeError(f"TikTok video init failed ({init_res.status_code}): {err}")

    publish_id = init_data["data"]["publish_id"]
    upload_url = init_data["data"]["upload_url"]

    with p.open("rb") as fh:
        with httpx.Client(timeout=180.0) as client:
            put_res = client.put(
                upload_url,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(file_size),
                    "Content-Range": f"bytes 0-{file_size - 1}/{file_size}",
                },
                content=fh.read(),
            )
            put_res.raise_for_status()

    return {
        "success": True,
        "publish_id": publish_id,
        "privacy_level": body["post_info"]["privacy_level"],
    }


def publish_video_to_inbox_draft(video_path: str) -> dict[str, Any]:
    """
    Upload a video directly to the creator's TikTok Inbox / Drafts using `video.upload`.
    Works on PUBLIC TikTok accounts (up to 5 pending drafts per 24h on unaudited apps).
    The creator receives an in-app notification in TikTok to add/confirm caption and tap Post.
    """
    if not config.TT_ACCESS_TOKEN:
        raise ValueError("TT_ACCESS_TOKEN is not configured yet. Authorize TikTok Sandbox first.")
    p = Path(video_path)
    if not p.exists():
        raise ValueError(f"Video file not found: {video_path}")

    file_size = p.stat().st_size
    body = {
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": file_size,
            "chunk_size": file_size,
            "total_chunk_count": 1,
        }
    }
    init_res, init_data = _post_json_with_token_refresh(INBOX_VIDEO_INIT_URL, body)

    if init_res.status_code != 200 or init_data.get("error", {}).get("code") != "ok":
        err_obj = init_data.get("error", {})
        code = err_obj.get("code", "")
        err = err_obj.get("message") or init_res.text[:300]
        if code == "scope_not_authorized":
            err = "scope_not_authorized: Re-authorize TikTok with the 'video.upload' scope enabled in TikTok Portal → Scopes."
        elif code == "spam_risk_too_many_pending_share":
            err = "spam_risk_too_many_pending_share: TikTok allows max 5 pending drafts per 24h. Post or clear existing drafts first."
        elif code:
            err = f"{code}: {err}"
        raise RuntimeError(f"TikTok inbox draft init failed ({init_res.status_code}): {err}")

    publish_id = init_data["data"]["publish_id"]
    upload_url = init_data["data"]["upload_url"]

    with p.open("rb") as fh:
        with httpx.Client(timeout=180.0) as client:
            put_res = client.put(
                upload_url,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(file_size),
                    "Content-Range": f"bytes 0-{file_size - 1}/{file_size}",
                },
                content=fh.read(),
            )
            put_res.raise_for_status()

    return {
        "success": True,
        "publish_id": publish_id,
        "privacy_level": "INBOX_DRAFT",
        "message": "Uploaded to TikTok Inbox/Drafts! Open TikTok notifications to finish and post publicly.",
    }


def fetch_publish_status(publish_id: str) -> dict[str, Any]:
    if not config.TT_ACCESS_TOKEN:
        raise ValueError("TT_ACCESS_TOKEN is not configured yet.")
    headers = {
        "Authorization": f"Bearer {config.TT_ACCESS_TOKEN}",
        "Content-Type": "application/json; charset=UTF-8",
    }
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(STATUS_URL, headers=headers, json={"publish_id": publish_id})
        return resp.json()
