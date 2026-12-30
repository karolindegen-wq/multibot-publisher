import sheet1_scheduler
import pytest
from fastapi.testclient import TestClient

from app import app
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
from PIL import Image


def _patch_scheduler(monkeypatch, instagram_failure=None, platform_statuses=None):
    headers = [
        "Scheduled_Time",
        "Platforms",
        "Content Title",
        "Description",
        "Hashtags",
        "Image_URL",
        "Format",
        "Caption_Long",
        "Instagram",
        "Facebook",
        "Threads",
        "TikTok",
        "caption_fallback",
        "Journal_Log",
        "Published_URL",
        "Result",
        "Status",
    ]
    values = [
        "2000-01-01 00:00",
        "instagram,facebook,threads,tiktok",
        "This or That?",
        "Vote for your favorite.",
        "#ThisOrThat",
        "https://cdn.example.com/item.jpg",
        "Single Image",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
    ]
    for platform, status in (platform_statuses or {}).items():
        values[headers.index(platform)] = status

    class Worksheet:
        title = "Sheet1"

        def __init__(self):
            self.updates = []

        def get_all_values(self):
            return [headers, values]

        def update_cell(self, row, column, value):
            self.updates.append((row, headers[column - 1], value))

    worksheet = Worksheet()
    calls = []
    monkeypatch.setattr(sheets_service, "_open_scheduler_worksheet", lambda _tab: worksheet)
    monkeypatch.setattr(database, "init_db", lambda: None)
    monkeypatch.setattr(database, "log_publish_action", lambda **kwargs: None)
    monkeypatch.setattr(
        sheet1_scheduler,
        "download_media_url",
        lambda *_args, **_kwargs: "local-item.jpg",
    )
    monkeypatch.setattr(
        sheet1_scheduler,
        "_public_platform_image_url",
        lambda source_url, _image_path, _stem: source_url,
    )
    monkeypatch.setattr(
        sync_helper,
        "resolve_publish_payload",
        lambda payload: {
            "title": payload["Content_Title"],
            "description": payload["Description"],
            "hashtags": payload["Hashtags"],
            "platform_caption": "",
            "source": "original",
            "version_id": None,
        },
    )

    def publish_instagram(*_args, **_kwargs):
        calls.append("instagram")
        if instagram_failure:
            raise RuntimeError(instagram_failure)
        return {"post_url": "https://www.instagram.com/p/test/"}

    monkeypatch.setattr(sheet1_scheduler.instagram_service, "publish_photo", publish_instagram)
    monkeypatch.setattr(
        facebook_service,
        "publish_photo",
        lambda *_args, **_kwargs: calls.append("facebook") or {"media_id": "fb-id"},
    )
    monkeypatch.setattr(
        threads_service,
        "publish_photo",
        lambda *_args, **_kwargs: calls.append("threads") or {"media_id": "threads-id"},
    )
    monkeypatch.setattr(
        media_converter,
        "photos_to_slideshow_mp4",
        lambda *_args, **_kwargs: "item.mp4",
    )
    monkeypatch.setattr(
        tiktok_service,
        "publish_video_to_inbox_draft",
        lambda *_args, **_kwargs: calls.append("tiktok") or {"publish_id": "draft-id"},
    )
    return worksheet, calls


def test_instagram_needs_upgrade_does_not_block_other_platforms(monkeypatch):
    worksheet, calls = _patch_scheduler(
        monkeypatch,
        instagram_failure="ClientNeedsUpgradeError: needs_upgrade",
    )

    result = sheet1_scheduler.run_sheet1_cycle()

    row_result = result["results"][0]
    assert calls == ["instagram", "facebook", "threads", "tiktok"]
    assert row_result["outcomes"] == {
        "instagram": "fail",
        "facebook": "success",
        "threads": "success",
        "tiktok": "success",
    }
    assert row_result["result"] == "partial"
    assert (2, "Status", "partial") in worksheet.updates


def test_publish_log_failure_does_not_block_other_platforms(monkeypatch):
    worksheet, calls = _patch_scheduler(monkeypatch)

    def fail_log(**_kwargs):
        raise RuntimeError("log unavailable")

    monkeypatch.setattr(
        database,
        "log_publish_action",
        fail_log,
    )

    result = sheet1_scheduler.run_sheet1_cycle()

    assert calls == ["instagram", "facebook", "threads", "tiktok"]
    assert result["results"][0]["outcomes"] == {
        "instagram": "success",
        "facebook": "success",
        "threads": "success",
        "tiktok": "success",
    }
    assert "instagram=publish_log_fail (log unavailable)" in result["results"][0]["journal"]


def test_skip_platforms_skips_instagram_without_marking_it_success(monkeypatch):
    worksheet, calls = _patch_scheduler(monkeypatch)

    result = sheet1_scheduler.run_sheet1_cycle(skip_platforms={"instagram"})

    row_result = result["results"][0]
    assert calls == ["facebook", "threads", "tiktok"]
    assert row_result["outcomes"] == {
        "instagram": "skipped",
        "facebook": "success",
        "threads": "success",
        "tiktok": "success",
    }
    assert row_result["skipped_platforms"] == ["instagram"]
    assert row_result["result"] == "partial"
    assert not any(update[1] == "Instagram" for update in worksheet.updates)
    assert (2, "Status", "partial") in worksheet.updates


def test_skip_only_row_is_reported_without_changing_sheet(monkeypatch):
    worksheet, calls = _patch_scheduler(monkeypatch)

    result = sheet1_scheduler.run_sheet1_cycle(
        allowed_platforms={"instagram"},
        skip_platforms={"instagram"},
    )

    row_result = result["results"][0]
    assert calls == []
    assert row_result["outcomes"] == {"instagram": "skipped"}
    assert row_result["result"] == "skipped"
    assert worksheet.updates == []


def test_targeted_failure_keeps_overall_status_partial(monkeypatch):
    worksheet, _calls = _patch_scheduler(
        monkeypatch,
        platform_statuses={
            "Instagram": "success",
            "Facebook": "fail",
            "Threads": "success",
        },
    )

    def fail_tiktok(*_args, **_kwargs):
        raise RuntimeError("TikTok test account is not private.")

    monkeypatch.setattr(tiktok_service, "publish_video_to_inbox_draft", fail_tiktok)
    result = sheet1_scheduler.run_sheet1_cycle(
        allowed_platforms={"tiktok"},
        target_row_num=2,
    )

    row_result = result["results"][0]
    assert row_result["outcomes"] == {"tiktok": "fail"}
    assert row_result["result"] == "partial"
    assert (2, "Result", "partial") in worksheet.updates
    assert (2, "Status", "partial") in worksheet.updates


def test_fetch_due_sheet1_rows_can_target_one_sheet_row(monkeypatch):
    headers = ["Scheduled_Time", "Platforms", "Content Title", "Image_URL"]
    values = [
        ["2000-01-01 00:00", "instagram", "Row 2", "https://cdn.example.com/2.jpg"],
        ["2000-01-01 00:00", "instagram", "Row 3", "https://cdn.example.com/3.jpg"],
    ]

    class Worksheet:
        def get_all_values(self):
            return [headers, *values]

    monkeypatch.setattr(sheets_service, "_open_scheduler_worksheet", lambda _tab: Worksheet())

    _worksheet, _columns, due = sheet1_scheduler.fetch_due_sheet1_rows(target_row_num=3)

    assert len(due) == 1
    assert due[0]["row_num"] == 3
    assert due[0]["title"] == "Row 3"


def test_run_due_api_accepts_skip_platforms(monkeypatch):
    captured = {}

    def fake_run_sheet1_cycle(**kwargs):
        captured.update(kwargs)
        return {"dry_run": kwargs["dry_run"]}

    monkeypatch.setattr(sheet1_scheduler, "run_sheet1_cycle", fake_run_sheet1_cycle)
    response = TestClient(app).post(
        "/api/sheet1/run-due",
        json={"dry_run": True, "skip_platforms": ["instagram"]},
    )

    assert response.status_code == 200
    assert captured["skip_platforms"] == {"instagram"}
    assert captured["target_row_num"] is None


def test_run_due_api_accepts_row_number_filter(monkeypatch):
    captured = {}

    def fake_run_sheet1_cycle(**kwargs):
        captured.update(kwargs)
        return {"dry_run": kwargs["dry_run"]}

    monkeypatch.setattr(sheet1_scheduler, "run_sheet1_cycle", fake_run_sheet1_cycle)
    response = TestClient(app).post(
        "/api/sheet1/run-due",
        json={"dry_run": True, "row_num": 6},
    )

    assert response.status_code == 200
    assert captured["target_row_num"] == 6


def test_run_due_api_rejects_unknown_skip_platform(monkeypatch):
    monkeypatch.setattr(
        sheet1_scheduler,
        "run_sheet1_cycle",
        lambda **_kwargs: {"unexpected": True},
    )
    response = TestClient(app).post(
        "/api/sheet1/run-due",
        json={"dry_run": True, "skip_platforms": ["not-a-platform"]},
    )

    assert response.status_code == 400


def test_split_media_urls_trims_discards_empty_and_preserves_direct_urls():
    urls = sheets_service.split_media_urls(
        " https://drive.google.com/uc?export=download&id=drive-id ; "
        " https://cdn.example.com/image.jpg ; ; "
    )

    assert urls == [
        "https://drive.google.com/uc?export=download&id=drive-id",
        "https://cdn.example.com/image.jpg",
    ]


def test_split_media_urls_keeps_single_url_backward_compatible():
    url = "https://cdn.example.com/image.png"

    assert sheets_service.split_media_urls(url) == [url]


def test_split_media_urls_resolves_filename_against_public_base(monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://publisher.example.com")

    assert sheets_service.split_media_urls("b6d9d3d66daa9da9ed3b01a2925ea09f.jpg") == [
        "https://publisher.example.com/api/sheet1/media/"
        "b6d9d3d66daa9da9ed3b01a2925ea09f.jpg"
    ]


def test_split_media_urls_converts_drive_share_links():
    assert sheets_service.split_media_urls(
        "https://drive.google.com/file/d/file-id/view?usp=sharing;"
        "https://drive.google.com/open?id=open-id"
    ) == [
        "https://drive.google.com/uc?export=download&id=file-id",
        "https://drive.google.com/uc?export=download&id=open-id",
    ]


def test_verify_public_jpeg_url_requires_200_jpeg_bytes(monkeypatch):
    class FakeResponse:
        status_code = 200
        headers = {"content-type": "image/jpeg; charset=binary"}
        content = b"\xff\xd8jpeg"

    class FakeClient:
        def __init__(self, timeout, follow_redirects):
            assert timeout == 30.0
            assert follow_redirects is True

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, url):
            assert url == "https://cdn.example.com/photo.jpg"
            return FakeResponse()

    monkeypatch.setattr(sheets_service.httpx, "Client", FakeClient)

    assert sheets_service.verify_public_jpeg_url("https://cdn.example.com/photo.jpg") is None


def test_verify_public_jpeg_url_rejects_non_jpeg_content(monkeypatch):
    class FakeResponse:
        status_code = 200
        headers = {"content-type": "image/png"}
        content = b"\x89PNG\r\n"

    class FakeClient:
        def __init__(self, timeout, follow_redirects):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, _url):
            return FakeResponse()

    monkeypatch.setattr(sheets_service.httpx, "Client", FakeClient)

    with pytest.raises(ValueError, match="image/jpeg"):
        sheets_service.verify_public_jpeg_url("https://cdn.example.com/photo.png")


def test_public_platform_image_url_uses_verified_drive_jpeg(monkeypatch):
    verified = []
    monkeypatch.setattr(
        sheets_service,
        "verify_public_jpeg_url",
        lambda url: verified.append(url),
    )

    source_url = "https://drive.google.com/uc?export=download&id=drive-id"

    assert sheet1_scheduler._public_platform_image_url(
        source_url, "unused.jpg", "row2_slide_1"
    ) == source_url
    assert verified == [source_url]


def test_tiktok_caption_fallback_keeps_inline_hashtags_without_duplicates():
    fallback = sheet1_scheduler._format_tiktok_caption_fallback(
        {
            "platform_caption": "New release #Launch",
            "caption_long": "",
            "title": "Ignored title",
            "description": "Ignored description",
            "hashtags": "#Launch #Style",
        }
    )

    assert fallback == "New release #Launch #Style"


def test_public_sheet1_media_endpoint_serves_jpeg(tmp_path, monkeypatch):
    media = tmp_path / "asset.jpg"
    Image.new("RGB", (2, 2), "white").save(media, format="JPEG")
    monkeypatch.setattr(sheet1_scheduler, "TEMP_MEDIA_DIR", tmp_path)

    response = TestClient(app).get("/api/sheet1/media/asset.jpg")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content.startswith(b"\xff\xd8")


def test_multi_image_row_hands_carousel_and_slideshow_to_platforms(monkeypatch):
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
        "Instagram",
        "Facebook",
        "Threads",
        "TikTok",
        "caption_fallback",
        "YouTube",
        "Journal_Log",
        "Published_URL",
        "Result",
        "Status",
    ]
    values = [
        "2000-01-01 00:00",
        "instagram,facebook,threads,tiktok,youtube",
        "Carousel test",
        "Description",
        "#carousel",
        "https://cdn.example.com/first.jpg; https://cdn.example.com/second.jpg;",
        "",
        "Carousel",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
    ]
    row_by_header = dict(zip(headers, values))
    headers.reverse()
    values = [row_by_header[header] for header in headers]

    class Worksheet:
        title = "Sheet1"

        def __init__(self):
            self.updates = []

        def get_all_values(self):
            return [headers, values]

        def update_cell(self, row, column, value):
            self.updates.append((row, headers[column - 1], value))

    worksheet = Worksheet()
    monkeypatch.setattr(sheets_service, "_open_scheduler_worksheet", lambda _tab: worksheet)
    monkeypatch.setattr(database, "init_db", lambda: None)
    monkeypatch.setattr(database, "log_publish_action", lambda **_kwargs: None)
    downloaded = []
    monkeypatch.setattr(
        sheet1_scheduler,
        "download_media_url",
        lambda url, _stem, **_kwargs: downloaded.append(url) or f"{len(downloaded)}.jpg",
    )
    monkeypatch.setattr(
        sheet1_scheduler,
        "_public_platform_image_url",
        lambda source_url, _image_path, _stem: source_url,
    )
    monkeypatch.setattr(
        sync_helper,
        "resolve_publish_payload",
        lambda payload: {
            "title": payload["Content_Title"],
            "description": payload["Description"],
            "hashtags": payload["Hashtags"],
            "platform_caption": "",
            "source": "original",
            "version_id": None,
        },
    )
    handoffs = {}
    monkeypatch.setattr(
        instagram_service,
        "publish_carousel",
        lambda image_paths, _caption, **kwargs: handoffs.update(
            instagram=(image_paths, kwargs["image_urls"])
        ) or {"media_pk": "ig-id", "post_url": "https://instagram.example/post"},
    )
    monkeypatch.setattr(
        facebook_service,
        "publish_carousel",
        lambda image_paths, _caption: handoffs.update(facebook=image_paths)
        or {"media_id": "fb-id", "post_url": "https://facebook.example/post"},
    )
    monkeypatch.setattr(
        threads_service,
        "publish_carousel",
        lambda image_urls, _caption: handoffs.update(threads=image_urls)
        or {"media_id": "threads-id"},
    )

    def fake_slideshow(image_paths, **kwargs):
        handoffs.setdefault("slideshows", []).append(
            (image_paths, kwargs["output_name"])
        )
        return f"{kwargs['output_name']}.mp4"

    monkeypatch.setattr(media_converter, "photos_to_slideshow_mp4", fake_slideshow)
    monkeypatch.setattr(
        tiktok_service,
        "publish_video_to_inbox_draft",
        lambda path: handoffs.update(tiktok=path) or {"publish_id": "tt-id"},
    )

    def fake_youtube_publish(**kwargs):
        handoffs["youtube"] = kwargs
        return {
            "video_id": "yt-id",
            "video_url": "https://youtube.example/watch/yt-id",
            "privacy_status": kwargs["privacy_status"],
        }

    monkeypatch.setattr(youtube_service, "publish_video", fake_youtube_publish)

    result = sheet1_scheduler.run_sheet1_cycle()

    image_urls = [
        "https://cdn.example.com/first.jpg",
        "https://cdn.example.com/second.jpg",
    ]
    image_paths = ["1.jpg", "2.jpg"]
    assert downloaded == image_urls
    assert handoffs["instagram"] == (image_paths, image_urls)
    assert handoffs["facebook"] == image_paths
    assert handoffs["threads"] == image_urls
    assert handoffs["slideshows"] == [
        (image_paths, "SHEET1-R2"),
        (image_paths, "youtube_SHEET1-R2"),
    ]
    assert handoffs["youtube"]["privacy_status"] == "public"
    assert result["results"][0]["outcomes"] == {
        "instagram": "success",
        "facebook": "success",
        "threads": "success",
        "tiktok": "success",
        "youtube": "success",
    }
    assert (
        2,
        "caption_fallback",
        "Carousel test\n\nDescription #carousel",
    ) in worksheet.updates
    written = {column: value for _, column, value in worksheet.updates}
    for column, identifier in (
        ("Instagram", "ig-id"),
        ("Facebook", "fb-id"),
        ("Threads", "threads-id"),
        ("TikTok", "tt-id"),
        ("YouTube", "yt-id"),
    ):
        assert f"id={identifier}" in written[column]
    assert written["Result"] == "success"
    assert written["Status"] == "published"
    assert "youtube.example/watch/yt-id" in written["Published_URL"]
    assert "youtube=success" in written["Journal_Log"]
