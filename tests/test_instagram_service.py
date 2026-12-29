import sys
from types import SimpleNamespace

import config
import instagram_service
import pytest
import sheets_service


def test_publish_photo_uses_instagram_graph_container_flow(tmp_path, monkeypatch):
    media_path = tmp_path / "photo.jpg"
    media_path.write_bytes(b"test image bytes")
    calls = []

    class FakeResponse:
        is_error = False
        status_code = 200
        text = ""

        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    class FakeClient:
        def __init__(self, timeout):
            assert timeout == 30.0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url, **kwargs):
            calls.append(("POST", url, kwargs))
            if url.endswith("/media"):
                return FakeResponse({"id": "container-id"})
            return FakeResponse({"id": "published-media-id"})

        def get(self, url, **kwargs):
            calls.append(("GET", url, kwargs))
            return FakeResponse({"status_code": "FINISHED"})

    monkeypatch.setattr(config, "INSTAGRAM_ACCOUNT_ID", "test-account")
    monkeypatch.setattr(config, "INSTAGRAM_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(
        config,
        "INSTAGRAM_GRAPH_API_BASE_URL",
        "https://graph.facebook.com/v27.0",
    )
    monkeypatch.setattr(instagram_service.httpx, "Client", FakeClient)
    monkeypatch.setattr(sheets_service, "verify_public_jpeg_url", lambda _url: None)
    monkeypatch.setattr(
        instagram_service,
        "prepare_instagram_jpeg",
        lambda *_args, **_kwargs: str(media_path),
    )

    result = instagram_service.publish_photo(
        str(media_path),
        "test caption",
        image_url="https://cdn.example.com/photo.jpg",
    )

    assert [call[0] for call in calls] == ["POST", "GET", "POST"]
    assert calls[0][1].endswith("/test-account/media")
    assert calls[0][2]["data"] == {
        "image_url": "https://cdn.example.com/photo.jpg",
        "caption": "test caption",
    }
    assert calls[1][1].endswith("/container-id")
    assert calls[1][2]["params"] == {"fields": "status_code"}
    assert calls[2][1].endswith("/test-account/media_publish")
    assert calls[2][2]["data"] == {"creation_id": "container-id"}
    assert result["media_pk"] == "published-media-id"
    assert result["api"] == "instagram_graph"


def test_instagram_graph_carousel_uses_image_child_payloads(monkeypatch):
    calls = []

    class FakeResponse:
        is_error = False
        status_code = 200
        text = ""

        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    class FakeClient:
        def __init__(self, timeout):
            assert timeout == 30.0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url, **kwargs):
            calls.append(("POST", url, kwargs))
            data = kwargs["data"]
            if "image_url" in data:
                return FakeResponse({"id": f"child-{len([c for c in calls if 'image_url' in c[2].get('data', {})])}"})
            if data.get("media_type") == "CAROUSEL":
                return FakeResponse({"id": "carousel-container"})
            return FakeResponse({"id": "published-carousel"})

        def get(self, url, **kwargs):
            calls.append(("GET", url, kwargs))
            return FakeResponse({"status_code": "FINISHED"})

    monkeypatch.setattr(config, "INSTAGRAM_ACCOUNT_ID", "test-account")
    monkeypatch.setattr(config, "INSTAGRAM_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(
        config,
        "INSTAGRAM_GRAPH_API_BASE_URL",
        "https://graph.facebook.com/v27.0",
    )
    monkeypatch.setattr(instagram_service.httpx, "Client", FakeClient)
    verified_urls = []
    monkeypatch.setattr(
        sheets_service,
        "verify_public_jpeg_url",
        lambda url: verified_urls.append(url),
    )
    image_urls = [
        "https://drive.google.com/uc?export=download&id=first",
        "https://drive.google.com/uc?export=download&id=second",
    ]

    result = instagram_service._publish_graph_carousel(image_urls, "caption")

    child_calls = [call for call in calls if call[0] == "POST" and "image_url" in call[2]["data"]]
    assert [call[2]["data"] for call in child_calls] == [
        {"image_url": image_urls[0], "is_carousel_item": "true"},
        {"image_url": image_urls[1], "is_carousel_item": "true"},
    ]
    assert all("media_type" not in call[2]["data"] for call in child_calls)
    parent_call = next(
        call for call in calls
        if call[0] == "POST" and call[2]["data"].get("media_type") == "CAROUSEL"
    )
    assert parent_call[2]["data"] == {
        "media_type": "CAROUSEL",
        "children": "child-1,child-2",
        "caption": "caption",
    }
    assert verified_urls == image_urls
    assert result["media_pk"] == "published-carousel"


def test_instagram_graph_publish_rejects_non_https_image_url(monkeypatch):
    monkeypatch.setattr(config, "INSTAGRAM_ACCOUNT_ID", "test-account")
    monkeypatch.setattr(config, "INSTAGRAM_ACCESS_TOKEN", "test-token")

    with pytest.raises(ValueError, match="publicly reachable HTTPS"):
        instagram_service._publish_graph_image("http://cdn.example.com/photo.jpg", "caption")


def test_instagram_api_status_requires_account_id_and_access_token(monkeypatch):
    monkeypatch.setattr(config, "INSTAGRAM_ACCOUNT_ID", "test-account")
    monkeypatch.setattr(config, "INSTAGRAM_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(config, "IG_SESSION_JSON", "")
    monkeypatch.setattr(config, "IG_SESSION_FILE", "")
    monkeypatch.setattr(config, "DEFAULT_IG_SESSIONS", [])

    status = instagram_service.get_status()

    assert status["account_id_configured"] is True
    assert status["access_token_configured"] is True
    assert status["configured"] is True
    assert status["session_found"] is False

    monkeypatch.setattr(config, "INSTAGRAM_ACCESS_TOKEN", "")
    assert instagram_service.get_status()["configured"] is False


def test_instagram_session_can_load_from_environment_without_file(monkeypatch):
    loaded_settings = {}

    class FakeClient:
        delay_range = None

        def set_country(self, _country):
            pass

        def set_timezone_offset(self, _offset):
            pass

        def set_locale(self, _locale):
            pass

        def private_request(self, *_args, **_kwargs):
            pass

        def set_settings(self, settings):
            loaded_settings.update(settings)

    monkeypatch.setattr(config, "IG_SESSION_JSON", '{"uuids":{"device_id":"test-device"}}')
    monkeypatch.setattr(config, "IG_SESSION_FILE", "")
    monkeypatch.setattr(config, "DEFAULT_IG_SESSIONS", [])
    monkeypatch.setitem(sys.modules, "instagrapi", SimpleNamespace(Client=FakeClient))

    client, source = instagram_service._build_client()

    assert isinstance(client, FakeClient)
    assert source == "IG_SESSION_JSON"
    assert loaded_settings == {"uuids": {"device_id": "test-device"}}
    assert instagram_service.get_status()["session_found"] is True


def test_instagram_connected_requires_successful_live_check(monkeypatch):
    monkeypatch.setattr(config, "IG_SESSION_JSON", '{"cookies":{"sessionid":"test"}}')
    monkeypatch.setattr(config, "IG_SESSION_FILE", "")
    monkeypatch.setattr(config, "DEFAULT_IG_SESSIONS", [])

    account_checks = []

    class FakeClient:
        def account_info(self):
            account_checks.append(True)
            return SimpleNamespace(username="karolindegen2026", full_name="Test Account", pk=123)

    monkeypatch.setattr(
        instagram_service,
        "_build_client",
        lambda: (FakeClient(), "IG_SESSION_JSON"),
    )

    configured = instagram_service.get_status()
    assert account_checks == []

    verified = instagram_service.get_status(verify_live=True)

    assert configured["session_found"] is True
    assert configured["connected"] is False
    assert verified["connected"] is True
    assert verified["username"] == "karolindegen2026"
    assert account_checks == [True]
