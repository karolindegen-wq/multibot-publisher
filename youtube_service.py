"""YouTube Data API OAuth and video publishing."""

import hashlib
import hmac
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

import config

AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
UPLOAD_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
PRIVACY_STATUSES = {"private", "unlisted", "public"}
SELF_DECLARED_MADE_FOR_KIDS = False
AUTH_STATE_MAX_AGE_SECONDS = 600


def get_redirect_uri() -> str:
    if config.YOUTUBE_REDIRECT_URI:
        return config.YOUTUBE_REDIRECT_URI
    if config.PUBLIC_BASE_URL:
        return f"{config.PUBLIC_BASE_URL}/api/youtube/callback"
    return ""


def get_status() -> dict[str, object]:
    redirect_uri = get_redirect_uri()
    has_client = bool(config.YOUTUBE_CLIENT_ID and config.YOUTUBE_CLIENT_SECRET)
    return {
        "configured": bool(has_client and config.YOUTUBE_REFRESH_TOKEN),
        "can_authorize": bool(has_client and redirect_uri),
        "client_id_configured": bool(config.YOUTUBE_CLIENT_ID),
        "client_secret_configured": bool(config.YOUTUBE_CLIENT_SECRET),
        "refresh_token_configured": bool(config.YOUTUBE_REFRESH_TOKEN),
        "redirect_uri": redirect_uri,
        "default_category_id": config.YOUTUBE_DEFAULT_CATEGORY_ID,
        "default_privacy": config.YOUTUBE_DEFAULT_PRIVACY,
        "self_declared_made_for_kids": SELF_DECLARED_MADE_FOR_KIDS,
    }


def _create_state() -> str:
    timestamp_nonce = f"{int(time.time())}.{secrets.token_urlsafe(24)}"
    signature = hmac.new(
        config.YOUTUBE_CLIENT_SECRET.encode("utf-8"),
        timestamp_nonce.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{timestamp_nonce}.{signature}"


def _validate_state(state: str) -> None:
    try:
        timestamp_text, nonce, signature = state.split(".", 2)
        timestamp = int(timestamp_text)
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Invalid OAuth state. Start the YouTube connection again.") from None

    timestamp_nonce = f"{timestamp_text}.{nonce}"
    expected = hmac.new(
        config.YOUTUBE_CLIENT_SECRET.encode("utf-8"),
        timestamp_nonce.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise ValueError("Invalid OAuth state. Start the YouTube connection again.")
    if timestamp > int(time.time()) + 60 or int(time.time()) - timestamp > AUTH_STATE_MAX_AGE_SECONDS:
        raise ValueError("YouTube authorization expired. Start the connection again.")


def build_auth_url() -> str:
    redirect_uri = get_redirect_uri()
    if not config.YOUTUBE_CLIENT_ID or not config.YOUTUBE_CLIENT_SECRET:
        raise ValueError("Set YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET before connecting YouTube.")
    if not redirect_uri:
        raise ValueError(
            "Set YOUTUBE_REDIRECT_URI or PUBLIC_BASE_URL before connecting YouTube."
        )

    return f"{AUTHORIZATION_ENDPOINT}?{urlencode({
        'client_id': config.YOUTUBE_CLIENT_ID,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': ' '.join(UPLOAD_SCOPES),
        'access_type': 'offline',
        'prompt': 'consent',
        'state': _create_state(),
    })}"


def exchange_code_for_refresh_token(code: str, state: str) -> str:
    if not config.YOUTUBE_CLIENT_ID or not config.YOUTUBE_CLIENT_SECRET:
        raise ValueError("YouTube OAuth client credentials are not configured.")
    redirect_uri = get_redirect_uri()
    if not redirect_uri:
        raise ValueError("YouTube OAuth redirect URI is not configured.")
    _validate_state(state)

    try:
        response = httpx.post(
            TOKEN_ENDPOINT,
            data={
                "code": code,
                "client_id": config.YOUTUBE_CLIENT_ID,
                "client_secret": config.YOUTUBE_CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=30.0,
        )
        response.raise_for_status()
        token_data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(
            "Google could not exchange the authorization code. Verify the OAuth client "
            "and that its redirect URI exactly matches YOUTUBE_REDIRECT_URI."
        ) from exc

    refresh_token = token_data.get("refresh_token")
    if not refresh_token:
        raise RuntimeError(
            "Google did not return a refresh token. Revoke this app's access in your "
            "Google Account and authorize again."
        )
    return str(refresh_token)


def _build_youtube_api():
    if not config.YOUTUBE_REFRESH_TOKEN:
        raise ValueError(
            "Set YOUTUBE_REFRESH_TOKEN after completing YouTube OAuth authorization."
        )
    if not config.YOUTUBE_CLIENT_ID or not config.YOUTUBE_CLIENT_SECRET:
        raise ValueError("YouTube OAuth client credentials are not configured.")

    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    credentials = Credentials(
        token=None,
        refresh_token=config.YOUTUBE_REFRESH_TOKEN,
        token_uri=TOKEN_ENDPOINT,
        client_id=config.YOUTUBE_CLIENT_ID,
        client_secret=config.YOUTUBE_CLIENT_SECRET,
        scopes=UPLOAD_SCOPES,
    )
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def _make_media_upload(video_path: Path):
    from googleapiclient.http import MediaFileUpload

    return MediaFileUpload(
        str(video_path),
        mimetype="video/*",
        chunksize=8 * 1024 * 1024,
        resumable=True,
    )


def publish_video(
    video_path: str | Path,
    title: str,
    description: str = "",
    privacy_status: str | None = None,
    category_id: str | None = None,
) -> dict[str, object]:
    path = Path(video_path)
    if not path.is_file():
        raise ValueError(f"YouTube video file does not exist: {path}")

    safe_title = (title or "").strip()
    if not safe_title:
        raise ValueError("A YouTube video title is required.")
    if len(safe_title) > 100:
        safe_title = safe_title[:100]

    privacy = (privacy_status or config.YOUTUBE_DEFAULT_PRIVACY).strip().lower()
    if privacy not in PRIVACY_STATUSES:
        raise ValueError("YouTube privacy must be private, unlisted, or public.")

    category = str(category_id or config.YOUTUBE_DEFAULT_CATEGORY_ID).strip()
    if not re.fullmatch(r"\d+", category):
        raise ValueError("YouTube category ID must contain digits only.")

    from googleapiclient.errors import HttpError

    youtube = _build_youtube_api()
    body = {
        "snippet": {
            "title": safe_title,
            "description": (description or "")[:5000],
            "categoryId": category,
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": SELF_DECLARED_MADE_FOR_KIDS,
        },
    }
    try:
        uploaded = (
            youtube.videos()
            .insert(
                part="snippet,status",
                body=body,
                media_body=_make_media_upload(path),
                notifySubscribers=False,
            )
            .execute()
        )
    except HttpError as exc:
        raise RuntimeError(
            "YouTube rejected the video upload. Check the API project's upload quota, "
            "OAuth permissions, video format, and privacy settings."
        ) from exc

    video_id = uploaded.get("id")
    if not video_id:
        raise RuntimeError("YouTube completed the upload without returning a video ID.")
    return {
        "success": True,
        "video_id": video_id,
        "video_url": f"https://www.youtube.com/watch?v={video_id}",
        "privacy_status": privacy,
    }
