import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import config


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_connection(db_path: Optional[Path | str] = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else config.DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def db_session(db_path: Optional[Path | str] = None):
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[Path | str] = None) -> None:
    with db_session(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_id TEXT NOT NULL UNIQUE,
                sheet_row_num INTEGER,
                platform TEXT DEFAULT '',
                format TEXT DEFAULT '',
                scheduled_time TEXT DEFAULT '',
                sheet_status TEXT DEFAULT 'PENDING',
                media_drive_url TEXT DEFAULT '',
                media_direct_url TEXT DEFAULT '',
                local_image_path TEXT DEFAULT '',

                -- Original product details (PRIMARY SOURCE OF TRUTH - never auto-overwritten by AI)
                original_title TEXT DEFAULT '',
                original_description TEXT DEFAULT '',
                original_hashtags TEXT DEFAULT '',
                original_caption_long TEXT DEFAULT '',

                -- Active version pointer for automatic scheduled publishing
                active_version_id INTEGER,
                active_source TEXT DEFAULT 'original', -- 'original' | 'ai_improved' | 'user_edited'
                publish_ready INTEGER DEFAULT 1,       -- 1 once saved/scheduled; no manual prompt at publish time

                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (active_version_id) REFERENCES content_versions(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS content_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                mode TEXT NOT NULL, -- 'improve_existing' | 'generate_from_image' | 'generate_everything' | 'manual_edit'
                provider TEXT DEFAULT 'mock',
                model_name TEXT DEFAULT '',

                title TEXT DEFAULT '',
                description TEXT DEFAULT '',
                hashtags TEXT DEFAULT '',
                caption_long TEXT DEFAULT '',
                platform_captions_json TEXT DEFAULT '{}',

                image_analysis_json TEXT DEFAULT '{}',
                discrepancies_json TEXT DEFAULT '[]',
                guardrail_notes_json TEXT DEFAULT '[]',
                has_discrepancy INTEGER DEFAULT 0,

                is_approved INTEGER DEFAULT 0,
                approved_at TEXT,
                change_summary TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS publishing_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_id TEXT NOT NULL,
                version_id INTEGER,
                source_used TEXT NOT NULL,
                platform TEXT DEFAULT '',
                resolved_title TEXT DEFAULT '',
                action TEXT NOT NULL, -- 'resolved_for_publish' | 'pushed_to_sheet' | 'approved' | 'reverted_to_original'
                details TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_versions_product ON content_versions(product_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_products_post_id ON products(post_id);
            """
        )


def _deserialize_version(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    if not row:
        return None
    d = dict(row)
    d["platform_captions"] = json.loads(d.pop("platform_captions_json") or "{}")
    d["image_analysis"] = json.loads(d.pop("image_analysis_json") or "{}")
    d["discrepancies"] = json.loads(d.pop("discrepancies_json") or "[]")
    d["guardrail_notes"] = json.loads(d.pop("guardrail_notes_json") or "[]")
    d["has_discrepancy"] = bool(d.get("has_discrepancy"))
    d["is_approved"] = bool(d.get("is_approved"))
    return d


def upsert_original_product(payload: dict[str, Any], db_path: Optional[Path | str] = None) -> dict[str, Any]:
    """
    Insert or update a product's ORIGINAL fields from Google Sheets.
    Crucially, this NEVER overwrites active_version_id, active_source, or saved content_versions.
    """
    post_id = str(payload.get("post_id", "")).strip()
    if not post_id:
        raise ValueError("post_id is required")

    now = _now_iso()
    with db_session(db_path) as conn:
        existing = conn.execute("SELECT * FROM products WHERE post_id = ?", (post_id,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE products
                SET sheet_row_num = COALESCE(?, sheet_row_num),
                    platform = COALESCE(?, platform),
                    format = COALESCE(?, format),
                    scheduled_time = COALESCE(?, scheduled_time),
                    sheet_status = COALESCE(?, sheet_status),
                    media_drive_url = CASE WHEN ? != '' THEN ? ELSE media_drive_url END,
                    media_direct_url = CASE WHEN ? != '' THEN ? ELSE media_direct_url END,
                    original_title = ?,
                    original_description = ?,
                    original_hashtags = ?,
                    original_caption_long = ?,
                    updated_at = ?
                WHERE post_id = ?
                """,
                (
                    payload.get("sheet_row_num"),
                    payload.get("platform"),
                    payload.get("format"),
                    payload.get("scheduled_time"),
                    payload.get("sheet_status"),
                    payload.get("media_drive_url", ""),
                    payload.get("media_drive_url", ""),
                    payload.get("media_direct_url", ""),
                    payload.get("media_direct_url", ""),
                    payload.get("original_title", ""),
                    payload.get("original_description", ""),
                    payload.get("original_hashtags", ""),
                    payload.get("original_caption_long", ""),
                    now,
                    post_id,
                ),
            )
            product_id = existing["id"]
        else:
            cur = conn.execute(
                """
                INSERT INTO products (
                    post_id, sheet_row_num, platform, format, scheduled_time, sheet_status,
                    media_drive_url, media_direct_url, local_image_path,
                    original_title, original_description, original_hashtags, original_caption_long,
                    active_version_id, active_source, publish_ready, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'original', 1, ?, ?)
                """,
                (
                    post_id,
                    payload.get("sheet_row_num"),
                    payload.get("platform", ""),
                    payload.get("format", ""),
                    payload.get("scheduled_time", ""),
                    payload.get("sheet_status", "PENDING"),
                    payload.get("media_drive_url", ""),
                    payload.get("media_direct_url", ""),
                    payload.get("local_image_path", ""),
                    payload.get("original_title", ""),
                    payload.get("original_description", ""),
                    payload.get("original_hashtags", ""),
                    payload.get("original_caption_long", ""),
                    now,
                    now,
                ),
            )
            product_id = cur.lastrowid

    return get_product_detail(product_id, db_path=db_path)


def list_products(db_path: Optional[Path | str] = None) -> list[dict[str, Any]]:
    with db_session(db_path) as conn:
        rows = conn.execute(
            """
            SELECT p.*,
                   v.title AS active_title,
                   v.mode AS active_mode,
                   v.has_discrepancy AS active_has_discrepancy,
                   v.is_approved AS active_is_approved,
                   (SELECT COUNT(*) FROM content_versions cv WHERE cv.product_id = p.id) AS version_count,
                   (SELECT has_discrepancy FROM content_versions cv WHERE cv.product_id = p.id ORDER BY cv.id DESC LIMIT 1) AS latest_has_discrepancy
            FROM products p
            LEFT JOIN content_versions v ON v.id = p.active_version_id
            ORDER BY CASE WHEN p.scheduled_time = '' THEN 1 ELSE 0 END, p.scheduled_time ASC, p.id DESC
            """
        ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["publish_ready"] = bool(d.get("publish_ready"))
            d["active_has_discrepancy"] = bool(d.get("active_has_discrepancy"))
            d["active_is_approved"] = bool(d.get("active_is_approved"))
            d["latest_has_discrepancy"] = bool(d.get("latest_has_discrepancy"))
            d["missing_original"] = not bool((d.get("original_title") or "").strip() or (d.get("original_description") or "").strip())
            result.append(d)
        return result


def get_product_detail(product_id: int, db_path: Optional[Path | str] = None) -> Optional[dict[str, Any]]:
    with db_session(db_path) as conn:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if not row:
            return None
        product = dict(row)
        product["publish_ready"] = bool(product.get("publish_ready"))
        product["missing_original"] = not bool(
            (product.get("original_title") or "").strip() or (product.get("original_description") or "").strip()
        )
        versions_rows = conn.execute(
            "SELECT * FROM content_versions WHERE product_id = ? ORDER BY id DESC",
            (product_id,),
        ).fetchall()
        versions = [_deserialize_version(v) for v in versions_rows]
        active_version = next((v for v in versions if v["id"] == product.get("active_version_id")), None)
        product["versions"] = versions
        product["active_version"] = active_version
        product["latest_version"] = versions[0] if versions else None
        return product


def get_product_by_post_id(post_id: str, db_path: Optional[Path | str] = None) -> Optional[dict[str, Any]]:
    with db_session(db_path) as conn:
        row = conn.execute("SELECT id FROM products WHERE post_id = ?", (post_id.strip(),)).fetchone()
        if not row:
            return None
        pid = row["id"]
    return get_product_detail(pid, db_path=db_path)


def update_product_image(product_id: int, local_image_path: str, db_path: Optional[Path | str] = None) -> None:
    with db_session(db_path) as conn:
        conn.execute(
            "UPDATE products SET local_image_path = ?, updated_at = ? WHERE id = ?",
            (local_image_path, _now_iso(), product_id),
        )


def save_version(
    product_id: int,
    *,
    mode: str,
    provider: str,
    model_name: str,
    title: str,
    description: str,
    hashtags: str,
    caption_long: str,
    platform_captions: dict[str, str],
    image_analysis: Optional[dict[str, Any]] = None,
    discrepancies: Optional[list[dict[str, Any]]] = None,
    guardrail_notes: Optional[list[dict[str, Any]]] = None,
    change_summary: str = "",
    approve_for_publishing: bool = False,
    db_path: Optional[Path | str] = None,
) -> dict[str, Any]:
    now = _now_iso()
    discs = discrepancies or []
    notes = guardrail_notes or []
    has_disc = 1 if len(discs) > 0 else 0
    approved_flag = 1 if approve_for_publishing else 0
    approved_at = now if approve_for_publishing else None

    with db_session(db_path) as conn:
        product = conn.execute("SELECT post_id, platform FROM products WHERE id = ?", (product_id,)).fetchone()
        if not product:
            raise ValueError(f"Product {product_id} not found")

        cur = conn.execute(
            """
            INSERT INTO content_versions (
                product_id, mode, provider, model_name,
                title, description, hashtags, caption_long,
                platform_captions_json, image_analysis_json, discrepancies_json, guardrail_notes_json,
                has_discrepancy, is_approved, approved_at, change_summary, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                product_id,
                mode,
                provider,
                model_name,
                title.strip(),
                description.strip(),
                hashtags.strip(),
                caption_long.strip(),
                json.dumps(platform_captions or {}),
                json.dumps(image_analysis or {}),
                json.dumps(discs),
                json.dumps(notes),
                has_disc,
                approved_flag,
                approved_at,
                change_summary,
                now,
            ),
        )
        version_id = cur.lastrowid

        if approve_for_publishing:
            source = "user_edited" if mode == "manual_edit" else "ai_improved"
            conn.execute(
                """
                UPDATE products
                SET active_version_id = ?, active_source = ?, publish_ready = 1, updated_at = ?
                WHERE id = ?
                """,
                (version_id, source, now, product_id),
            )
            conn.execute(
                """
                INSERT INTO publishing_log (post_id, version_id, source_used, platform, resolved_title, action, details, created_at)
                VALUES (?, ?, ?, ?, ?, 'approved', ?, ?)
                """,
                (
                    product["post_id"],
                    version_id,
                    source,
                    product["platform"],
                    title.strip()[:120],
                    f"Saved and approved ({mode}) for automatic scheduled publishing.",
                    now,
                ),
            )

        row = conn.execute("SELECT * FROM content_versions WHERE id = ?", (version_id,)).fetchone()
        return _deserialize_version(row)


def approve_existing_version(product_id: int, version_id: int, db_path: Optional[Path | str] = None) -> dict[str, Any]:
    now = _now_iso()
    with db_session(db_path) as conn:
        product = conn.execute("SELECT post_id, platform FROM products WHERE id = ?", (product_id,)).fetchone()
        if not product:
            raise ValueError("Product not found")
        version = conn.execute(
            "SELECT * FROM content_versions WHERE id = ? AND product_id = ?",
            (version_id, product_id),
        ).fetchone()
        if not version:
            raise ValueError("Version not found for this product")

        source = "user_edited" if version["mode"] == "manual_edit" else "ai_improved"
        conn.execute(
            "UPDATE content_versions SET is_approved = 1, approved_at = ? WHERE id = ?",
            (now, version_id),
        )
        conn.execute(
            """
            UPDATE products
            SET active_version_id = ?, active_source = ?, publish_ready = 1, updated_at = ?
            WHERE id = ?
            """,
            (version_id, source, now, product_id),
        )
        conn.execute(
            """
            INSERT INTO publishing_log (post_id, version_id, source_used, platform, resolved_title, action, details, created_at)
            VALUES (?, ?, ?, ?, ?, 'approved', ?, ?)
            """,
            (
                product["post_id"],
                version_id,
                source,
                product["platform"],
                (version["title"] or "")[:120],
                "Approved saved version for automatic scheduled publishing.",
                now,
            ),
        )
    return get_product_detail(product_id, db_path=db_path)


def revert_to_original(product_id: int, db_path: Optional[Path | str] = None) -> dict[str, Any]:
    now = _now_iso()
    with db_session(db_path) as conn:
        product = conn.execute("SELECT post_id, platform, original_title FROM products WHERE id = ?", (product_id,)).fetchone()
        if not product:
            raise ValueError("Product not found")
        conn.execute(
            """
            UPDATE products
            SET active_version_id = NULL, active_source = 'original', publish_ready = 1, updated_at = ?
            WHERE id = ?
            """,
            (now, product_id),
        )
        conn.execute(
            """
            INSERT INTO publishing_log (post_id, version_id, source_used, platform, resolved_title, action, details, created_at)
            VALUES (?, NULL, 'original', ?, ?, 'reverted_to_original', ?, ?)
            """,
            (
                product["post_id"],
                product["platform"],
                (product["original_title"] or "")[:120],
                "Explicitly switched active publishing source back to original Google Sheet content.",
                now,
            ),
        )
    return get_product_detail(product_id, db_path=db_path)


def log_publish_action(
    post_id: str,
    version_id: Optional[int],
    source_used: str,
    platform: str,
    resolved_title: str,
    action: str,
    details: str,
    db_path: Optional[Path | str] = None,
) -> None:
    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO publishing_log (post_id, version_id, source_used, platform, resolved_title, action, details, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (post_id, version_id, source_used, platform, resolved_title[:120], action, details, _now_iso()),
        )


def get_publishing_logs(limit: int = 30, db_path: Optional[Path | str] = None) -> list[dict[str, Any]]:
    with db_session(db_path) as conn:
        rows = conn.execute("SELECT * FROM publishing_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
