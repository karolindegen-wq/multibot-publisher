"""
AI Caption Studio Engine.

Implements the strict 8-step workflow:
1. Read the existing product title, description, hashtags, and Caption_Long.
2. Analyse the associated product image (Gemini / OpenAI vision, or Pillow fallback).
3. Compare the image with the existing product information.
4. Improve the title for clarity, attractiveness, searchability, and marketing effectiveness.
5. Improve the description while preserving all confirmed product details.
6. Improve the hashtags for product relevance and discoverability.
7. Generate engaging, platform-specific captions using the improved information.
8. Return structured data (original stays untouched and separate in the DB).

Supports:
- Google Gemini (GEMINI_API_KEY)
- OpenAI (OPENAI_API_KEY)
- Local deterministic mock fallback (no API key needed)
"""

import base64
import io
import json
import mimetypes
import re
from pathlib import Path
from typing import Any, Optional

import httpx
from PIL import Image

import config
from guardrails import verify_factual_preservation

COLOR_KEYWORDS = {
    "red": (200, 40, 40),
    "blue": (40, 90, 210),
    "navy": (25, 45, 110),
    "green": (40, 160, 75),
    "yellow": (230, 200, 40),
    "orange": (230, 125, 35),
    "purple": (130, 60, 180),
    "pink": (225, 105, 160),
    "black": (25, 25, 25),
    "white": (240, 240, 240),
    "gray": (135, 135, 135),
    "grey": (135, 135, 135),
    "brown": (125, 78, 45),
}

COMMON_TYPOS = {
    r"\bbeatiful\b": "beautiful",
    r"\bavailabe\b": "available",
    r"\borignal\b": "original",
    r"\bqualitty\b": "quality",
    r"\bcomfy\b": "comfortable",
    r"\bgreat\s+great\b": "great",
    r"\bvery\s+very\b": "very",
    r"\bperffect\b": "perfect",
    r"\bbrandnew\b": "brand new",
    r"\bwirless\b": "wireless",
    r"\bbattery\s+life\s+is\s+good\b": "reliable battery life",
    r"\brecieve\b": "receive",
    r"\bseperate\b": "separate",
    r"\bdefinately\b": "definitely",
    r"\boccassion\b": "occasion",
    r"\bwearable\s+wear\b": "everyday wear",
}

MODE_INSTRUCTIONS = {
    "improve_existing": (
        "MODE: Improve Existing Content.\n"
        "Enhance the existing title, description, hashtags, and Caption_Long while strictly preserving ALL confirmed factual "
        "details from the original text. Fix spelling, grammar, and awkward wording. Make copy clearer, more engaging, and more searchable. "
        "Do NOT silently change or drop conflicting facts—flag every conflict with the image in `discrepancies`."
    ),
    "generate_from_image": (
        "MODE: Generate From Image.\n"
        "Existing product details are missing or incomplete. Generate a clear title, persuasive description, relevant hashtags, "
        "Caption_Long, and platform-specific captions based ONLY on details visibly verifiable in the image (plus any sparse original text if present). "
        "NEVER invent specifications, dimensions, brand (unless clearly visible), condition, price, or availability."
    ),
    "generate_everything": (
        "MODE: Generate Everything.\n"
        "Analyse the product image AND all available original information to craft a complete, fresh alternative marketing version "
        "(title, description, hashtags, Caption_Long, and platform-specific captions). Keep every confirmed fact from the original intact, "
        "verify visible details against the image, and flag any conflicts in `discrepancies`."
    ),
}

SYSTEM_PROMPT = """You are an expert e-commerce & social media product copywriter inside the AI Caption Studio.

Follow this exact workflow:
1. Read the existing product title, description, hashtags, and Caption_Long (treat them as the primary source of truth).
2. Analyse the associated product image for visible details only.
3. Compare the image with the existing product information.
4. Improve the title for clarity, attractiveness, searchability, and marketing effectiveness.
5. Improve the description while preserving all confirmed product details.
6. Improve the hashtags for product relevance and discoverability.
7. Generate engaging, platform-specific captions using the improved information.

STRICT CONTENT ENHANCEMENT RULES:
- Preserve ALL factual information from the original title and description.
- Correct spelling, grammar, and awkward wording.
- Make product titles more appealing WITHOUT misleading buyers.
- Make descriptions clearer and more persuasive.
- DO NOT invent product specifications, measurements, condition, brand, price, warranty, or availability.
- Use the image to verify visible details ONLY, never to invent unseen attributes.
- If existing information conflicts with what is visible in the image (for example: wrong color, item type, visible quantity, or visible text/brand), DO NOT silently overwrite the fact! Instead keep the original fact noted carefully AND add an entry to `discrepancies` for human review.

Return ONLY valid JSON matching this exact schema:
{
  "image_analysis": {
    "subject": "string - what item is visibly shown",
    "dominant_colors": ["string"],
    "visible_text_or_brand": "string or empty if not clearly readable",
    "visible_materials_or_style": "string",
    "visible_condition_cues": "string - only what is visibly observable, never claim 'brand new' unless sealed/tagged clearly",
    "background_setting": "string",
    "uncertain_attributes": ["attributes that cannot be confirmed from the image"]
  },
  "discrepancies": [
    {
      "field": "title | description | hashtags | caption_long",
      "severity": "high | medium | low",
      "original_value": "exact claim from original text",
      "image_observation": "what the image visibly shows instead",
      "explanation": "why this needs review",
      "recommendation": "suggested action for the owner before approving"
    }
  ],
  "title": "improved marketing title",
  "description": "improved clear and persuasive description preserving all confirmed facts",
  "hashtags": "#relevant #product #hashtags",
  "caption_long": "long-form engaging caption combining the improved info",
  "platform_captions": {
    "instagram": "caption with line breaks, hook, CTA, and hashtags (<=2200 chars)",
    "facebook": "friendly informative post with clear CTA",
    "tiktok": "short punchy hook + concise hashtags (<=2200 chars)",
    "twitter": "crisp post strictly under 280 characters including hashtags",
    "linkedin": "polished value-focused post",
    "pinterest": "searchable descriptive pin copy (<=500 chars)",
    "threads": "conversational post (<=500 chars)",
    "snapchat": "ultra-short casual copy (<=250 chars)",
    "youtube": "SEO-friendly description with key details and hashtags"
  },
  "change_summary": "concise summary of improvements made and facts preserved"
}"""


def _extract_drive_file_id(url: str) -> Optional[str]:
    for pat in (r"/file/d/([a-zA-Z0-9_-]+)", r"[?&]id=([a-zA-Z0-9_-]+)"):
        m = re.search(pat, url or "")
        if m:
            return m.group(1)
    return None


def load_image_bytes(
    local_image_path: str = "",
    media_direct_url: str = "",
    media_drive_url: str = "",
) -> tuple[Optional[bytes], str, str]:
    """
    Attempt to load image bytes for vision analysis.
    Returns (image_bytes_or_None, mime_type, source_label).
    """
    if local_image_path:
        p = Path(local_image_path)
        if p.exists() and p.is_file():
            mime, _ = mimetypes.guess_type(str(p))
            return p.read_bytes(), mime or "image/jpeg", f"local:{p.name}"

    candidate_urls: list[tuple[str, str]] = []
    if media_direct_url and media_direct_url.startswith(("http://", "https://")):
        candidate_urls.append((media_direct_url, "direct_url"))
    if media_drive_url:
        try:
            import sheets_service
            raw_drive, mime_drive, label_drive = sheets_service.download_drive_image_bytes(media_drive_url)
            if raw_drive and mime_drive.startswith("image/"):
                return raw_drive, mime_drive, label_drive
        except Exception:
            pass
        file_id = _extract_drive_file_id(media_drive_url)
        if file_id and len(file_id) >= 18:
            candidate_urls.append((f"https://drive.google.com/uc?export=view&id={file_id}", "drive_url"))
        elif media_drive_url.startswith(("http://", "https://")):
            candidate_urls.append((media_drive_url, "drive_url"))

    for url, label in candidate_urls:
        try:
            with httpx.Client(timeout=10.0, follow_redirects=True) as client:
                resp = client.get(url)
                ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                if resp.status_code == 200 and ctype.startswith("image/"):
                    return resp.content, ctype, label
        except Exception:
            continue

    return None, "", "none"


def _build_user_prompt(product: dict[str, Any], mode: str, has_image: bool) -> str:
    mode_note = MODE_INSTRUCTIONS.get(mode, MODE_INSTRUCTIONS["improve_existing"])
    image_note = (
        "An associated product image is attached. Inspect it carefully and compare it with the original text."
        if has_image
        else "No downloadable product image was available for this run. Leave image_analysis grounded and add a note in uncertain_attributes explaining that visual verification requires attaching an image."
    )
    return (
        f"{mode_note}\n\n"
        f"{image_note}\n\n"
        f"Target Platform Hint: {product.get('platform') or 'Multi-platform'}\n"
        f"Format Hint: {product.get('format') or 'Standard Post'}\n\n"
        f"=== ORIGINAL PRODUCT DATA (PRIMARY SOURCE OF TRUTH) ===\n"
        f"Content Title: {product.get('original_title') or '(empty)'}\n"
        f"Description: {product.get('original_description') or '(empty)'}\n"
        f"Hashtags: {product.get('original_hashtags') or '(empty)'}\n"
        f"Caption_Long: {product.get('original_caption_long') or '(empty)'}\n"
    )


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def _call_gemini(
    product: dict[str, Any],
    mode: str,
    image_bytes: Optional[bytes],
    mime_type: str,
) -> tuple[dict[str, Any], str]:
    model = config.GEMINI_MODEL
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={config.GEMINI_API_KEY}"

    parts: list[dict[str, Any]] = [{"text": _build_user_prompt(product, mode, has_image=image_bytes is not None)}]
    if image_bytes:
        parts.append(
            {
                "inline_data": {
                    "mime_type": mime_type or "image/jpeg",
                    "data": base64.b64encode(image_bytes).decode("ascii"),
                }
            }
        )

    body = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": 0.4,
            "responseMimeType": "application/json",
        },
    }

    with httpx.Client(timeout=45.0) as client:
        resp = client.post(url, json=body)
        resp.raise_for_status()
        data = resp.json()

    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return _parse_json_object(text), model


def _call_openai(
    product: dict[str, Any],
    mode: str,
    image_bytes: Optional[bytes],
    mime_type: str,
) -> tuple[dict[str, Any], str]:
    model = config.OPENAI_MODEL
    url = "https://api.openai.com/v1/chat/completions"

    content: list[dict[str, Any]] = [
        {"type": "text", "text": _build_user_prompt(product, mode, has_image=image_bytes is not None)}
    ]
    if image_bytes:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type or 'image/jpeg'};base64,{b64}"},
            }
        )

    body = {
        "model": model,
        "temperature": 0.4,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
    }
    headers = {
        "Authorization": f"Bearer {config.OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }

    with httpx.Client(timeout=45.0) as client:
        resp = client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()

    text = data["choices"][0]["message"]["content"]
    return _parse_json_object(text), model


def _closest_color_name(rgb: tuple[int, int, int]) -> str:
    r, g, b = rgb
    best_name, best_dist = "neutral", float("inf")
    for name, (cr, cg, cb) in COLOR_KEYWORDS.items():
        if name == "grey":
            continue
        d = (r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2
        if d < best_dist:
            best_dist = d
            best_name = name
    return best_name


def _analyze_image_locally(image_bytes: Optional[bytes]) -> dict[str, Any]:
    if not image_bytes:
        return {
            "subject": "Product image not attached",
            "dominant_colors": [],
            "visible_text_or_brand": "",
            "visible_materials_or_style": "Not inspected (no image available)",
            "visible_condition_cues": "Unverified (no image attached)",
            "background_setting": "Unknown",
            "uncertain_attributes": [
                "No image attached for visual verification",
                "Price, brand, specs, condition, and availability require owner confirmation",
            ],
        }
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        width, height = img.size
        thumb = img.resize((50, 50))
        pixels = list(thumb.get_flattened_data() if hasattr(thumb, "get_flattened_data") else thumb.getdata())
        # Focus on center region to approximate the product color rather than pure background
        cx_pixels = []
        for y in range(12, 38):
            for x in range(12, 38):
                cx_pixels.append(pixels[y * 50 + x])
        avg_r = sum(p[0] for p in cx_pixels) // len(cx_pixels)
        avg_g = sum(p[1] for p in cx_pixels) // len(cx_pixels)
        avg_b = sum(p[2] for p in cx_pixels) // len(cx_pixels)
        dom_color = _closest_color_name((avg_r, avg_g, avg_b))

        # Check outer border for background tone
        border = [pixels[i] for i in range(50)] + [pixels[49 * 50 + i] for i in range(50)]
        br = sum(p[0] for p in border) // len(border)
        bg = sum(p[1] for p in border) // len(border)
        bb = sum(p[2] for p in border) // len(border)
        bg_tone = "clean light studio background" if (br + bg + bb) / 3 > 195 else (
            "dark studio background" if (br + bg + bb) / 3 < 75 else "natural / mid-tone background"
        )

        return {
            "subject": f"Product photo ({width}×{height}px) analyzed locally",
            "dominant_colors": [dom_color],
            "visible_text_or_brand": "Not extracted in local mock mode (set GEMINI_API_KEY or OPENAI_API_KEY for full vision OCR)",
            "visible_materials_or_style": f"Dominant center tone appears {dom_color}",
            "visible_condition_cues": "Visual verification requires live vision API; no condition claim invented",
            "background_setting": bg_tone,
            "uncertain_attributes": [
                "Exact brand/model text (requires live Gemini/OpenAI vision key)",
                "Dimensions, specifications, price, and availability",
            ],
        }
    except Exception:
        return {
            "subject": "Unreadable image file",
            "dominant_colors": [],
            "visible_text_or_brand": "",
            "visible_materials_or_style": "",
            "visible_condition_cues": "Could not parse image bytes",
            "background_setting": "Unknown",
            "uncertain_attributes": ["Image could not be decoded for analysis"],
        }


def _clean_text(text: str) -> str:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    for pattern, replacement in COMMON_TYPOS.items():
        cleaned = re.sub(pattern, replacement, cleaned, flags=re.IGNORECASE)
    if cleaned:
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned


def _improve_title_locally(raw_title: str, image_analysis: dict[str, Any], mode: str) -> str:
    base = _clean_text(raw_title)
    if mode == "generate_from_image" and not base:
        color = (image_analysis.get("dominant_colors") or [""])[0]
        color_prefix = f"{color.title()} " if color else ""
        return f"Featured {color_prefix}Product — Ready to Customize"
    if not base:
        color = (image_analysis.get("dominant_colors") or [""])[0]
        return f"Featured {color.title()} Item".strip()
    # Title-case cleanly while preserving ALL-CAPS acronyms and prices
    words = base.split()
    formatted = []
    for w in words:
        if any(ch.isdigit() for ch in w) or (w.isupper() and len(w) <= 5) or w.startswith(("$", "€", "£", "₦")):
            formatted.append(w)
        elif w.lower() in {"and", "or", "for", "with", "in", "on", "of", "to", "a", "an", "the"} and formatted:
            formatted.append(w.lower())
        else:
            formatted.append(w[0].upper() + w[1:])
    result = " ".join(formatted).rstrip(".,;:")
    return result


def _improve_hashtags_locally(existing: str, title: str, description: str, image_analysis: dict[str, Any]) -> str:
    tags: list[str] = []
    seen: set[str] = set()

    for raw in re.findall(r"#([A-Za-z0-9_]+)", existing or ""):
        low = raw.lower()
        if low not in seen:
            seen.add(low)
            tags.append(f"#{raw}")

    stop = {"with", "from", "this", "that", "your", "have", "will", "into", "more", "about", "featured", "ready", "item", "product"}
    words = re.findall(r"[A-Za-z]{4,}", f"{title} {description}")
    for w in words:
        low = w.lower()
        if low in stop or low in seen:
            continue
        seen.add(low)
        tags.append(f"#{w.capitalize()}")
        if len(tags) >= 8:
            break

    for color in image_analysis.get("dominant_colors") or []:
        low = color.lower()
        if low not in seen and len(tags) < 10:
            seen.add(low)
            tags.append(f"#{color.capitalize()}Style")

    for fallback in ("#ShopNow", "#ProductSpotlight", "#FeaturedFind"):
        if fallback.lower().lstrip("#") not in seen and len(tags) < 10:
            tags.append(fallback)

    return " ".join(tags[:12])


def _detect_color_discrepancies(original_title: str, original_desc: str, image_analysis: dict[str, Any]) -> list[dict[str, Any]]:
    dom_colors = [c.lower() for c in (image_analysis.get("dominant_colors") or [])]
    if not dom_colors:
        return []
    dom = dom_colors[0]
    # Ignore neutral white/gray/black conflicts in rough local average mode unless clearly opposite strong hues
    strong_hues = {"red", "blue", "navy", "green", "yellow", "orange", "purple", "pink"}
    if dom not in strong_hues:
        return []

    discrepancies: list[dict[str, Any]] = []
    for field, text in (("title", original_title), ("description", original_desc)):
        text_lower = (text or "").lower()
        for hue in strong_hues:
            if hue == dom:
                continue
            if {hue, dom} in ({"blue", "navy"},):
                continue
            if re.search(rf"\b{hue}\b", text_lower):
                discrepancies.append(
                    {
                        "field": field,
                        "severity": "high",
                        "original_value": f"Mentions '{hue}'",
                        "image_observation": f"Center area of the attached product image appears predominantly '{dom}'.",
                        "explanation": f"The original {field} mentions '{hue}', which may conflict with the image's visible color tone ('{dom}'). Original fact was preserved and NOT silently changed.",
                        "recommendation": "Review the product photo and confirm the correct color before approving for scheduled publishing.",
                    }
                )
                break
    return discrepancies


def _build_platform_captions(title: str, description: str, hashtags: str, caption_long: str) -> dict[str, str]:
    short_desc = description.split(".")[0].strip()
    if short_desc and not short_desc.endswith("."):
        short_desc += "."

    twitter_body = f"{title} — {short_desc}".strip(" —")
    first_tags = " ".join((hashtags or "").split()[:3])
    twitter_full = f"{twitter_body}\n\n{first_tags}".strip()
    if len(twitter_full) > 278:
        avail = max(40, 275 - len(first_tags) - 2)
        twitter_full = f"{twitter_body[:avail].rstrip()}...\n\n{first_tags}".strip()

    snap = f"{title} — {short_desc}"
    if len(snap) > 248:
        snap = snap[:245].rstrip() + "..."

    pinterest = f"{title}. {description}".strip()
    if len(pinterest) > 498:
        pinterest = pinterest[:495].rstrip() + "..."

    threads = f"{title}\n\n{short_desc} What do you think?\n\n{first_tags}".strip()
    if len(threads) > 498:
        threads = threads[:495].rstrip() + "..."

    return {
        "instagram": f"{title}\n\n{description}\n\nSave this post or send us a message to learn more.\n\n{hashtags}".strip()[:2200],
        "facebook": f"{title}\n\n{description}\n\nHave questions about this item? Drop a comment or message us for details.\n\n{hashtags}".strip(),
        "tiktok": f"{title} ✨ {short_desc}\n{hashtags}".strip()[:2200],
        "twitter": twitter_full,
        "linkedin": f"Spotlight: {title}\n\n{description}\n\nReach out if you would like more details.\n\n{first_tags}".strip()[:3000],
        "pinterest": pinterest,
        "threads": threads,
        "snapchat": snap,
        "youtube": f"{title}\n\n{caption_long}\n\n{hashtags}".strip()[:5000],
    }


def _call_mock(product: dict[str, Any], mode: str, image_bytes: Optional[bytes]) -> tuple[dict[str, Any], str]:
    orig_title = (product.get("original_title") or "").strip()
    orig_desc = (product.get("original_description") or "").strip()
    orig_tags = (product.get("original_hashtags") or "").strip()
    orig_long = (product.get("original_caption_long") or "").strip()

    image_analysis = _analyze_image_locally(image_bytes)
    discrepancies = _detect_color_discrepancies(orig_title, orig_desc, image_analysis)

    title = _improve_title_locally(orig_title, image_analysis, mode)

    if mode == "generate_from_image" and not orig_desc:
        color = (image_analysis.get("dominant_colors") or ["neutral"])[0]
        description = (
            f"A clean visual presentation featuring a {color}-toned item photographed against a "
            f"{image_analysis.get('background_setting', 'studio background')}. "
            f"Add confirmed specifications, brand, condition, price, and availability before publishing."
        )
    else:
        cleaned_desc = _clean_text(orig_desc)
        if cleaned_desc and cleaned_desc[-1] not in ".!?":
            cleaned_desc += "."
        if mode == "generate_everything":
            description = (
                f"{cleaned_desc} Designed to stand out in your feed with clear, accurate details "
                f"sourced directly from your original listing."
            ).strip()
        else:
            description = cleaned_desc or "Please add a short product description or attach a product photo to verify details."

    hashtags = _improve_hashtags_locally(orig_tags, title, description, image_analysis)

    if orig_long and mode == "improve_existing":
        cleaned_long = _clean_text(orig_long)
        caption_long = f"{title}\n\n{cleaned_long}\n\n{hashtags}".strip()
    else:
        caption_long = (
            f"{title}\n\n{description}\n\n"
            f"Original details were preserved without inventing unconfirmed specifications, prices, or availability.\n\n"
            f"{hashtags}"
        ).strip()

    platform_captions = _build_platform_captions(title, description, hashtags, caption_long)

    summary_parts = [f"Executed in local mock mode ({mode.replace('_', ' ')})."]
    if orig_title or orig_desc:
        summary_parts.append("Preserved original factual details and cleaned spelling/punctuation/formatting.")
    if discrepancies:
        summary_parts.append(f"Flagged {len(discrepancies)} potential discrepancy item(s) for review.")
    else:
        summary_parts.append("Configure GEMINI_API_KEY or OPENAI_API_KEY in .env for full vision OCR and creative rewriting.")

    return {
        "image_analysis": image_analysis,
        "discrepancies": discrepancies,
        "title": title,
        "description": description,
        "hashtags": hashtags,
        "caption_long": caption_long,
        "platform_captions": platform_captions,
        "change_summary": " ".join(summary_parts),
    }, "local-mock-v1"


def generate_content(
    product: dict[str, Any],
    mode: str = "improve_existing",
    preferred_provider: Optional[str] = None,
) -> dict[str, Any]:
    """
    Run the 8-step AI Caption Studio workflow and return a normalized dict ready for DB storage.
    Never modifies the product's original_* fields.
    """
    if mode not in MODE_INSTRUCTIONS:
        raise ValueError(f"Unsupported mode: {mode}")

    image_bytes, mime_type, image_source = load_image_bytes(
        local_image_path=product.get("local_image_path", ""),
        media_direct_url=product.get("media_direct_url", ""),
        media_drive_url=product.get("media_drive_url", ""),
    )

    provider = (preferred_provider or config.resolve_active_provider()).strip().lower()
    if provider == "gemini" and not config.GEMINI_API_KEY:
        provider = "mock"
    elif provider == "openai" and not config.OPENAI_API_KEY:
        provider = "mock"
    elif provider not in ("gemini", "openai", "mock"):
        provider = config.resolve_active_provider()

    fallback_note = ""
    fallback_error = ""
    try:
        if provider == "gemini":
            result, model_name = _call_gemini(product, mode, image_bytes, mime_type)
        elif provider == "openai":
            result, model_name = _call_openai(product, mode, image_bytes, mime_type)
        else:
            result, model_name = _call_mock(product, mode, image_bytes)
    except Exception as exc:
        # Surface exact API error clearly instead of silently hiding it
        err_detail = str(exc)
        if hasattr(exc, "response") and getattr(exc, "response", None) is not None:
            try:
                err_json = exc.response.json()
                err_detail = err_json.get("error", {}).get("message") or err_detail
            except Exception:
                err_detail = exc.response.text[:300] or err_detail
        fallback_error = f"{provider.upper()} API failed: {err_detail}"
        fallback_note = f" (Fell back to local mock mode because {fallback_error})"
        provider = "mock"
        result, model_name = _call_mock(product, mode, image_bytes)

    title = str(result.get("title") or "").strip()
    description = str(result.get("description") or "").strip()
    hashtags = str(result.get("hashtags") or "").strip()
    caption_long = str(result.get("caption_long") or "").strip()
    platform_captions = result.get("platform_captions") or {}
    if not isinstance(platform_captions, dict) or not platform_captions:
        platform_captions = _build_platform_captions(title, description, hashtags, caption_long)

    # Guarantee every supported platform key exists
    defaults = _build_platform_captions(title, description, hashtags, caption_long)
    for key, _, _ in config.SUPPORTED_PLATFORMS:
        if not str(platform_captions.get(key, "")).strip():
            platform_captions[key] = defaults[key]

    guardrail_notes = verify_factual_preservation(
        original_title=product.get("original_title", ""),
        original_description=product.get("original_description", ""),
        improved_title=title,
        improved_description=description,
        improved_caption_long=caption_long,
        mode=mode,
    )

    image_analysis = result.get("image_analysis") or {}
    image_analysis["image_source"] = image_source

    discrepancies = result.get("discrepancies") or []
    if not isinstance(discrepancies, list):
        discrepancies = []

    return {
        "mode": mode,
        "provider": provider,
        "model_name": model_name,
        "title": title,
        "description": description,
        "hashtags": hashtags,
        "caption_long": caption_long,
        "platform_captions": platform_captions,
        "image_analysis": image_analysis,
        "discrepancies": discrepancies,
        "guardrail_notes": guardrail_notes,
        "fallback_error": fallback_error,
        "change_summary": f"{result.get('change_summary', '')}{fallback_note}".strip(),
    }
