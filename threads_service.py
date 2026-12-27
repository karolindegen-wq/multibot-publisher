import time
from typing import Any

import httpx

import config

THREADS_API_BASE = "https://graph.threads.net/v1.0"


def get_status() -> dict[str, bool]:
    return {
        "user_id_configured": bool(config.THREADS_USER_ID),
        "access_token_configured": bool(config.THREADS_ACCESS_TOKEN),
        "configured": bool(config.THREADS_USER_ID and config.THREADS_ACCESS_TOKEN),
    }


def _response_error(response: httpx.Response, data: dict[str, Any]) -> str:
    error = data.get("error", {})
    return str(error.get("message") or response.text[:300])


def publish_photo(image_url: str, caption: str) -> dict[str, Any]:
    if not config.THREADS_USER_ID or not config.THREADS_ACCESS_TOKEN:
        raise ValueError("Configure THREADS_USER_ID and THREADS_ACCESS_TOKEN to publish to Threads.")
    if not image_url.startswith("https://"):
        raise ValueError("Threads image publishing requires a publicly reachable HTTPS image URL.")
    if len(caption) > 500:
        raise ValueError(
            f"Threads captions are limited to 500 characters; received {len(caption)}."
        )

    with httpx.Client(timeout=30.0) as client:
        create_response = client.post(
            f"{THREADS_API_BASE}/{config.THREADS_USER_ID}/threads",
            params={
                "media_type": "IMAGE",
                "image_url": image_url,
                "text": caption,
                "access_token": config.THREADS_ACCESS_TOKEN,
            },
        )
        create_data = create_response.json()
        container_id = create_data.get("id")
        if create_response.is_error or not container_id:
            raise RuntimeError(
                f"Threads container creation failed ({create_response.status_code}): "
                f"{_response_error(create_response, create_data)}"
            )

        status_data: dict[str, Any] = {}
        for attempt in range(15):
            status_response = client.get(
                f"{THREADS_API_BASE}/{container_id}",
                params={
                    "fields": "status,error_message",
                    "access_token": config.THREADS_ACCESS_TOKEN,
                },
            )
            status_data = status_response.json()
            if status_response.is_error:
                raise RuntimeError(
                    f"Threads media processing check failed ({status_response.status_code}): "
                    f"{_response_error(status_response, status_data)}"
                )
            status = status_data.get("status")
            if status == "FINISHED":
                break
            if status in ("ERROR", "EXPIRED"):
                raise RuntimeError(
                    f"Threads media processing failed: "
                    f"{status_data.get('error_message') or status}"
                )
            if attempt < 14:
                time.sleep(2)
        else:
            raise TimeoutError("Threads image processing did not finish within 30 seconds.")

        publish_response = client.post(
            f"{THREADS_API_BASE}/{config.THREADS_USER_ID}/threads_publish",
            params={
                "creation_id": container_id,
                "access_token": config.THREADS_ACCESS_TOKEN,
            },
        )
        publish_data = publish_response.json()
        if publish_response.is_error or not publish_data.get("id"):
            raise RuntimeError(
                f"Threads publish failed ({publish_response.status_code}): "
                f"{_response_error(publish_response, publish_data)}"
            )

    return {
        "success": True,
        "platform": "threads",
        "media_id": str(publish_data["id"]),
        "message": "Photo published to Threads.",
    }
