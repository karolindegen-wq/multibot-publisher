"""
Seed realistic demo products (with generated PNG product images) so users can
explore all three AI Caption Studio modes and discrepancy review immediately.
"""

from pathlib import Path
from PIL import Image, ImageDraw

import config
import database


def _make_sample_image(filename: str, bg_rgb: tuple[int, int, int], item_rgb: tuple[int, int, int], label: str) -> str:
    dest = config.UPLOAD_DIR / filename
    if dest.exists():
        return str(dest)
    img = Image.new("RGB", (600, 600), bg_rgb)
    draw = ImageDraw.Draw(img)
    # Minimal product silhouette card
    draw.rounded_rectangle((120, 120, 480, 480), radius=48, fill=item_rgb)
    draw.rounded_rectangle((180, 180, 420, 320), radius=24, fill=(
        min(255, item_rgb[0] + 28),
        min(255, item_rgb[1] + 28),
        min(255, item_rgb[2] + 28),
    ))
    draw.text((225, 415), label, fill=(255, 255, 255))
    img.save(dest, format="PNG")
    return str(dest)


def load_demo_products() -> int:
    database.init_db()

    img_headphones = _make_sample_image("demo_headphones.png", (245, 245, 247), (28, 30, 36), "AUDIO STUDIO")
    img_jacket = _make_sample_image("demo_jacket_blue.png", (242, 244, 248), (38, 86, 198), "OUTERWEAR")
    img_mug = _make_sample_image("demo_mug_green.png", (246, 244, 240), (46, 148, 86), "CERAMIC")

    samples = [
        {
            "post_id": "POST-101",
            "platform": "instagram",
            "format": "Reel",
            "scheduled_time": "2026-12-25 10:00:00",
            "sheet_status": "PENDING",
            "local_image_path": img_headphones,
            "original_title": "wirless studio headphones - beatiful sound qualitty",
            "original_description": "matte black over-ear wireless headphones with 40hr battery life, usb-c charging and comfy ear cushions. price $89. availabe in limited run.",
            "original_hashtags": "#headphones #audio #musicgear",
            "original_caption_long": "upgrade your daily listening with these matte black wireless headphones. 40hr battery life and usb-c fast charging for travel or work.",
        },
        {
            "post_id": "POST-102",
            "platform": "facebook",
            "format": "Image",
            "scheduled_time": "2026-12-26 14:30:00",
            "sheet_status": "PENDING",
            "local_image_path": img_jacket,
            "original_title": "Classic Red Utility Jacket - Size L",
            "original_description": "Heavyweight red cotton canvas jacket with front chest pockets and relaxed fit. Machine washable. $65.",
            "original_hashtags": "#streetwear #jacket #fashion",
            "original_caption_long": "Stay comfortable in our heavyweight red cotton canvas jacket, size L, $65.",
        },
        {
            "post_id": "POST-103",
            "platform": "pinterest",
            "format": "Image",
            "scheduled_time": "2026-12-27 09:00:00",
            "sheet_status": "PENDING",
            "local_image_path": img_mug,
            "original_title": "",
            "original_description": "",
            "original_hashtags": "",
            "original_caption_long": "",
        },
    ]

    for s in samples:
        database.upsert_original_product(s)
    return len(samples)


if __name__ == "__main__":
    count = load_demo_products()
    print(f"Seeded {count} demo products into {config.DB_PATH}")
