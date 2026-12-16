"""Async sync orchestration for incremental and custom-range Royal Road downloads."""

from __future__ import annotations

import asyncio
import logging
import shutil
import uuid
from pathlib import Path
from typing import Any

from app import config, db, epub_builder, events, fanficfare_runner, grimmory_client, royalroad

logger = logging.getLogger(__name__)


class SyncConflictError(RuntimeError):
    """Raised when a sync is already running for the requested story."""


class StoryNotFoundError(LookupError):
    """Raised when a story ID does not exist."""


_story_locks: dict[int, asyncio.Lock] = {}
_active_story_ids: set[int] = set()
_global_fetch_lock = asyncio.Lock()
_grimmory_tasks: set[asyncio.Task[Any]] = set()


def resolve_grimmory_config(settings: dict[str, str] | None = None) -> grimmory_client.GrimmoryConfig:
    """Build GrimmoryConfig from saved DB settings with env var fallbacks."""
    s = settings if settings is not None else db.get_settings()
    url = (s.get("grimmory_url") or config.GRIMMORY_URL).strip()
    username = (s.get("grimmory_username") or config.GRIMMORY_USERNAME).strip()
    password = s.get("grimmory_password") or config.GRIMMORY_PASSWORD
    shelf_name = (s.get("grimmory_shelf_name") or config.GRIMMORY_SHELF_NAME or "Kobo").strip()
    return grimmory_client.GrimmoryConfig(
        url=url,
        username=username,
        password=password,
        shelf_name=shelf_name or "Kobo",
    )


async def assign_exported_book_to_grimmory(
    run_id: int,
    filename: str,
    book_title: str,
    db_path: Path | None = None,
) -> None:
    """Wait for Grimmory to index the new EPUB and assign it to the target shelf."""
    cfg = resolve_grimmory_config(db.get_settings(db_path=db_path))
    if not cfg.is_configured:
        return
    try:
        msg = await asyncio.to_thread(
            grimmory_client.wait_and_assign_to_kobo_shelf,
            cfg,
            filename=filename,
            book_title=book_title,
        )
        db.append_sync_run_log(run_id, msg, db_path=db_path)
        events.publish("run_log_updated", {"run_id": run_id})
    except Exception as exc:
        logger.warning("Grimmory shelf assignment failed for %s: %s", filename, exc)
        db.append_sync_run_log(run_id, f"Grimmory auto-add warning: {exc}", db_path=db_path)
        events.publish("run_log_updated", {"run_id": run_id})


def _schedule_grimmory_assign(
    *,
    run_id: int,
    filename: str,
    book_title: str,
    settings: dict[str, str],
    db_path: Path | None = None,
) -> None:
    if not resolve_grimmory_config(settings).is_configured:
        return
    task = asyncio.create_task(
        assign_exported_book_to_grimmory(
            run_id=run_id,
            filename=filename,
            book_title=book_title,
            db_path=db_path,
        )
    )
    _grimmory_tasks.add(task)
    task.add_done_callback(_grimmory_tasks.discard)


def _get_story_lock(story_id: int) -> asyncio.Lock:
    lock = _story_locks.get(story_id)
    if lock is None:
        lock = asyncio.Lock()
        _story_locks[story_id] = lock
    return lock


def is_story_running(story_id: int) -> bool:
    """Return True if a sync task is currently running for story_id."""
    return story_id in _active_story_ids


def get_running_story_ids() -> set[int]:
    """Return a copy of currently running story IDs."""
    return set(_active_story_ids)


def _last_numbered_chapter(chapters: list[royalroad.ChapterInfo]) -> int | None:
    for chap in reversed(chapters):
        if chap.chapter_number is not None:
            return chap.chapter_number
    return None


def _execute_incremental_sync_blocking(
    story: dict[str, Any],
    settings: dict[str, str],
    output_dir: Path,
    staging_dir: Path,
    db_path: Path | None,
    run_id: int,
) -> dict[str, Any]:
    personal_ini = fanficfare_runner.build_personal_ini(
        custom_css=settings["custom_css"],
        exclude_author_notes=bool(story["exclude_author_notes"]),
        extra_ini=settings["extra_personal_ini"],
        slow_down_sleep_time=settings["slow_down_sleep_time"],
    )

    toc = royalroad.inspect_story_toc(story["url"], personal_ini_content=personal_ini)
    latest_num = _last_numbered_chapter(toc.chapters)
    series_title = story["title"].strip() or toc.title

    db.update_story(
        story["id"],
        {
            "author": toc.author or story["author"],
            "latest_known_chapter_count": len(toc.chapters),
            "latest_known_chapter_number": latest_num,
            "last_checked_at": db.utc_now_iso(),
        },
        db_path=db_path,
    )

    new_chapters = royalroad.resolve_new_chapters(toc, story)
    min_new = max(1, int(story.get("min_new_chapters", 1)))

    if not new_chapters:
        log_msg = (
            f"Checked {series_title}: {len(toc.chapters)} live chapters on Royal Road; "
            "no new chapters found."
        )
        db.update_story(
            story["id"],
            {"last_status": "no_new_chapters", "last_error": ""},
            db_path=db_path,
        )
        finished = db.finish_sync_run(
            run_id,
            status="no_new_chapters",
            log_output=log_msg,
            db_path=db_path,
        )
        assert finished is not None
        return finished

    if len(new_chapters) < min_new:
        range_label, _ = royalroad.format_range_label(new_chapters)
        log_msg = (
            f"Checked {series_title}: {len(new_chapters)} new chapter(s) ({range_label}) "
            f"below minimum batch threshold ({min_new}). Waiting for more chapters."
        )
        db.update_story(
            story["id"],
            {"last_status": "no_new_chapters", "last_error": ""},
            db_path=db_path,
        )
        finished = db.finish_sync_run(
            run_id,
            status="no_new_chapters",
            chapter_range_label=range_label,
            log_output=log_msg,
            db_path=db_path,
        )
        assert finished is not None
        return finished

    range_label, series_index = royalroad.format_range_label(new_chapters)
    book_title = f"{series_title} - {range_label}"
    filename = f"{fanficfare_runner.sanitize_filename(book_title)}.epub"
    unique_id = (
        f"urn:royalroader:{story['fiction_id']}:"
        f"{range_label.lower().replace(' ', '-')}"
    )

    staging_epub: Path | None = None
    try:
        staging_epub, cli_log = fanficfare_runner.run_fanficfare_cli(
            story_url=story["url"],
            start_index=new_chapters[0].index,
            end_index=new_chapters[-1].index,
            personal_ini_content=personal_ini,
            staging_dir=staging_dir,
        )
        fanficfare_runner.postprocess_epub(
            staging_epub,
            book_title=book_title,
            series_name=series_title,
            series_index=series_index,
            unique_id=unique_id,
            extra_css=settings["custom_css"],
        )
        exported_path = fanficfare_runner.atomic_export_epub(
            staging_epub, output_dir, filename
        )
    finally:
        if staging_epub is not None and staging_epub.parent.exists():
            shutil.rmtree(staging_epub.parent, ignore_errors=True)

    last_chap = new_chapters[-1]
    tracked_num = _last_numbered_chapter(new_chapters)
    if tracked_num is None:
        tracked_num = story.get("last_chapter_number")

    db.update_story(
        story["id"],
        {
            "last_chapter_number": tracked_num,
            "last_chapter_index": last_chap.index,
            "last_chapter_url": last_chap.url,
            "last_chapter_id": last_chap.chapter_id,
            "last_chapter_title": last_chap.title,
            "last_synced_at": db.utc_now_iso(),
            "last_status": "ok",
            "last_error": "",
        },
        db_path=db_path,
    )

    full_log = (
        f"Exported {len(new_chapters)} chapter(s) ({range_label}) to {exported_path}\n\n"
        f"{cli_log}"
    ).strip()

    finished = db.finish_sync_run(
        run_id,
        status="success",
        chapter_range_label=range_label,
        chapters_downloaded=len(new_chapters),
        output_filename=exported_path.name,
        output_path=str(exported_path),
        log_output=full_log,
        db_path=db_path,
    )
    assert finished is not None
    return finished


def _execute_custom_range_blocking(
    story: dict[str, Any],
    settings: dict[str, str],
    start: int,
    end: int,
    mode: str,
    update_tracker: bool,
    output_dir: Path,
    staging_dir: Path,
    db_path: Path | None,
    run_id: int,
) -> dict[str, Any]:
    personal_ini = fanficfare_runner.build_personal_ini(
        custom_css=settings["custom_css"],
        exclude_author_notes=bool(story["exclude_author_notes"]),
        extra_ini=settings["extra_personal_ini"],
        slow_down_sleep_time=settings["slow_down_sleep_time"],
    )

    toc = royalroad.inspect_story_toc(story["url"], personal_ini_content=personal_ini)
    selected = royalroad.resolve_custom_range(toc, start=start, end=end, mode=mode)
    series_title = story["title"].strip() or toc.title

    range_label, series_index = royalroad.format_range_label(selected)
    book_title = f"{series_title} - {range_label}"
    filename = f"{fanficfare_runner.sanitize_filename(book_title)}.epub"
    unique_id = (
        f"urn:royalroader:{story['fiction_id']}:custom:"
        f"{range_label.lower().replace(' ', '-')}"
    )

    staging_epub: Path | None = None
    try:
        staging_epub, cli_log = fanficfare_runner.run_fanficfare_cli(
            story_url=story["url"],
            start_index=selected[0].index,
            end_index=selected[-1].index,
            personal_ini_content=personal_ini,
            staging_dir=staging_dir,
        )
        fanficfare_runner.postprocess_epub(
            staging_epub,
            book_title=book_title,
            series_name=series_title,
            series_index=series_index,
            unique_id=unique_id,
            extra_css=settings["custom_css"],
        )
        exported_path = fanficfare_runner.atomic_export_epub(
            staging_epub, output_dir, filename
        )
    finally:
        if staging_epub is not None and staging_epub.parent.exists():
            shutil.rmtree(staging_epub.parent, ignore_errors=True)

    story_updates: dict[str, Any] = {
        "last_checked_at": db.utc_now_iso(),
        "last_synced_at": db.utc_now_iso(),
        "last_status": "ok",
        "last_error": "",
    }
    if update_tracker:
        last_chap = selected[-1]
        tracked_num = _last_numbered_chapter(selected)
        if tracked_num is not None:
            story_updates["last_chapter_number"] = tracked_num
        story_updates["last_chapter_index"] = last_chap.index
        story_updates["last_chapter_url"] = last_chap.url
        story_updates["last_chapter_id"] = last_chap.chapter_id
        story_updates["last_chapter_title"] = last_chap.title

    db.update_story(story["id"], story_updates, db_path=db_path)

    full_log = (
        f"Custom range exported {len(selected)} chapter(s) ({range_label}) "
        f"to {exported_path}\n\n{cli_log}"
    ).strip()

    finished = db.finish_sync_run(
        run_id,
        status="success",
        chapter_range_label=range_label,
        chapters_downloaded=len(selected),
        output_filename=exported_path.name,
        output_path=str(exported_path),
        log_output=full_log,
        db_path=db_path,
    )
    assert finished is not None
    return finished


async def sync_story(
    story_id: int,
    trigger: str = "manual",
    *,
    output_dir: Path | None = None,
    staging_dir: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Run an incremental check & EPUB build for a single story."""
    story = db.get_story(story_id, db_path=db_path)
    if story is None:
        raise StoryNotFoundError(f"Story {story_id} not found")

    story_lock = _get_story_lock(story_id)
    if story_lock.locked() or story_id in _active_story_ids:
        raise SyncConflictError(f"Sync already running for {story['title']}")

    target_output = output_dir or config.OUTPUT_DIR
    target_staging = staging_dir or config.STAGING_DIR

    async with story_lock:
        _active_story_ids.add(story_id)
        run = db.create_sync_run(story_id, story["title"], trigger, db_path=db_path)
        db.update_story(
            story_id,
            {"last_status": "running", "last_error": ""},
            db_path=db_path,
        )
        events.publish("run_updated", {"story_id": story_id, "run_id": run["id"], "status": "running"})
        try:
            async with _global_fetch_lock:
                fresh_story = db.get_story(story_id, db_path=db_path) or story
                settings = db.get_settings(db_path=db_path)
                finished = await asyncio.to_thread(
                    _execute_incremental_sync_blocking,
                    fresh_story,
                    settings,
                    target_output,
                    target_staging,
                    db_path,
                    run["id"],
                )
                if finished["status"] == "success" and finished.get("output_filename"):
                    _schedule_grimmory_assign(
                        run_id=finished["id"],
                        filename=finished["output_filename"],
                        book_title=f"{fresh_story['title'].strip()} - {finished['chapter_range_label']}",
                        settings=settings,
                        db_path=db_path,
                    )
                events.publish("run_updated", {"story_id": story_id, "run_id": finished["id"], "status": finished["status"]})
                return finished
        except Exception as exc:
            logger.exception("Sync failed for story_id=%s", story_id)
            err_msg = str(exc)
            db.update_story(
                story_id,
                {
                    "last_checked_at": db.utc_now_iso(),
                    "last_status": "error",
                    "last_error": err_msg,
                },
                db_path=db_path,
            )
            finished = db.finish_sync_run(
                run["id"],
                status="error",
                error_message=err_msg,
                log_output=err_msg,
                db_path=db_path,
            )
            assert finished is not None
            events.publish("run_updated", {"story_id": story_id, "run_id": finished["id"], "status": "error"})
            return finished
        finally:
            _active_story_ids.discard(story_id)


async def sync_custom_range(
    story_id: int,
    *,
    start: int,
    end: int,
    mode: str = "chapter_number",
    update_tracker: bool = False,
    output_dir: Path | None = None,
    staging_dir: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Fetch a custom chapter range EPUB for an existing story."""
    story = db.get_story(story_id, db_path=db_path)
    if story is None:
        raise StoryNotFoundError(f"Story {story_id} not found")

    story_lock = _get_story_lock(story_id)
    if story_lock.locked() or story_id in _active_story_ids:
        raise SyncConflictError(f"Sync already running for {story['title']}")

    target_output = output_dir or config.OUTPUT_DIR
    target_staging = staging_dir or config.STAGING_DIR

    async with story_lock:
        _active_story_ids.add(story_id)
        run = db.create_sync_run(
            story_id, story["title"], "custom_range", db_path=db_path
        )
        db.update_story(
            story_id,
            {"last_status": "running", "last_error": ""},
            db_path=db_path,
        )
        events.publish("run_updated", {"story_id": story_id, "run_id": run["id"], "status": "running"})
        try:
            async with _global_fetch_lock:
                fresh_story = db.get_story(story_id, db_path=db_path) or story
                settings = db.get_settings(db_path=db_path)
                finished = await asyncio.to_thread(
                    _execute_custom_range_blocking,
                    fresh_story,
                    settings,
                    start,
                    end,
                    mode,
                    update_tracker,
                    target_output,
                    target_staging,
                    db_path,
                    run["id"],
                )
                if finished["status"] == "success" and finished.get("output_filename"):
                    _schedule_grimmory_assign(
                        run_id=finished["id"],
                        filename=finished["output_filename"],
                        book_title=f"{fresh_story['title'].strip()} - {finished['chapter_range_label']}",
                        settings=settings,
                        db_path=db_path,
                    )
                events.publish("run_updated", {"story_id": story_id, "run_id": finished["id"], "status": finished["status"]})
                return finished
        except Exception as exc:
            logger.exception("Custom range sync failed for story_id=%s", story_id)
            err_msg = str(exc)
            db.update_story(
                story_id,
                {
                    "last_checked_at": db.utc_now_iso(),
                    "last_status": "error",
                    "last_error": err_msg,
                },
                db_path=db_path,
            )
            finished = db.finish_sync_run(
                run["id"],
                status="error",
                error_message=err_msg,
                log_output=err_msg,
                db_path=db_path,
            )
            assert finished is not None
            events.publish("run_updated", {"story_id": story_id, "run_id": finished["id"], "status": "error"})
            return finished
        finally:
            _active_story_ids.discard(story_id)


async def sync_all_enabled(trigger: str = "manual") -> list[dict[str, Any]]:
    """Sequentially check all enabled stories."""
    results: list[dict[str, Any]] = []
    for story in db.list_stories():
        if not story["enabled"]:
            continue
        if is_story_running(story["id"]):
            continue
        try:
            results.append(await sync_story(story["id"], trigger=trigger))
        except SyncConflictError:
            continue
    return results


def _execute_ingest_blocking(
    story: dict[str, Any],
    settings: dict[str, str],
    chapters: list[epub_builder.IngestChapter],
    exclude_notes: bool,
    update_tracker: bool,
    output_dir: Path,
    staging_dir: Path,
    db_path: Path | None,
    run_id: int,
) -> dict[str, Any]:
    chapter_infos = [
        royalroad.ChapterInfo(
            index=idx,
            url=c.url,
            chapter_id=c.chapter_id or royalroad.extract_chapter_id(c.url),
            title=c.title,
            chapter_number=(
                c.chapter_number
                if c.chapter_number is not None
                else royalroad.parse_chapter_number(c.title)
            ),
        )
        for idx, c in enumerate(chapters, start=1)
    ]

    series_title = story["title"].strip()
    range_label, series_index = royalroad.format_range_label(chapter_infos)
    book_title = f"{series_title} - {range_label}"
    filename = f"{fanficfare_runner.sanitize_filename(book_title)}.epub"
    unique_id = (
        f"urn:royalroader:{story['fiction_id']}:ingest:"
        f"{range_label.lower().replace(' ', '-')}"
    )

    staging_dir.mkdir(parents=True, exist_ok=True)
    run_dir = staging_dir / f"ingest_{uuid.uuid4().hex[:10]}"
    run_dir.mkdir(parents=True, exist_ok=True)
    staging_epub = run_dir / "story.epub"

    try:
        epub_builder.build_epub_from_chapters(
            output_path=staging_epub,
            book_title=book_title,
            series_name=series_title,
            series_index=series_index,
            author=story.get("author", ""),
            unique_id=unique_id,
            chapters=chapters,
            custom_css=settings["custom_css"],
            exclude_author_notes=exclude_notes,
            source_url=story["url"],
        )
        exported_path = fanficfare_runner.atomic_export_epub(
            staging_epub, output_dir, filename
        )
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)

    now = db.utc_now_iso()
    story_updates: dict[str, Any] = {
        "last_checked_at": now,
        "last_synced_at": now,
        "last_status": "ok",
        "last_error": "",
    }
    if update_tracker:
        last_info = chapter_infos[-1]
        tracked_num = _last_numbered_chapter(chapter_infos)
        if tracked_num is not None:
            story_updates["last_chapter_number"] = tracked_num
            story_updates["latest_known_chapter_number"] = max(
                tracked_num,
                story.get("latest_known_chapter_number") or 0,
            )
        story_updates["last_chapter_url"] = last_info.url
        story_updates["last_chapter_id"] = last_info.chapter_id
        story_updates["last_chapter_title"] = last_info.title

    db.update_story(story["id"], story_updates, db_path=db_path)

    log_msg = (
        f"Ingested {len(chapters)} chapter(s) ({range_label}) from browser extension "
        f"-> {exported_path}"
    )
    finished = db.finish_sync_run(
        run_id,
        status="success",
        chapter_range_label=range_label,
        chapters_downloaded=len(chapters),
        output_filename=exported_path.name,
        output_path=str(exported_path),
        log_output=log_msg,
        db_path=db_path,
    )
    assert finished is not None
    return finished


async def ingest_chapters(
    *,
    story_url: str,
    title: str,
    author: str = "",
    chapters: list[epub_builder.IngestChapter],
    exclude_author_notes: bool | None = None,
    update_tracker: bool = True,
    trigger: str = "extension",
    output_dir: Path | None = None,
    staging_dir: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Package browser-extracted chapters into a Kobo EPUB and export to Bookdrop."""
    if not chapters:
        raise ValueError("At least one chapter is required")

    normalized_url = royalroad.normalize_story_url(story_url)
    fiction_id = royalroad.extract_fiction_id(normalized_url)

    story = db.get_story_by_fiction_id(fiction_id, db_path=db_path)
    story_created = False
    if story is None:
        story = db.create_story(
            {
                "url": normalized_url,
                "fiction_id": fiction_id,
                "title": (title or "").strip() or f"Royal Road Fiction {fiction_id}",
                "author": (author or "").strip(),
                "schedule_type": "manual",
                "exclude_author_notes": True if exclude_author_notes is None else exclude_author_notes,
                "enabled": True,
            },
            db_path=db_path,
        )
        story_created = True
    elif author and not story.get("author"):
        story = db.update_story(story["id"], {"author": author.strip()}, db_path=db_path) or story

    story_id = int(story["id"])
    story_lock = _get_story_lock(story_id)
    if story_lock.locked() or story_id in _active_story_ids:
        raise SyncConflictError(f"Sync already running for {story['title']}")

    target_output = output_dir or config.OUTPUT_DIR
    target_staging = staging_dir or config.STAGING_DIR
    effective_exclude_notes = (
        bool(story["exclude_author_notes"])
        if exclude_author_notes is None
        else bool(exclude_author_notes)
    )

    async with story_lock:
        _active_story_ids.add(story_id)
        run = db.create_sync_run(story_id, story["title"], trigger, db_path=db_path)
        db.update_story(
            story_id,
            {"last_status": "running", "last_error": ""},
            db_path=db_path,
        )
        events.publish("run_updated", {"story_id": story_id, "run_id": run["id"], "status": "running"})
        try:
            settings = db.get_settings(db_path=db_path)
            finished = await asyncio.to_thread(
                _execute_ingest_blocking,
                story,
                settings,
                chapters,
                effective_exclude_notes,
                update_tracker,
                target_output,
                target_staging,
                db_path,
                run["id"],
            )
            _schedule_grimmory_assign(
                run_id=finished["id"],
                filename=finished["output_filename"],
                book_title=f"{story['title'].strip()} - {finished['chapter_range_label']}",
                settings=settings,
                db_path=db_path,
            )
            events.publish("run_updated", {"story_id": story_id, "run_id": finished["id"], "status": finished["status"]})
            return {
                "run_id": finished["id"],
                "story_id": story_id,
                "story_created": story_created,
                "status": finished["status"],
                "chapter_range_label": finished["chapter_range_label"],
                "chapters_downloaded": finished["chapters_downloaded"],
                "output_filename": finished["output_filename"],
                "output_path": finished["output_path"],
            }
        except Exception as exc:
            logger.exception("Ingest failed for story_id=%s", story_id)
            err_msg = str(exc)
            db.update_story(
                story_id,
                {
                    "last_checked_at": db.utc_now_iso(),
                    "last_status": "error",
                    "last_error": err_msg,
                },
                db_path=db_path,
            )
            db.finish_sync_run(
                run["id"],
                status="error",
                error_message=err_msg,
                log_output=err_msg,
                db_path=db_path,
            )
            events.publish("run_updated", {"story_id": story_id, "run_id": run["id"], "status": "error"})
            raise
        finally:
            _active_story_ids.discard(story_id)
