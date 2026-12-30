from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import database
import config
import media_converter
import sheet1_scheduler
import sheets_service
import sync_helper
import youtube_service
from app import app


def _configure_oauth(monkeypatch):
    monkeypatch.setattr(config, "YOUTUBE_CLIENT_ID", "client-id")
    monkeypatch.setattr(config, "YOUTUBE_CLIENT_SECRET", "client-secret")
    monkeypatch.setattr(
        config,
        "YOUTUBE_REDIRECT_URI",
        "https://studio.example.com/api/youtube/callback",
    )
    monkeypatch.setattr(config, "YOUTUBE_REFRESH_TOKEN", "")


def test_auth_url_requests_offline_youtube_upload_consent(monkeypatch):
    _configure_oauth(monkeypatch)

    query = parse_qs(urlparse(youtube_service.build_auth_url()).query)

    assert query["client_id"] == ["client-id"]
    assert query["redirect_uri"] == ["https://studio.example.com/api/youtube/callback"]
    assert query["scope"] == ["https://www.googleapis.com/auth/youtube.upload"]
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    youtube_service._validate_state(query["state"][0])


def test_invalid_oauth_state_does_not_exchange_code(monkeypatch):
    _configure_oauth(monkeypatch)

    with pytest.raises(ValueError, match="Invalid OAuth state"):
        youtube_service.exchange_code_for_refresh_token("authorization-code", "invalid")


def test_publish_video_sends_metadata_and_returns_watch_url(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "YOUTUBE_REFRESH_TOKEN", "refresh-token")
    video_path = tmp_path / "clip.mp4"
    video_path.write_bytes(b"video")
    captured = {}

    class Request:
        def execute(self):
            return {"id": "video-123"}

    class Videos:
        def insert(self, **kwargs):
            captured.update(kwargs)
            return Request()

    class YouTubeApi:
        def videos(self):
            return Videos()

    monkeypatch.setattr(youtube_service, "_build_youtube_api", lambda: YouTubeApi())
    monkeypatch.setattr(
        youtube_service,
        "_make_media_upload",
        lambda path: ("upload", Path(path).name),
    )

    result = youtube_service.publish_video(
        video_path,
        title="  Example video  ",
        description="description",
        privacy_status="public",
        category_id="22",
    )

    assert result == {
        "success": True,
        "video_id": "video-123",
        "video_url": "https://www.youtube.com/watch?v=video-123",
        "privacy_status": "public",
    }
    assert captured["body"]["snippet"] == {
        "title": "Example video",
        "description": "description",
        "categoryId": "22",
    }
    assert captured["body"]["status"] == {
        "privacyStatus": "public",
        "selfDeclaredMadeForKids": False,
    }
    assert captured["media_body"] == ("upload", "clip.mp4")
    assert youtube_service.get_status()["self_declared_made_for_kids"] is False


def test_publish_video_rejects_invalid_privacy_before_upload(tmp_path, monkeypatch):
    video_path = tmp_path / "clip.mp4"
    video_path.write_bytes(b"video")
    monkeypatch.setattr(
        youtube_service,
        "_build_youtube_api",
        lambda: pytest.fail("API should not be constructed for invalid privacy"),
    )

    with pytest.raises(ValueError, match="privacy"):
        youtube_service.publish_video(video_path, "Example", privacy_status="friends")


def test_youtube_publish_api_converts_product_image_and_uploads(tmp_path, monkeypatch):
    image = tmp_path / "product.jpg"
    image.write_bytes(b"image")
    product = {
        "id": 8,
        "post_id": "POST-8",
        "local_image_path": str(image),
        "media_drive_url": "",
        "media_direct_url": "",
        "original_title": "Product video",
        "original_description": "Product details",
        "original_hashtags": "#product",
        "original_caption_long": "",
        "active_version_id": None,
        "active_source": "original",
    }
    calls = {}
    monkeypatch.setattr(database, "init_db", lambda: None)
    monkeypatch.setattr(database, "get_product_detail", lambda _product_id: product)
    monkeypatch.setattr(database, "log_publish_action", lambda **kwargs: calls.update(log=kwargs))
    monkeypatch.setattr(
        sync_helper,
        "resolve_publish_payload",
        lambda _payload: {
            "title": "Product video",
            "description": "Product details",
            "hashtags": "#product",
            "source": "original",
            "version_id": None,
        },
    )
    monkeypatch.setattr(
        media_converter,
        "photos_to_slideshow_mp4",
        lambda **kwargs: kwargs["output_name"] + ".mp4",
    )
    monkeypatch.setattr(
        youtube_service,
        "publish_video",
        lambda **kwargs: calls.update(upload=kwargs)
        or {"success": True, "video_id": "video-8", "video_url": "https://youtu.be/video-8"},
    )

    response = TestClient(app).post("/api/youtube/publish", json={"product_id": 8})

    assert response.status_code == 200
    assert response.json()["video_id"] == "video-8"
    assert calls["upload"] == {
        "video_path": "youtube_POST-8.mp4",
        "title": "Product video",
        "description": "Product details\n\n#product",
        "privacy_status": None,
    }
    assert calls["log"]["platform"] == "youtube"


def test_sheet1_scheduler_publishes_youtube_slideshow(monkeypatch):
    monkeypatch.setattr(config, "YOUTUBE_DEFAULT_PRIVACY", "public")
    headers = [
        "Scheduled_Time",
        "Platforms",
        "Content Title",
        "Description",
        "Hashtags",
        "Image_URL",
        "Video_URL",
        "Format",
        "YouTube",
        "Journal_Log",
        "Published_URL",
        "Result",
        "Status",
    ]
    values = [
        "2000-01-01 00:00",
        "youtube",
        "Sheet video",
        "Scheduled description",
        "#scheduled",
        "https://cdn.example.com/image.jpg",
        "",
        "Single Image",
        "",
        "",
        "",
        "",
        "",
    ]
    updates = []

    class Worksheet:
        title = "Sheet1"

        def get_all_values(self):
            return [headers, values]

        def update_cell(self, row, column, value):
            updates.append((row, headers[column - 1], value))

    monkeypatch.setattr(sheets_service, "_open_scheduler_worksheet", lambda _tab: Worksheet())
    monkeypatch.setattr(database, "init_db", lambda: None)
    monkeypatch.setattr(database, "log_publish_action", lambda **_kwargs: None)
    monkeypatch.setattr(
        sheet1_scheduler,
        "download_media_url",
        lambda *_args, **_kwargs: "local-image.jpg",
    )
    monkeypatch.setattr(
        sync_helper,
        "resolve_publish_payload",
        lambda _payload: {
            "title": "Sheet video",
            "description": "Scheduled description",
            "hashtags": "#scheduled",
            "platform_caption": "",
            "source": "original",
            "version_id": None,
        },
    )
    monkeypatch.setattr(
        media_converter,
        "photos_to_slideshow_mp4",
        lambda *_args, **_kwargs: "scheduled.mp4",
    )
    upload = {}

    def fake_publish_video(**kwargs):
        upload.update(kwargs)
        return {
            "video_id": "scheduled-123",
            "video_url": "https://www.youtube.com/watch?v=scheduled-123",
            "privacy_status": "public",
        }

    monkeypatch.setattr(youtube_service, "publish_video", fake_publish_video)

    result = sheet1_scheduler.run_sheet1_cycle()

    assert result["results"][0]["outcomes"] == {"youtube": "success"}
    assert upload == {
        "video_path": "scheduled.mp4",
        "title": "Sheet video",
        "description": "Scheduled description\n\n#scheduled",
        "privacy_status": "public",
    }
    assert (
        2,
        "YouTube",
        "success | id=scheduled-123; url=https://www.youtube.com/watch?v=scheduled-123",
    ) in updates
    assert (
        2,
        "Published_URL",
        "https://www.youtube.com/watch?v=scheduled-123",
    ) in updates
