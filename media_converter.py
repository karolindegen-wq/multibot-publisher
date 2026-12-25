"""
Convert product photos into vertical 9:16 (1080x1920) TikTok-ready MP4 videos.

Uses a blurred, softly darkened copy of the photo as the 9:16 canvas background
and centers the full, uncropped product image on top — ideal for product listings
on TikTok `FILE_UPLOAD` without needing a verified domain for `PULL_FROM_URL`.
"""

import subprocess
from pathlib import Path
from typing import Optional

from PIL import Image, ImageEnhance, ImageFilter

import config

VIDEO_DIR = config.DATA_DIR / "videos"
VIDEO_DIR.mkdir(parents=True, exist_ok=True)


def build_vertical_frame(image_path: str, out_frame_path: Path, size: tuple[int, int] = (1080, 1920)) -> Path:
    target_w, target_h = size
    src = Image.open(image_path).convert("RGB")

    # Blurred background filling entire 9:16 frame
    bg_ratio = max(target_w / src.width, target_h / src.height)
    bg_w, bg_h = int(src.width * bg_ratio), int(src.height * bg_ratio)
    bg = src.resize((bg_w, bg_h), Image.Resampling.LANCZOS)
    left = (bg_w - target_w) // 2
    top = (bg_h - target_h) // 2
    bg = bg.crop((left, top, left + target_w, top + target_h))
    bg = bg.filter(ImageFilter.GaussianBlur(radius=38))
    bg = ImageEnhance.Brightness(bg).enhance(0.62)

    # Full uncropped foreground product photo centered with safe side padding
    max_fg_w = int(target_w * 0.94)
    max_fg_h = int(target_h * 0.78)
    fg_ratio = min(max_fg_w / src.width, max_fg_h / src.height)
    fg_w, fg_h = max(1, int(src.width * fg_ratio)), max(1, int(src.height * fg_ratio))
    fg = src.resize((fg_w, fg_h), Image.Resampling.LANCZOS)

    pos_x = (target_w - fg_w) // 2
    pos_y = (target_h - fg_h) // 2
    bg.paste(fg, (pos_x, pos_y))
    bg.save(out_frame_path, format="JPEG", quality=92)
    return out_frame_path


def photo_to_tiktok_mp4(
    image_path: str,
    output_name: Optional[str] = None,
    duration_seconds: int = 5,
    fps: int = 30,
) -> str:
    """Render a vertical 1080x1920 H.264/yuv420p MP4 from a single product image."""
    import imageio_ffmpeg

    src_path = Path(image_path)
    if not src_path.exists():
        raise FileNotFoundError(f"Image not found: {image_path}")

    stem = output_name or src_path.stem
    safe_stem = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in stem)
    frame_path = VIDEO_DIR / f"{safe_stem}_frame.jpg"
    out_mp4 = VIDEO_DIR / f"{safe_stem}_tiktok.mp4"

    build_vertical_frame(str(src_path), frame_path)

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-loop", "1",
        "-i", str(frame_path),
        "-t", str(duration_seconds),
        "-r", str(fps),
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-preset", "fast",
        "-movflags", "+faststart",
        "-vf", "scale=1080:1920",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"ffmpeg conversion failed: {proc.stderr[-500:]}")

    return str(out_mp4)
