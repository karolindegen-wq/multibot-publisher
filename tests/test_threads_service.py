import sheets_service
import threads_service


def test_threads_carousel_sends_image_children_in_order(monkeypatch):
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
            params = kwargs["data"]
            calls.append(("POST", url, params))
            if params.get("is_carousel_item") == "true":
                child_number = len(
                    [call for call in calls if call[2].get("is_carousel_item")]
                )
                return FakeResponse({"id": str(100 + child_number)})
            if params.get("media_type") == "CAROUSEL":
                return FakeResponse({"id": "carousel-container"})
            return FakeResponse({"id": "published-carousel"})

        def get(self, url, **kwargs):
            calls.append(("GET", url, kwargs["params"]))
            return FakeResponse({"status": "FINISHED"})

    monkeypatch.setattr(threads_service.config, "THREADS_USER_ID", "threads-user")
    monkeypatch.setattr(threads_service.config, "THREADS_ACCESS_TOKEN", "test-token")
    monkeypatch.setattr(threads_service.httpx, "Client", FakeClient)
    verified = []
    monkeypatch.setattr(
        sheets_service,
        "verify_public_jpeg_url",
        lambda url: verified.append(url),
    )
    image_urls = ["https://cdn.example.com/one.jpg", "https://cdn.example.com/two.jpg"]

    result = threads_service.publish_carousel(image_urls, "caption")

    child_params = [
        params
        for method, _url, params in calls
        if method == "POST" and params.get("is_carousel_item") == "true"
    ]
    assert child_params == [
        {
            "media_type": "IMAGE",
            "image_url": image_urls[0],
            "is_carousel_item": "true",
            "access_token": "test-token",
        },
        {
            "media_type": "IMAGE",
            "image_url": image_urls[1],
            "is_carousel_item": "true",
            "access_token": "test-token",
        },
    ]
    parent = next(
        params
        for _, url, params in calls
        if url.endswith("/threads") and params.get("media_type") == "CAROUSEL"
    )
    assert parent["children"] == "101,102"
    assert parent["text"] == "caption"
    assert all(
        url.startswith("https://graph.threads.com/v1.0/")
        for method, url, _params in calls
        if method == "POST"
    )
    assert verified == image_urls
    assert result["media_id"] == "published-carousel"
