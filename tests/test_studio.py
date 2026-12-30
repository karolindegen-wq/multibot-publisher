import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import ai_engine
import config
import database
import guardrails
import sheets_service
import sync_helper
from app import app


def _make_solid_image(path: Path, rgb: tuple[int, int, int]) -> str:
    img = Image.new("RGB", (200, 200), rgb)
    img.save(path, format="PNG")
    return str(path)


def test_google_credentials_loader_uses_render_secret_file(tmp_path, monkeypatch):
    secret_file = tmp_path / "render-secret-credentials.json"
    secret_file.write_text('{"type": "service_account"}', encoding="utf-8")
    monkeypatch.setattr(config, "GOOGLE_CREDS_JSON", "")
    monkeypatch.setattr(config, "GOOGLE_CREDS_FILE", "missing-credentials.json")
    monkeypatch.setattr(config, "GOOGLE_APPLICATION_CREDENTIALS", "")
    monkeypatch.setattr(config, "BASE_DIR", tmp_path / "app")
    monkeypatch.setattr(
        sheets_service, "RENDER_SECRET_CREDENTIALS_FILE", secret_file
    )

    credentials, path = sheets_service._get_creds_dict_or_file()

    assert credentials is None
    assert path == secret_file
    assert sheets_service._has_google_creds()


def test_google_credentials_loader_supports_google_application_credentials(
    tmp_path, monkeypatch
):
    credentials_file = tmp_path / "service-account.json"
    credentials_file.write_text('{"type": "service_account"}', encoding="utf-8")
    monkeypatch.setattr(config, "GOOGLE_CREDS_JSON", "")
    monkeypatch.setattr(config, "GOOGLE_CREDS_FILE", "missing-credentials.json")
    monkeypatch.setattr(
        config, "GOOGLE_APPLICATION_CREDENTIALS", str(credentials_file)
    )
    monkeypatch.setattr(config, "BASE_DIR", tmp_path / "app")

    credentials, path = sheets_service._get_creds_dict_or_file()

    assert credentials is None
    assert path == credentials_file


def test_original_preserved_and_separate_from_ai_versions(tmp_path):
    db = tmp_path / "test.db"
    database.init_db(db)

    p = database.upsert_original_product(
        {
            "post_id": "T-001",
            "platform": "instagram",
            "original_title": "wirless studio headphones",
            "original_description": "matte black headphones, 40hr battery life, price $89.",
            "original_hashtags": "#audio #headphones",
            "original_caption_long": "40hr battery life matte black wireless headphones $89",
        },
        db_path=db,
    )

    gen = ai_engine.generate_content(p, mode="improve_existing", preferred_provider="mock")
    ver = database.save_version(
        p["id"],
        mode=gen["mode"],
        provider=gen["provider"],
        model_name=gen["model_name"],
        title=gen["title"],
        description=gen["description"],
        hashtags=gen["hashtags"],
        caption_long=gen["caption_long"],
        platform_captions=gen["platform_captions"],
        image_analysis=gen["image_analysis"],
        discrepancies=gen["discrepancies"],
        guardrail_notes=gen["guardrail_notes"],
        change_summary=gen["change_summary"],
        approve_for_publishing=False,
        db_path=db,
    )

    detail = database.get_product_detail(p["id"], db_path=db)
    # Original must stay completely untouched
    assert detail["original_title"] == "wirless studio headphones"
    assert detail["original_description"] == "matte black headphones, 40hr battery life, price $89."
    # Draft version saved separately and NOT yet active for publishing
    assert detail["active_source"] == "original"
    assert detail["active_version"] is None
    assert "Wireless" in ver["title"]
    assert "$89" in ver["description"]
    assert set(ver["platform_captions"].keys()) >= {"instagram", "facebook", "twitter", "tiktok", "linkedin", "pinterest"}

    # Approve version -> sync_helper returns approved version automatically
    database.approve_existing_version(p["id"], ver["id"], db_path=db)
    resolved = sync_helper.resolve_publish_payload(
        {"Post_ID": "T-001", "Platform": "instagram", "Content_Title": "wirless studio headphones"},
        db_path=db,
    )
    assert resolved["source"] == "ai_improved"
    assert resolved["title"] == ver["title"]
    assert resolved["version_id"] == ver["id"]

    # Re-syncing from Google Sheets must NOT overwrite active approved version pointer
    database.upsert_original_product(
        {
            "post_id": "T-001",
            "platform": "instagram",
            "original_title": "wirless studio headphones updated",
            "original_description": "matte black headphones, 40hr battery life, price $89.",
            "original_hashtags": "#audio",
            "original_caption_long": "updated",
        },
        db_path=db,
    )
    after_resync = database.get_product_detail(p["id"], db_path=db)
    assert after_resync["original_title"] == "wirless studio headphones updated"
    assert after_resync["active_version_id"] == ver["id"]
    assert after_resync["active_source"] == "ai_improved"


def test_discrepancy_flagged_when_text_conflicts_with_image(tmp_path):
    img_path = _make_solid_image(tmp_path / "blue_jacket.png", (30, 80, 210))
    product = {
        "post_id": "T-002",
        "platform": "facebook",
        "local_image_path": img_path,
        "original_title": "Classic Red Utility Jacket",
        "original_description": "Heavyweight red cotton jacket. $65.",
        "original_hashtags": "#jacket",
        "original_caption_long": "",
    }
    gen = ai_engine.generate_content(product, mode="improve_existing", preferred_provider="mock")
    assert len(gen["discrepancies"]) >= 1
    assert any(d["field"] == "title" and "red" in d["original_value"].lower() for d in gen["discrepancies"])
    # Original wording 'Red' is NOT silently swapped to 'Blue'
    assert "red" in gen["title"].lower()


def test_generate_from_image_and_generate_everything(tmp_path):
    img_path = _make_solid_image(tmp_path / "green_mug.png", (45, 160, 80))
    blank_product = {
        "post_id": "T-003",
        "platform": "pinterest",
        "local_image_path": img_path,
        "original_title": "",
        "original_description": "",
        "original_hashtags": "",
        "original_caption_long": "",
    }
    gen_img = ai_engine.generate_content(blank_product, mode="generate_from_image", preferred_provider="mock")
    assert gen_img["title"]
    assert gen_img["description"]
    assert gen_img["hashtags"].startswith("#")
    assert gen_img["image_analysis"]["dominant_colors"] == ["green"]

    rich_product = {
        **blank_product,
        "original_title": "Stoneware Mug",
        "original_description": "12oz mug, microwave safe, $18.",
    }
    gen_all = ai_engine.generate_content(rich_product, mode="generate_everything", preferred_provider="mock")
    assert "Stoneware Mug" in gen_all["title"]
    assert "$18" in gen_all["description"]
    assert "12oz" in gen_all["description"]


def test_guardrails_detect_invented_and_dropped_facts():
    notes = guardrails.verify_factual_preservation(
        original_title="Canvas Tote Bag",
        original_description="Durable tote bag, 16oz cotton, $25.",
        improved_title="Brand New Canvas Tote Bag",
        improved_description="Durable tote bag, free shipping, only $19.",
        improved_caption_long="Limited stock! 500g capacity.",
        mode="improve_existing",
    )
    types = {n["type"] for n in notes}
    assert "invented_price" in types
    assert "dropped_price" in types
    assert "dropped_spec" in types
    assert "unverified_spec" in types
    assert "unverified_condition" in types
    assert "unverified_availability" in types


def test_sheet_row_mapping_handles_spaces_and_underscores():
    headers = ["Post_ID", "Platform", "Format", "Scheduled_Time", "Status", "Content Title", "Description", "Hashtags", "Caption_Long"]
    row = ["POST-77", "TikTok", "Reel", "2026-12-30 09:00", "PENDING", "My Product", "Specs here", "#tag", "Long cap"]
    mapped = sheets_service.map_sheet_row_to_product(row, headers, row_num=8)
    assert mapped["post_id"] == "POST-77"
    assert mapped["original_title"] == "My Product"
    assert mapped["original_caption_long"] == "Long cap"
    assert mapped["sheet_row_num"] == 8


def test_sheet1_multi_platform_carousel_and_datetime_parsing(monkeypatch):
    import sheet1_scheduler
    from types import SimpleNamespace

    assert sheets_service.split_platforms("tiktok, instagram, Twitter/X") == ["tiktok", "instagram", "twitter"]
    urls = sheets_service.split_media_urls("https://a.com/1.jpg; https://b.com/2.jpg ; ")
    assert urls == ["https://a.com/1.jpg", "https://b.com/2.jpg"]

    headers = ["Scheduled_Time", "Content Title", "Description", "Hashtags", "Image_URL", "Platforms", "Format", "Caption_Long"]
    row = ["12/23/2026 20:30", "Sneaker Carousel", "Two views", "#kicks", "https://a.com/1.jpg; https://b.com/2.jpg", "tiktok, instagram", "Single Image", "Long"]
    mapped = sheets_service.map_sheet_row_to_product(row, headers, row_num=2, tab_name="Sheet1")
    assert mapped["post_id"] == "SHEET1-R2"
    assert mapped["platform"] == "tiktok, instagram"
    assert mapped["format"] == "Carousel"
    assert ";" in mapped["media_direct_url"]

    assert sheet1_scheduler.parse_scheduled_time("12/23/2026 20:30") is not None
    assert sheet1_scheduler.parse_scheduled_time("2026-12-23 20:30") is not None
    assert sheet1_scheduler.parse_scheduled_time("2026-12-24 8:30") is not None
    assert sheet1_scheduler.parse_scheduled_time("invalid-date") is None

    row_headers = ["Scheduled_Time", "Platforms", "Instagram", "Facebook", "Threads", "TikTok"]
    row_values = ["2026-12-23 20:30", "tiktok, instagram, facebook, threads", "", "", "", ""]
    worksheet = SimpleNamespace(
        get_all_values=lambda: [row_headers, row_values],
        title="Sheet1",
    )
    monkeypatch.setattr(sheets_service, "_open_scheduler_worksheet", lambda _: worksheet)
    _, _, due = sheet1_scheduler.fetch_due_sheet1_rows()
    assert due[0]["pending_platforms"] == ["tiktok", "instagram", "facebook", "threads"]


def test_facebook_photo_publish_uses_pages_photos_endpoint(tmp_path, monkeypatch):
    import facebook_service

    image = tmp_path / "photo.jpg"
    image.write_bytes(b"jpeg")
    monkeypatch.setattr(config, "FB_PAGE_ID", "page-123")
    monkeypatch.setattr(config, "FB_PAGE_ACCESS_TOKEN", "page-token")

    class FakeResponse:
        status_code = 200
        is_error = False

        @staticmethod
        def json():
            return {"id": "photo-123", "post_id": "pagepost-123"}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url, **kwargs):
            assert url.endswith("/page-123/photos")
            assert kwargs["data"]["message"] == "caption"
            assert kwargs["data"]["access_token"] == "page-token"
            assert "source" in kwargs["files"]
            return FakeResponse()

    monkeypatch.setattr(facebook_service.httpx, "Client", FakeClient)
    result = facebook_service.publish_photo(str(image), "caption")
    assert result["success"] is True
    assert result["media_id"] == "photo-123"


def test_threads_photo_creates_waits_and_publishes_container(monkeypatch):
    import threads_service

    monkeypatch.setattr(config, "THREADS_USER_ID", "threads-user")
    monkeypatch.setattr(config, "THREADS_ACCESS_TOKEN", "threads-token")

    class FakeResponse:
        status_code = 200
        is_error = False
        text = ""

        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    class FakeClient:
        calls = []

        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url, **kwargs):
            params = kwargs["data"]
            self.calls.append(("post", url, params))
            if url.endswith("/threads_publish"):
                return FakeResponse({"id": "published-123"})
            return FakeResponse({"id": "container-123"})

        def get(self, url, params):
            self.calls.append(("get", url, params))
            return FakeResponse({"status": "FINISHED"})

    monkeypatch.setattr(threads_service.httpx, "Client", FakeClient)
    monkeypatch.setattr(sheets_service, "verify_public_jpeg_url", lambda _url: None)
    result = threads_service.publish_photo("https://example.com/image.jpg", "caption")
    assert result["success"] is True
    assert result["media_id"] == "published-123"
    assert [call[0] for call in FakeClient.calls] == ["post", "get", "post"]


def test_threads_rejects_captions_over_platform_limit(monkeypatch):
    import threads_service

    monkeypatch.setattr(config, "THREADS_USER_ID", "threads-user")
    monkeypatch.setattr(config, "THREADS_ACCESS_TOKEN", "threads-token")
    with pytest.raises(ValueError, match="limited to 500 characters"):
        threads_service.publish_photo("https://example.com/image.jpg", "x" * 501)


def test_api_end_to_end_and_auto_publish_resolution(tmp_path, monkeypatch):
    test_db = tmp_path / "api_test.db"
    monkeypatch.setattr(config, "DB_PATH", test_db)
    database.init_db(test_db)

    client = TestClient(app)
    r = client.post(
        "/api/products",
        json={
            "post_id": "API-01",
            "platform": "twitter",
            "original_title": "beatiful desk lamp",
            "original_description": "adjustable metal desk lamp, 10w led, $45.",
            "original_hashtags": "#desk #lighting",
        },
    )
    assert r.status_code == 200
    pid = r.json()["product"]["id"]

    # Generate AI improved draft
    g = client.post(f"/api/products/{pid}/generate", json={"mode": "improve_existing", "provider": "mock"})
    assert g.status_code == 200
    ver = g.json()["version"]
    assert ver["is_approved"] is False
    assert g.json()["product"]["original_title"] == "beatiful desk lamp"
    assert len(ver["platform_captions"]["twitter"]) <= 280

    # Save & approve edited version
    s = client.post(
        f"/api/products/{pid}/versions/save",
        json={
            "title": "Adjustable Metal Desk Lamp (10W LED)",
            "description": "Adjustable metal desk lamp with 10W LED bulb. Price: $45.",
            "hashtags": "#DeskLamp #Workspace #Lighting",
            "caption_long": "Upgrade your desk lighting with this adjustable 10W LED metal lamp ($45).",
            "platform_captions": ver["platform_captions"],
            "approve_for_publishing": True,
        },
    )
    assert s.status_code == 200
    assert s.json()["product"]["active_source"] == "user_edited"

    # Publish preview resolves automatically to latest saved approved version
    prev = client.get(f"/api/products/{pid}/publish-preview")
    assert prev.status_code == 200
    resolved = prev.json()["resolved"]
    assert resolved["source"] == "user_edited"
    assert resolved["title"] == "Adjustable Metal Desk Lamp (10W LED)"

    # Revert explicitly to original
    rev = client.post(f"/api/products/{pid}/revert-original")
    assert rev.status_code == 200
    assert rev.json()["product"]["active_source"] == "original"
