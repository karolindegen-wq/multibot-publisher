import config
import tiktok_service


def test_inbox_draft_refreshes_access_token_after_401(tmp_path, monkeypatch):
    video_path = tmp_path / "slideshow.mp4"
    video_path.write_bytes(b"mp4-data")
    monkeypatch.setattr(config, "TT_ACCESS_TOKEN", "expired-access-token")
    monkeypatch.setattr(config, "TT_REFRESH_TOKEN", "refresh-token")
    calls = []

    class FakeResponse:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self.data = data
            self.text = ""

        def json(self):
            return self.data

        def raise_for_status(self):
            assert self.status_code == 200

    responses = [
        FakeResponse(401, {"error": {"code": "access_token_invalid"}}),
        FakeResponse(
            200,
            {
                "error": {"code": "ok"},
                "data": {"publish_id": "draft-id", "upload_url": "https://upload.example"},
            },
        ),
    ]

    class FakeClient:
        def __init__(self, timeout):
            self.timeout = timeout

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url, headers, json):
            calls.append(("POST", url, headers["Authorization"], json))
            return responses.pop(0)

        def put(self, url, headers, content):
            calls.append(("PUT", url, headers["Content-Type"], content))
            return FakeResponse(200, {})

    refreshes = []

    def refresh_access_token():
        refreshes.append(True)
        config.TT_ACCESS_TOKEN = "renewed-access-token"
        return {"success": True}

    monkeypatch.setattr(tiktok_service.httpx, "Client", FakeClient)
    monkeypatch.setattr(tiktok_service, "refresh_access_token", refresh_access_token)

    result = tiktok_service.publish_video_to_inbox_draft(str(video_path))

    assert refreshes == [True]
    assert [call[2] for call in calls if call[0] == "POST"] == [
        "Bearer expired-access-token",
        "Bearer renewed-access-token",
    ]
    assert result["publish_id"] == "draft-id"
    assert result["privacy_level"] == "INBOX_DRAFT"
