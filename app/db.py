"""SQLite persistence layer for stories, sync history, and settings."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app import config

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL UNIQUE,
    fiction_id TEXT NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    last_chapter_number INTEGER,
    last_chapter_index INTEGER,
    last_chapter_url TEXT,
    last_chapter_id TEXT,
    last_chapter_title TEXT DEFAULT '',
    latest_known_chapter_count INTEGER,
    latest_known_chapter_number INTEGER,
    schedule_type TEXT NOT NULL DEFAULT 'weekly',
    schedule_day INTEGER NOT NULL DEFAULT 5,
    schedule_hour INTEGER NOT NULL DEFAULT 6,
    schedule_minute INTEGER NOT NULL DEFAULT 0,
    exclude_author_notes INTEGER NOT NULL DEFAULT 1,
    min_new_chapters INTEGER NOT NULL DEFAULT 1,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_checked_at TEXT,
    last_synced_at TEXT,
    last_status TEXT NOT NULL DEFAULT 'idle',
    last_error TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id INTEGER REFERENCES stories(id) ON DELETE CASCADE,
    story_title TEXT NOT NULL,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    chapter_range_label TEXT DEFAULT '',
    chapters_downloaded INTEGER NOT NULL DEFAULT 0,
    output_filename TEXT DEFAULT '',
    output_path TEXT DEFAULT '',
    log_output TEXT DEFAULT '',
    error_message TEXT DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "custom_css": config.DEFAULT_EINK_CSS,
    "extra_personal_ini": "",
    "slow_down_sleep_time": "2",
    "grimmory_url": "",
    "grimmory_username": "",
    "grimmory_password": "",
    "grimmory_shelf_name": "Kobo",
}


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db_path(db_path: Path | None = None) -> Path:
    return db_path or config.DB_PATH


@contextmanager
def connect(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a configured SQLite connection with WAL and foreign keys enabled."""
    path = get_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> None:
    """Initialize tables and seed default settings."""
    with connect(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )


def _row_to_story(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    d["exclude_author_notes"] = bool(d["exclude_author_notes"])
    d["enabled"] = bool(d["enabled"])
    return d


def list_stories(db_path: Path | None = None) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM stories ORDER BY LOWER(title) ASC, id ASC"
        ).fetchall()
        return [_row_to_story(r) for r in rows if r is not None]


def get_story(story_id: int, db_path: Path | None = None) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM stories WHERE id = ?", (story_id,)).fetchone()
        return _row_to_story(row)


def get_story_by_fiction_id(
    fiction_id: str, db_path: Path | None = None
) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM stories WHERE fiction_id = ?", (str(fiction_id),)
        ).fetchone()
        return _row_to_story(row)


def create_story(data: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    now = utc_now_iso()
    with connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO stories (
                url, fiction_id, title, author,
                last_chapter_number, last_chapter_index,
                last_chapter_url, last_chapter_id, last_chapter_title,
                latest_known_chapter_count, latest_known_chapter_number,
                schedule_type, schedule_day, schedule_hour, schedule_minute,
                exclude_author_notes, min_new_chapters, enabled,
                last_status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'idle', ?, ?)
            """,
            (
                data["url"],
                data["fiction_id"],
                data["title"],
                data.get("author", ""),
                data.get("last_chapter_number"),
                data.get("last_chapter_index"),
                data.get("last_chapter_url"),
                data.get("last_chapter_id"),
                data.get("last_chapter_title", ""),
                data.get("latest_known_chapter_count"),
                data.get("latest_known_chapter_number"),
                data.get("schedule_type", "weekly"),
                int(data.get("schedule_day", 5)),
                int(data.get("schedule_hour", 6)),
                int(data.get("schedule_minute", 0)),
                1 if data.get("exclude_author_notes", True) else 0,
                max(1, int(data.get("min_new_chapters", 1))),
                1 if data.get("enabled", True) else 0,
                now,
                now,
            ),
        )
        story_id = int(cursor.lastrowid)
    created = get_story(story_id, db_path)
    assert created is not None
    return created


def update_story(
    story_id: int,
    updates: dict[str, Any],
    *,
    reset_anchor_on_chapter_change: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    existing = get_story(story_id, db_path)
    if existing is None:
        return None

    fields = dict(updates)
    if (
        reset_anchor_on_chapter_change
        and "last_chapter_number" in fields
        and fields["last_chapter_number"] != existing["last_chapter_number"]
    ):
        fields["last_chapter_url"] = None
        fields["last_chapter_id"] = None
        fields["last_chapter_index"] = None
        fields["last_chapter_title"] = ""

    allowed_columns = {
        "url",
        "fiction_id",
        "title",
        "author",
        "last_chapter_number",
        "last_chapter_index",
        "last_chapter_url",
        "last_chapter_id",
        "last_chapter_title",
        "latest_known_chapter_count",
        "latest_known_chapter_number",
        "schedule_type",
        "schedule_day",
        "schedule_hour",
        "schedule_minute",
        "exclude_author_notes",
        "min_new_chapters",
        "enabled",
        "last_checked_at",
        "last_synced_at",
        "last_status",
        "last_error",
    }

    set_clauses: list[str] = []
    values: list[Any] = []
    for key, value in fields.items():
        if key not in allowed_columns:
            continue
        if key in ("exclude_author_notes", "enabled"):
            value = 1 if value else 0
        set_clauses.append(f"{key} = ?")
        values.append(value)

    if not set_clauses:
        return existing

    set_clauses.append("updated_at = ?")
    values.append(utc_now_iso())
    values.append(story_id)

    with connect(db_path) as conn:
        conn.execute(
            f"UPDATE stories SET {', '.join(set_clauses)} WHERE id = ?",
            values,
        )
    return get_story(story_id, db_path)


def delete_story(story_id: int, db_path: Path | None = None) -> bool:
    with connect(db_path) as conn:
        cursor = conn.execute("DELETE FROM stories WHERE id = ?", (story_id,))
        return cursor.rowcount > 0


def create_sync_run(
    story_id: int,
    story_title: str,
    trigger: str,
    db_path: Path | None = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    with connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO sync_runs (
                story_id, story_title, trigger, status, started_at
            ) VALUES (?, ?, ?, 'running', ?)
            """,
            (story_id, story_title, trigger, now),
        )
        run_id = int(cursor.lastrowid)
    run = get_sync_run(run_id, db_path)
    assert run is not None
    return run


def finish_sync_run(
    run_id: int,
    *,
    status: str,
    chapter_range_label: str = "",
    chapters_downloaded: int = 0,
    output_filename: str = "",
    output_path: str = "",
    log_output: str = "",
    error_message: str = "",
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        conn.execute(
            """
            UPDATE sync_runs
            SET status = ?,
                chapter_range_label = ?,
                chapters_downloaded = ?,
                output_filename = ?,
                output_path = ?,
                log_output = ?,
                error_message = ?,
                finished_at = ?
            WHERE id = ?
            """,
            (
                status,
                chapter_range_label,
                chapters_downloaded,
                output_filename,
                output_path,
                log_output,
                error_message,
                utc_now_iso(),
                run_id,
            ),
        )
    return get_sync_run(run_id, db_path)


def append_sync_run_log(
    run_id: int,
    line: str,
    db_path: Path | None = None,
) -> None:
    """Append a status/log line to an existing sync_runs record."""
    if not line:
        return
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT log_output FROM sync_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            return
        existing = (row["log_output"] or "").rstrip()
        updated = f"{existing}\n{line}" if existing else line
        conn.execute(
            "UPDATE sync_runs SET log_output = ? WHERE id = ?",
            (updated, run_id),
        )


def list_sync_runs(
    limit: int = 50,
    story_id: int | None = None,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        if story_id is not None:
            rows = conn.execute(
                """
                SELECT id, story_id, story_title, trigger, status,
                       chapter_range_label, chapters_downloaded,
                       output_filename, output_path, error_message,
                       started_at, finished_at
                FROM sync_runs
                WHERE story_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (story_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, story_id, story_title, trigger, status,
                       chapter_range_label, chapters_downloaded,
                       output_filename, output_path, error_message,
                       started_at, finished_at
                FROM sync_runs
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_sync_run(run_id: int, db_path: Path | None = None) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM sync_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        return dict(row) if row is not None else None


def get_settings(db_path: Path | None = None) -> dict[str, str]:
    with connect(db_path) as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    merged = dict(DEFAULT_SETTINGS)
    for row in rows:
        merged[row["key"]] = row["value"]
    return merged


def update_settings(updates: dict[str, str], db_path: Path | None = None) -> dict[str, str]:
    with connect(db_path) as conn:
        for key, value in updates.items():
            if key not in DEFAULT_SETTINGS:
                continue
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(value)),
            )
    return get_settings(db_path)
