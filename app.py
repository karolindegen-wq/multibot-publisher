from contextlib import asynccontextmanager
import shutil
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import ai_engine
import config
import database
import facebook_service
import guardrails
import instagram_service
import media_converter
import seed_data
import sheet1_scheduler
import sheets_service
import sync_helper
import threads_service
import tiktok_service
import youtube_service

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    database.init_db()
    yield


app = FastAPI(title="AI Caption Studio", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ProductCreateRequest(BaseModel):
    post_id: str = Field(..., min_length=1)
    platform: str = "instagram"
    format: str = "Post"
    scheduled_time: str = ""
    sheet_status: str = "PENDING"
    media_drive_url: str = ""
    media_direct_url: str = ""
    original_title: str = ""
    original_description: str = ""
    original_hashtags: str = ""
    original_caption_long: str = ""


class GenerateRequest(BaseModel):
    mode: str = Field(..., pattern="^(improve_existing|generate_from_image|generate_everything)$")
    provider: Optional[str] = None


class SaveVersionRequest(BaseModel):
    title: str = ""
    description: str = ""
    hashtags: str = ""
    caption_long: str = ""
    platform_captions: dict[str, str] = Field(default_factory=dict)
    image_analysis: dict[str, Any] = Field(default_factory=dict)
    discrepancies: list[dict[str, Any]] = Field(default_factory=list)
    change_summary: str = "Manual edit saved in AI Caption Studio"
    approve_for_publishing: bool = False


class PushSheetRequest(BaseModel):
    overwrite_original: bool = False


@app.get("/", response_class=HTMLResponse)
def serve_ui():
    index_file = STATIC_DIR / "index.html"
    return index_file.read_text(encoding="utf-8")


@app.get("/api/status")
def get_status():
    return {
        "ai_provider_configured": config.AI_PROVIDER,
        "ai_provider_active": config.resolve_active_provider(),
        "gemini_configured": bool(config.GEMINI_API_KEY),
        "openai_configured": bool(config.OPENAI_API_KEY),
        "gemini_model": config.GEMINI_MODEL,
        "openai_model": config.OPENAI_MODEL,
        "sheet_name": config.SHEET_NAME,
        "scheduler_tab": config.SCHEDULER_TAB,
        "header_row": config.HEADER_ROW,
        "creds_file_exists": sheets_service._has_google_creds(),
        "public_base_url": config.PUBLIC_BASE_URL,
        "db_path": str(config.DB_PATH),
        "platforms": [
            {"key": k, "label": label, "max_chars": max_c}
            for k, label, max_c in config.SUPPORTED_PLATFORMS
        ],
    }


@app.get("/api/products")
def api_list_products(filter: str = Query("all")):
    items = database.list_products()
    if filter == "discrepancy":
        items = [i for i in items if i.get("latest_has_discrepancy") or i.get("active_has_discrepancy")]
    elif filter == "approved":
        items = [i for i in items if i.get("active_source") in ("ai_improved", "user_edited")]
    elif filter == "missing":
        items = [i for i in items if i.get("missing_original")]
    elif filter == "original":
        items = [i for i in items if i.get("active_source") == "original"]
    return {"products": items}


@app.post("/api/products")
def api_create_product(req: ProductCreateRequest):
    try:
        product = database.upsert_original_product(req.model_dump())
        return {"product": product}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/products/{product_id}")
def api_get_product(product_id: int):
    product = database.get_product_detail(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return {"product": product}


@app.get("/api/sheet1/media/{filename}")
def api_get_sheet1_media(filename: str):
    if Path(filename).name != filename or not filename.lower().endswith(".jpg"):
        raise HTTPException(status_code=404, detail="Media not found")
    media_path = (sheet1_scheduler.TEMP_MEDIA_DIR / filename).resolve()
    if media_path.parent != sheet1_scheduler.TEMP_MEDIA_DIR.resolve() or not media_path.is_file():
        raise HTTPException(status_code=404, detail="Media not found")
    return FileResponse(media_path, media_type="image/jpeg")


@app.get("/api/products/{product_id}/image")
def api_get_product_image(product_id: int):
    product = database.get_product_detail(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    # 1. Local uploaded or already-cached Drive image
    img_path = product.get("local_image_path") or ""
    if img_path and Path(img_path).exists():
        return FileResponse(img_path)

    # 2. Fetch & cache Google Drive image via credentials.json
    if product.get("media_drive_url"):
        cached = sheets_service.cache_drive_image_to_disk(product)
        if cached and Path(cached).exists():
            return FileResponse(cached)

    # 3. Direct image URL (supports semicolon-separated carousel URLs — previews first slide)
    direct_urls = sheets_service.split_media_urls(product.get("media_direct_url", ""))
    direct = direct_urls[0] if direct_urls else ""
    if direct.startswith(("http://", "https://")):
        return RedirectResponse(url=direct)

    raise HTTPException(status_code=404, detail="No image available for this product (check Drive URL or upload an image).")


@app.post("/api/products/{product_id}/image")
async def api_upload_product_image(product_id: int, file: UploadFile = File(...)):
    product = database.get_product_detail(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    ext = Path(file.filename or "image.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        raise HTTPException(status_code=400, detail="Unsupported image format. Use PNG, JPG, WEBP, or GIF.")

    safe_post_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in product["post_id"])
    dest = config.UPLOAD_DIR / f"{safe_post_id}_{product_id}{ext}"
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)

    database.update_product_image(product_id, str(dest))
    return {"product": database.get_product_detail(product_id), "image_path": str(dest)}


@app.post("/api/products/{product_id}/generate")
def api_generate(product_id: int, req: GenerateRequest):
    product = database.get_product_detail(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    generated = ai_engine.generate_content(
        product=product,
        mode=req.mode,
        preferred_provider=req.provider,
    )
    version = database.save_version(
        product_id=product_id,
        mode=generated["mode"],
        provider=generated["provider"],
        model_name=generated["model_name"],
        title=generated["title"],
        description=generated["description"],
        hashtags=generated["hashtags"],
        caption_long=generated["caption_long"],
        platform_captions=generated["platform_captions"],
        image_analysis=generated["image_analysis"],
        discrepancies=generated["discrepancies"],
        guardrail_notes=generated["guardrail_notes"],
        change_summary=generated["change_summary"],
        approve_for_publishing=False,  # Never auto-overwrite active/original without explicit save/approve
    )
    return {
        "version": version,
        "product": database.get_product_detail(product_id),
        "fallback_error": generated.get("fallback_error", ""),
    }


@app.post("/api/products/{product_id}/versions/save")
def api_save_manual_version(product_id: int, req: SaveVersionRequest):
    product = database.get_product_detail(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    guardrail_notes = guardrails.verify_factual_preservation(
        original_title=product.get("original_title", ""),
        original_description=product.get("original_description", ""),
        improved_title=req.title,
        improved_description=req.description,
        improved_caption_long=req.caption_long,
        mode="manual_edit",
    )

    version = database.save_version(
        product_id=product_id,
        mode="manual_edit",
        provider="user",
        model_name="manual-editor",
        title=req.title,
        description=req.description,
        hashtags=req.hashtags,
        caption_long=req.caption_long,
        platform_captions=req.platform_captions,
        image_analysis=req.image_analysis,
        discrepancies=req.discrepancies,
        guardrail_notes=guardrail_notes,
        change_summary=req.change_summary,
        approve_for_publishing=req.approve_for_publishing,
    )
    return {
        "version": version,
        "product": database.get_product_detail(product_id),
    }


@app.post("/api/products/{product_id}/versions/{version_id}/approve")
def api_approve_version(product_id: int, version_id: int):
    try:
        product = database.approve_existing_version(product_id, version_id)
        return {"product": product}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/products/{product_id}/revert-original")
def api_revert_original(product_id: int):
    try:
        product = database.revert_to_original(product_id)
        return {"product": product}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/products/{product_id}/publish-preview")
def api_publish_preview(product_id: int):
    product = database.get_product_detail(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    resolved = sync_helper.resolve_publish_payload(
        {
            "Post_ID": product["post_id"],
            "Platform": product["platform"],
            "Content_Title": product["original_title"],
            "Description": product["original_description"],
            "Hashtags": product["original_hashtags"],
            "Caption_Long": product["original_caption_long"],
        },
        log_access=False,
    )
    return {"resolved": resolved}


@app.get("/api/sheets/tabs")
def api_list_sheet_tabs():
    try:
        return {"tabs": sheets_service.list_sheet_tabs(), "default_tab": config.SCHEDULER_TAB}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/sheets/sync")
def api_sync_sheets(tab: Optional[str] = Query(None)):
    try:
        return sheets_service.sync_from_google_sheet(tab_name=tab)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/products/{product_id}/push-sheet")
def api_push_sheet(product_id: int, req: PushSheetRequest):
    try:
        return sheets_service.push_active_version_to_sheet(
            product_id=product_id,
            overwrite_original=req.overwrite_original,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/demo/seed")
def api_seed_demo():
    created = seed_data.load_demo_products()
    return {"seeded": created, "products": database.list_products()}


@app.get("/api/logs")
def api_get_logs(limit: int = Query(30, ge=1, le=200)):
    return {"logs": database.get_publishing_logs(limit=limit)}


@app.get("/api/youtube/status")
def api_youtube_status():
    return youtube_service.get_status()


@app.post("/api/youtube/auth-url")
def api_youtube_auth_url():
    try:
        return {"auth_url": youtube_service.build_auth_url()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/youtube/callback", response_class=HTMLResponse)
def api_youtube_callback(
    code: str = Query(""),
    state: str = Query(""),
    error: str = Query(""),
):
    from html import escape

    if error or not code:
        message = "YouTube authorization was cancelled or did not return an authorization code."
        return HTMLResponse(
            f"<h2>YouTube connection not completed</h2><p>{escape(message)}</p>",
            status_code=400,
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )
    try:
        refresh_token = youtube_service.exchange_code_for_refresh_token(code, state)
    except (RuntimeError, ValueError) as exc:
        return HTMLResponse(
            f"<h2>YouTube connection failed</h2><p>{escape(str(exc))}</p>",
            status_code=400,
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    return HTMLResponse(
        "<h2>YouTube authorization complete</h2>"
        "<p>Copy this refresh token into the Render environment variable "
        "<code>YOUTUBE_REFRESH_TOKEN</code>, save, and redeploy. Treat it as a password.</p>"
        f"<pre>{escape(refresh_token)}</pre>"
        "<p>This page is not cached. You can close it after saving the token.</p>",
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


class YouTubePublishRequest(BaseModel):
    product_id: int
    privacy_status: Optional[str] = None


@app.post("/api/youtube/publish")
def api_youtube_publish(req: YouTubePublishRequest):
    product = database.get_product_detail(req.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    try:
        resolved = sync_helper.resolve_publish_payload(
            {
                "Post_ID": product["post_id"],
                "Platform": "youtube",
                "Content_Title": product["original_title"],
                "Description": product["original_description"],
                "Hashtags": product["original_hashtags"],
                "Caption_Long": product["original_caption_long"],
            }
        )
        direct_urls = sheets_service.split_media_urls(product.get("media_direct_url", ""))
        image_paths: list[str] = []
        if len(direct_urls) > 1:
            for idx, url in enumerate(direct_urls, start=1):
                image_paths.append(
                    sheet1_scheduler.download_media_url(
                        url, f"yt_ui_{product['id']}_{idx}", expect_video=False
                    )
                )
        else:
            image_path = product.get("local_image_path") or ""
            if not image_path or not Path(image_path).is_file():
                if product.get("media_drive_url"):
                    image_path = sheets_service.cache_drive_image_to_disk(product) or ""
            if (not image_path or not Path(image_path).is_file()) and direct_urls:
                image_path = sheet1_scheduler.download_media_url(
                    direct_urls[0], f"yt_ui_{product['id']}_1", expect_video=False
                )
                database.update_product_image(product["id"], image_path)
            if image_path and Path(image_path).is_file():
                image_paths.append(image_path)

        if not image_paths:
            raise HTTPException(
                status_code=400,
                detail="No product image found. YouTube publishing needs a video; add a video in Sheet1 Video_URL for scheduled uploads.",
            )

        video_path = media_converter.photos_to_slideshow_mp4(
            image_paths=image_paths,
            output_name=f"youtube_{product['post_id']}",
            seconds_per_slide=3 if len(image_paths) > 1 else 5,
        )
        title = (resolved.get("title") or product["post_id"]).strip()[:100]
        description = "\n\n".join(
            part.strip()
            for part in (resolved.get("description", ""), resolved.get("hashtags", ""))
            if part and part.strip()
        )[:5000]
        result = youtube_service.publish_video(
            video_path=video_path,
            title=title,
            description=description,
            privacy_status=req.privacy_status,
        )
        database.log_publish_action(
            post_id=product["post_id"],
            version_id=resolved.get("version_id"),
            source_used=resolved.get("source", "original"),
            platform="youtube",
            resolved_title=title,
            action="published_youtube_video",
            details=str(result.get("video_url", "")),
        )
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --- TikTok Sandbox OAuth & Publishing ---

class TikTokAuthUrlRequest(BaseModel):
    redirect_uri: Optional[str] = None
    scopes: str = "user.info.basic,video.publish,video.upload"


class TikTokExchangeRequest(BaseModel):
    code_or_url: str
    redirect_uri: Optional[str] = None


class TikTokPublishRequest(BaseModel):
    product_id: Optional[int] = None
    media_type: str = Field("photo_as_video", pattern="^(photo_as_video|inbox_draft|photo|video)$")
    media_url: str = ""
    video_path: str = ""
    title: str = ""
    description: str = ""
    hashtags: str = ""
    privacy_level: Optional[str] = None
    duration_seconds: int = Field(5, ge=2, le=30)


@app.get("/api/tiktok/status")
def api_tiktok_status():
    st = tiktok_service.get_status()
    st["default_redirect_uri"] = (
        f"{config.PUBLIC_BASE_URL}/api/tiktok/callback"
        if config.PUBLIC_BASE_URL
        else (config.TT_REDIRECT_URI or "")
    )
    return st


@app.get("/api/tiktok/creator-info")
def api_tiktok_creator_info():
    try:
        return {"creator": tiktok_service.fetch_creator_info()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/tiktok/auth-url")
def api_tiktok_auth_url(req: TikTokAuthUrlRequest):
    try:
        return tiktok_service.build_auth_url(redirect_uri=req.redirect_uri, scopes=req.scopes)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/tiktok/callback")
def api_tiktok_callback(code: str = Query(""), error: str = Query(""), state: str = Query("")):
    if error or not code:
        return RedirectResponse(url=f"/?tiktok=error&msg={error or 'missing_code'}")
    try:
        tiktok_service.exchange_code_for_token(code)
        return RedirectResponse(url="/?tiktok=connected")
    except Exception as exc:
        from urllib.parse import quote
        return RedirectResponse(url=f"/?tiktok=error&msg={quote(str(exc)[:180])}")


@app.post("/api/tiktok/exchange")
def api_tiktok_exchange(req: TikTokExchangeRequest):
    try:
        return tiktok_service.exchange_code_for_token(req.code_or_url, redirect_uri=req.redirect_uri)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/tiktok/publish")
def api_tiktok_publish(req: TikTokPublishRequest):
    try:
        title = req.title
        desc = req.description
        tags = req.hashtags
        media_url = req.media_url
        product = None
        if req.product_id is not None:
            product = database.get_product_detail(req.product_id)
            if not product:
                raise HTTPException(status_code=404, detail="Product not found")
            resolved = sync_helper.resolve_publish_payload(
                {
                    "Post_ID": product["post_id"],
                    "Platform": "tiktok",
                    "Content_Title": product["original_title"],
                    "Description": product["original_description"],
                    "Hashtags": product["original_hashtags"],
                    "Caption_Long": product["original_caption_long"],
                }
            )
            title = title or resolved["title"]
            desc = desc or resolved["platform_caption"] or resolved["description"]
            tags = tags or resolved["hashtags"]
            media_url = media_url or product.get("media_direct_url", "")

        if req.media_type == "photo":
            return tiktok_service.publish_photo_from_url(
                image_url=media_url,
                title=title,
                description=desc,
                hashtags=tags,
                privacy_level=req.privacy_level,
            )

        video_path = req.video_path
        if req.media_type in ("photo_as_video", "inbox_draft"):
            if not video_path:
                if not product:
                    raise HTTPException(status_code=400, detail="product_id (or video_path) is required.")
                image_paths: list[str] = []
                direct_urls = sheets_service.split_media_urls(product.get("media_direct_url", ""))
                if len(direct_urls) > 1:
                    for idx, u in enumerate(direct_urls, start=1):
                        image_paths.append(sheet1_scheduler.download_media_url(u, f"tt_ui_{product['id']}_{idx}", expect_video=False))
                else:
                    img_path = product.get("local_image_path") or ""
                    if not img_path or not Path(img_path).exists():
                        if product.get("media_drive_url"):
                            img_path = sheets_service.cache_drive_image_to_disk(product) or ""
                    if (not img_path or not Path(img_path).exists()) and direct_urls:
                        img_path = sheet1_scheduler.download_media_url(direct_urls[0], f"tt_ui_{product['id']}_1", expect_video=False)
                        database.update_product_image(product["id"], img_path)
                    if img_path and Path(img_path).exists():
                        image_paths.append(img_path)
                if not image_paths:
                    raise HTTPException(status_code=400, detail="No image found to convert for this product.")
                video_path = media_converter.photos_to_slideshow_mp4(
                    image_paths=image_paths,
                    output_name=product["post_id"],
                    seconds_per_slide=3 if len(image_paths) > 1 else req.duration_seconds,
                )

        if req.media_type == "inbox_draft":
            res = tiktok_service.publish_video_to_inbox_draft(video_path=video_path)
        else:
            caption = "\n\n".join(p.strip() for p in (title, desc, tags) if p and p.strip())
            res = tiktok_service.publish_video_file(
                video_path=video_path,
                caption=caption,
                privacy_level=req.privacy_level,
            )

        if product:
            database.log_publish_action(
                post_id=product["post_id"],
                version_id=product.get("active_version_id"),
                source_used=product.get("active_source", "original"),
                platform="tiktok",
                resolved_title=title,
                action="published_tiktok_draft" if req.media_type == "inbox_draft" else "published_tiktok",
                details=f"mode={req.media_type}, publish_id={res.get('publish_id')}, privacy={res.get('privacy_level')}",
            )
        return {**res, "media_type": req.media_type, "video_path": video_path if req.media_type in ("photo_as_video", "inbox_draft") else ""}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


PUBLIC_SITE_DIR = Path(__file__).resolve().parent / "public_site"
if PUBLIC_SITE_DIR.exists():
    app.mount("/site-assets", StaticFiles(directory=str(PUBLIC_SITE_DIR)), name="site-assets")


@app.get("/site", response_class=HTMLResponse)
@app.get("/site/", response_class=HTMLResponse)
def serve_public_site_home():
    return (PUBLIC_SITE_DIR / "index.html").read_text(encoding="utf-8")


# --- Instagram Publishing (instagrapi + session.json) ---

class InstagramPublishRequest(BaseModel):
    product_id: int
    media_type: str = Field("photo", pattern="^(photo|photo_as_reel|reel)$")
    video_path: str = ""
    duration_seconds: int = Field(5, ge=2, le=30)


@app.get("/api/instagram/status")
def api_instagram_status(verify: bool = Query(False)):
    return instagram_service.get_status(verify_live=verify)


@app.get("/api/meta/status")
def api_meta_status():
    return {
        "facebook": facebook_service.get_status(),
        "threads": threads_service.get_status(),
    }


class MetaPublishRequest(BaseModel):
    product_id: int


def _resolve_single_image_for_meta(product: dict[str, Any]) -> tuple[str, str]:
    direct_urls = sheets_service.split_media_urls(product.get("media_direct_url", ""))
    if len(direct_urls) > 1:
        raise HTTPException(
            status_code=400,
            detail="Facebook and Threads photo publishing currently accepts one image per post.",
        )

    image_path = product.get("local_image_path") or ""
    if not image_path or not Path(image_path).is_file():
        if product.get("media_drive_url"):
            image_path = sheets_service.cache_drive_image_to_disk(product) or ""
    if (not image_path or not Path(image_path).is_file()) and direct_urls:
        image_path = sheet1_scheduler.download_media_url(
            direct_urls[0], f"meta_{product['id']}", expect_video=False
        )
        database.update_product_image(product["id"], image_path)
    if not image_path or not Path(image_path).is_file():
        raise HTTPException(status_code=400, detail="No image found for this product.")

    public_image_url = ""
    if direct_urls and direct_urls[0].startswith("https://") and "drive.google.com" not in direct_urls[0]:
        public_image_url = direct_urls[0]
    elif config.PUBLIC_BASE_URL:
        public_image_url = f"{config.PUBLIC_BASE_URL}/api/products/{product['id']}/image"
    return image_path, public_image_url


def _publish_meta_product(product_id: int, platform: str) -> dict[str, Any]:
    product = database.get_product_detail(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    image_path, public_image_url = _resolve_single_image_for_meta(product)
    resolved = sync_helper.resolve_publish_payload(
        {
            "Post_ID": product["post_id"],
            "Platform": "instagram",
            "Content_Title": product["original_title"],
            "Description": product["original_description"],
            "Hashtags": product["original_hashtags"],
            "Caption_Long": product["original_caption_long"],
        }
    )
    caption = resolved.get("platform_caption") or "\n\n".join(
        part.strip()
        for part in (
            resolved.get("title", ""),
            resolved.get("description", ""),
            resolved.get("hashtags", ""),
        )
        if part and part.strip()
    )

    if platform == "facebook":
        result = facebook_service.publish_photo(image_path, caption)
    else:
        if not public_image_url:
            raise HTTPException(
                status_code=400,
                detail="Threads needs a publicly reachable HTTPS image URL. "
                "Set PUBLIC_BASE_URL or use a direct public HTTPS image URL.",
            )
        result = threads_service.publish_photo(public_image_url, caption)

    database.log_publish_action(
        post_id=product["post_id"],
        version_id=resolved.get("version_id"),
        source_used=resolved.get("source", "original"),
        platform=platform,
        resolved_title=resolved.get("title", ""),
        action=f"published_{platform}_photo",
        details=result.get("media_id", ""),
    )
    return result


@app.post("/api/facebook/publish")
def api_facebook_publish(req: MetaPublishRequest):
    try:
        return _publish_meta_product(req.product_id, "facebook")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/threads/publish")
def api_threads_publish(req: MetaPublishRequest):
    try:
        return _publish_meta_product(req.product_id, "threads")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class Sheet1RunRequest(BaseModel):
    dry_run: bool = True
    platforms: str = ""
    skip_platforms: list[str] = Field(default_factory=list)
    row_num: Optional[int] = Field(None, ge=2)
    limit: Optional[int] = None
    tiktok_mode: str = Field("inbox_draft", pattern="^(inbox_draft|photo_as_video)$")
    youtube_privacy_status: str = Field("public", pattern="^(public|unlisted|private)$")


@app.post("/api/sheet1/run-due")
def api_sheet1_run_due(req: Sheet1RunRequest):
    allowed = set(sheets_service.split_platforms(req.platforms)) if req.platforms else None
    skipped = set(sheets_service.split_platforms(",".join(req.skip_platforms)))
    unknown_skips = skipped - set(sheet1_scheduler.PLATFORM_COLUMN_MAP)
    if unknown_skips:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported platform(s) in skip_platforms: {', '.join(sorted(unknown_skips))}",
        )
    try:
        return sheet1_scheduler.run_sheet1_cycle(
            allowed_platforms=allowed,
            skip_platforms=skipped,
            target_row_num=req.row_num,
            dry_run=req.dry_run,
            limit=req.limit,
            tiktok_mode=req.tiktok_mode,
            youtube_privacy_status=req.youtube_privacy_status,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/instagram/publish")
def api_instagram_publish(req: InstagramPublishRequest):
    product = database.get_product_detail(req.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    try:
        resolved = sync_helper.resolve_publish_payload(
            {
                "Post_ID": product["post_id"],
                "Platform": "instagram",
                "Content_Title": product["original_title"],
                "Description": product["original_description"],
                "Hashtags": product["original_hashtags"],
                "Caption_Long": product["original_caption_long"],
            }
        )
        if resolved.get("platform_caption"):
            caption = resolved["platform_caption"]
        else:
            caption = "\n\n".join(
                p.strip()
                for p in (resolved.get("title", ""), resolved.get("description", ""), resolved.get("hashtags", ""))
                if p and p.strip()
            )

        if req.media_type == "reel":
            res = instagram_service.publish_reel(req.video_path, caption)
        else:
            # Gather 1 or more images (supports semicolon-separated carousel URLs in Image_URL!)
            image_paths: list[str] = []
            direct_urls = sheets_service.split_media_urls(product.get("media_direct_url", ""))
            if len(direct_urls) > 1:
                for idx, u in enumerate(direct_urls, start=1):
                    image_paths.append(sheet1_scheduler.download_media_url(u, f"ui_{product['id']}_{idx}", expect_video=False))
            else:
                img_path = product.get("local_image_path") or ""
                if not img_path or not Path(img_path).exists():
                    if product.get("media_drive_url"):
                        img_path = sheets_service.cache_drive_image_to_disk(product) or ""
                if (not img_path or not Path(img_path).exists()) and direct_urls:
                    img_path = sheet1_scheduler.download_media_url(direct_urls[0], f"ui_{product['id']}_1", expect_video=False)
                    database.update_product_image(product["id"], img_path)
                if img_path and Path(img_path).exists():
                    image_paths.append(img_path)

            if not image_paths:
                raise HTTPException(status_code=400, detail="No image found for this product.")

            if req.media_type == "photo_as_reel":
                mp4_path = media_converter.photos_to_slideshow_mp4(
                    image_paths=image_paths,
                    output_name=f"ig_{product['post_id']}",
                    seconds_per_slide=3 if len(image_paths) > 1 else req.duration_seconds,
                )
                res = instagram_service.publish_reel(mp4_path, caption)
            elif len(image_paths) > 1:
                image_urls = [
                    instagram_service.resolve_public_image_url(url, product["id"])
                    for url in direct_urls
                ]
                res = instagram_service.publish_carousel(
                    image_paths,
                    caption,
                    output_stem=product["post_id"],
                    image_urls=image_urls,
                )
            else:
                image_url = instagram_service.resolve_public_image_url(
                    direct_urls[0] if direct_urls else "",
                    product["id"],
                )
                res = instagram_service.publish_photo(
                    image_paths[0],
                    caption,
                    output_stem=product["post_id"],
                    image_url=image_url,
                )

        database.log_publish_action(
            post_id=product["post_id"],
            version_id=product.get("active_version_id"),
            source_used=product.get("active_source", "original"),
            platform="instagram",
            resolved_title=resolved.get("title", ""),
            action=f"published_instagram_{res['media_type']}",
            details=res.get("post_url") or f"PK: {res.get('media_pk')}",
        )
        return res
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/site/styles.css")
def serve_public_site_css():
    return FileResponse(PUBLIC_SITE_DIR / "styles.css", media_type="text/css")


@app.get("/site/privacy", response_class=HTMLResponse)
@app.get("/site/privacy.html", response_class=HTMLResponse)
def serve_public_site_privacy():
    return (PUBLIC_SITE_DIR / "privacy.html").read_text(encoding="utf-8")


@app.get("/site/terms", response_class=HTMLResponse)
@app.get("/site/terms.html", response_class=HTMLResponse)
def serve_public_site_terms():
    return (PUBLIC_SITE_DIR / "terms.html").read_text(encoding="utf-8")


@app.get("/api/tiktok/publish-status/{publish_id}")
def api_tiktok_publish_status(publish_id: str):
    try:
        return tiktok_service.fetch_publish_status(publish_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
