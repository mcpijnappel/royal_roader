"""FastAPI application and REST API for Royal Roader."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app import config, db, epub_builder, fanficfare_runner, royalroad, scheduler, sync_service

APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))

_background_tasks: set[asyncio.Task[Any]] = set()


def _track_task(coro: Any) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


@asynccontextmanager
async def lifespan(_app: FastAPI):
    config.ensure_runtime_dirs()
    db.init_db()
    scheduler.start_scheduler()
    try:
        yield
    finally:
        scheduler.shutdown_scheduler()


app = FastAPI(title="Royal Roader", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^(chrome-extension|moz-extension)://.*$",
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")


class InspectRequest(BaseModel):
    url: str = Field(..., min_length=1)


class StoryCreate(BaseModel):
    url: str = Field(..., min_length=1)
    title: str | None = None
    author: str = ""
    last_chapter_number: int | None = Field(default=None, ge=0)
    schedule_type: Literal["manual", "daily", "weekly"] = "weekly"
    schedule_day: int = Field(default=5, ge=0, le=6)
    schedule_hour: int = Field(default=6, ge=0, le=23)
    schedule_minute: int = Field(default=0, ge=0, le=59)
    exclude_author_notes: bool = True
    min_new_chapters: int = Field(default=1, ge=1, le=100)
    enabled: bool = True


class StoryUpdate(BaseModel):
    url: str | None = None
    title: str | None = None
    author: str | None = None
    last_chapter_number: int | None = Field(default=None, ge=0)
    clear_last_chapter_number: bool = False
    schedule_type: Literal["manual", "daily", "weekly"] | None = None
    schedule_day: int | None = Field(default=None, ge=0, le=6)
    schedule_hour: int | None = Field(default=None, ge=0, le=23)
    schedule_minute: int | None = Field(default=None, ge=0, le=59)
    exclude_author_notes: bool | None = None
    min_new_chapters: int | None = Field(default=None, ge=1, le=100)
    enabled: bool | None = None


class CustomRangeRequest(BaseModel):
    start: int = Field(..., ge=0)
    end: int = Field(..., ge=0)
    mode: Literal["chapter_number", "toc_index"] = "chapter_number"
    update_tracker: bool = False


class SettingsUpdate(BaseModel):
    custom_css: str | None = None
    extra_personal_ini: str | None = None
    slow_down_sleep_time: str | None = None


class IngestChapterPayload(BaseModel):
    url: str = Field(..., min_length=1)
    chapter_id: str | None = None
    title: str = Field(..., min_length=1)
    chapter_number: int | None = None
    html: str = Field(..., min_length=1)
    hidden_classes: list[str] = Field(default_factory=list)
    is_full_page: bool = False


class IngestChaptersRequest(BaseModel):
    story_url: str = Field(..., min_length=1)
    title: str = ""
    author: str = ""
    exclude_author_notes: bool | None = None
    update_tracker: bool = True
    chapters: list[IngestChapterPayload] = Field(..., min_length=1)


def _verify_api_token(request: Request) -> None:
    expected = config.get_api_token()
    if not expected:
        return
    provided = request.headers.get("X-API-Key", "").strip()
    if provided != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


def _enrich_story(story: dict[str, Any]) -> dict[str, Any]:
    enriched = dict(story)
    enriched["next_run_at"] = scheduler.get_next_run_time(story["id"])
    enriched["is_running"] = sync_service.is_story_running(story["id"])
    return enriched


def _list_bookdrop_epubs(limit: int = 25) -> list[dict[str, Any]]:
    if not config.OUTPUT_DIR.exists():
        return []
    files = sorted(
        config.OUTPUT_DIR.glob("*.epub"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    return [
        {
            "name": p.name,
            "size_kb": round(p.stat().st_size / 1024, 1),
        }
        for p in files
    ]


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "output_dir": str(config.OUTPUT_DIR),
            "tz": config.TZ,
        },
    )


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "output_dir": str(config.OUTPUT_DIR),
        "output_dir_writable": config.is_output_dir_writable(),
        "stories_count": len(db.list_stories()),
    }


@app.get("/api/stories")
async def list_stories() -> list[dict[str, Any]]:
    return [_enrich_story(s) for s in db.list_stories()]


@app.post("/api/stories/inspect")
async def inspect_story(payload: InspectRequest) -> dict[str, Any]:
    try:
        normalized_url = royalroad.normalize_story_url(payload.url)
        fiction_id = royalroad.extract_fiction_id(normalized_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    settings = db.get_settings()
    ini = fanficfare_runner.build_personal_ini(
        custom_css=settings["custom_css"],
        exclude_author_notes=True,
        extra_ini=settings["extra_personal_ini"],
        slow_down_sleep_time=settings["slow_down_sleep_time"],
    )
    try:
        toc = await asyncio.to_thread(
            royalroad.inspect_story_toc, normalized_url, personal_ini_content=ini
        )
    except Exception:
        return {
            "blocked": True,
            "url": normalized_url,
            "fiction_id": fiction_id,
            "title": royalroad.title_from_url_slug(normalized_url),
            "author": "",
            "chapter_count": 0,
            "first_chapter_number": None,
            "latest_chapter_number": None,
            "chapters_preview": [],
            "warning": (
                "Royal Road blocked direct server inspection (likely Cloudflare 403). "
                "Title was filled from the URL — save the story and use the browser extension to sync chapters."
            ),
        }

    numbered = [c.chapter_number for c in toc.chapters if c.chapter_number is not None]
    return {
        "blocked": False,
        "url": toc.url,
        "fiction_id": toc.fiction_id,
        "title": toc.title,
        "author": toc.author,
        "chapter_count": len(toc.chapters),
        "first_chapter_number": numbered[0] if numbered else None,
        "latest_chapter_number": numbered[-1] if numbered else None,
        "chapters_preview": [
            {
                "index": c.index,
                "title": c.title,
                "chapter_number": c.chapter_number,
                "chapter_id": c.chapter_id,
            }
            for c in toc.chapters[-20:]
        ],
    }


@app.post("/api/stories", status_code=201)
async def create_story(payload: StoryCreate) -> dict[str, Any]:
    try:
        normalized_url = royalroad.normalize_story_url(payload.url)
        fiction_id = royalroad.extract_fiction_id(normalized_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    for existing in db.list_stories():
        if existing["fiction_id"] == fiction_id or existing["url"] == normalized_url:
            raise HTTPException(
                status_code=409,
                detail=f"Fiction {fiction_id} is already tracked ({existing['title']})",
            )

    title = (payload.title or "").strip()
    author = payload.author.strip()
    if not title:
        title = royalroad.title_from_url_slug(normalized_url)

    created = db.create_story(
        {
            "url": normalized_url,
            "fiction_id": fiction_id,
            "title": title,
            "author": author,
            "last_chapter_number": payload.last_chapter_number,
            "schedule_type": payload.schedule_type,
            "schedule_day": payload.schedule_day,
            "schedule_hour": payload.schedule_hour,
            "schedule_minute": payload.schedule_minute,
            "exclude_author_notes": payload.exclude_author_notes,
            "min_new_chapters": payload.min_new_chapters,
            "enabled": payload.enabled,
        }
    )
    scheduler.sync_jobs_from_db()
    return _enrich_story(created)


@app.put("/api/stories/{story_id}")
async def update_story(story_id: int, payload: StoryUpdate) -> dict[str, Any]:
    existing = db.get_story(story_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Story not found")

    updates = payload.model_dump(exclude_unset=True)
    clear_num = updates.pop("clear_last_chapter_number", False)
    if clear_num:
        updates["last_chapter_number"] = None

    if "url" in updates and updates["url"] is not None:
        try:
            updates["url"] = royalroad.normalize_story_url(updates["url"])
            updates["fiction_id"] = royalroad.extract_fiction_id(updates["url"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    updated = db.update_story(
        story_id,
        updates,
        reset_anchor_on_chapter_change=True,
    )
    assert updated is not None
    scheduler.sync_jobs_from_db()
    return _enrich_story(updated)


@app.delete("/api/stories/{story_id}")
async def delete_story(story_id: int) -> dict[str, Any]:
    if sync_service.is_story_running(story_id):
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a story while a sync is running for it",
        )
    deleted = db.delete_story(story_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Story not found")
    scheduler.sync_jobs_from_db()
    return {"deleted": True, "id": story_id}


@app.post("/api/stories/{story_id}/sync", status_code=202)
async def trigger_story_sync(story_id: int) -> dict[str, Any]:
    story = db.get_story(story_id)
    if story is None:
        raise HTTPException(status_code=404, detail="Story not found")
    if sync_service.is_story_running(story_id):
        raise HTTPException(status_code=409, detail="Sync already running for this story")

    _track_task(sync_service.sync_story(story_id, trigger="manual"))
    return {"status": "started", "story_id": story_id}


@app.get("/api/stories/{story_id}/chapters")
async def list_story_chapters(story_id: int) -> dict[str, Any]:
    story = db.get_story(story_id)
    if story is None:
        raise HTTPException(status_code=404, detail="Story not found")

    settings = db.get_settings()
    ini = fanficfare_runner.build_personal_ini(
        custom_css=settings["custom_css"],
        exclude_author_notes=bool(story["exclude_author_notes"]),
        extra_ini=settings["extra_personal_ini"],
        slow_down_sleep_time=settings["slow_down_sleep_time"],
    )
    try:
        toc = await asyncio.to_thread(
            royalroad.inspect_story_toc, story["url"], personal_ini_content=ini
        )
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=(
                "Royal Road blocked direct server chapter loading (likely Cloudflare 403). "
                "Use the browser extension from a Royal Road tab instead."
            ),
        ) from exc

    return {
        "story_id": story_id,
        "title": toc.title,
        "chapter_count": len(toc.chapters),
        "chapters": [
            {
                "index": c.index,
                "title": c.title,
                "chapter_number": c.chapter_number,
                "chapter_id": c.chapter_id,
            }
            for c in toc.chapters
        ],
    }


@app.post("/api/stories/{story_id}/custom-range", status_code=202)
async def trigger_custom_range(story_id: int, payload: CustomRangeRequest) -> dict[str, Any]:
    story = db.get_story(story_id)
    if story is None:
        raise HTTPException(status_code=404, detail="Story not found")
    if payload.start > payload.end:
        raise HTTPException(status_code=400, detail="Start must be <= end")
    if payload.mode == "toc_index" and payload.start < 1:
        raise HTTPException(status_code=400, detail="TOC index starts at 1")
    if sync_service.is_story_running(story_id):
        raise HTTPException(status_code=409, detail="Sync already running for this story")

    _track_task(
        sync_service.sync_custom_range(
            story_id,
            start=payload.start,
            end=payload.end,
            mode=payload.mode,
            update_tracker=payload.update_tracker,
        )
    )
    return {"status": "started", "story_id": story_id}


@app.post("/api/sync-all", status_code=202)
async def trigger_sync_all() -> dict[str, Any]:
    _track_task(sync_service.sync_all_enabled(trigger="manual"))
    return {"status": "started"}


@app.get("/api/runs")
async def list_runs(
    limit: int = Query(default=50, ge=1, le=200),
    story_id: int | None = Query(default=None),
) -> list[dict[str, Any]]:
    return db.list_sync_runs(limit=limit, story_id=story_id)


@app.get("/api/runs/{run_id}")
async def get_run(run_id: int) -> dict[str, Any]:
    run = db.get_sync_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    settings = db.get_settings()
    return {
        **settings,
        "default_css": config.DEFAULT_EINK_CSS,
        "personal_ini_preview": fanficfare_runner.build_personal_ini(
            custom_css=settings["custom_css"],
            exclude_author_notes=True,
            extra_ini=settings["extra_personal_ini"],
            slow_down_sleep_time=settings["slow_down_sleep_time"],
        ),
        "output_dir": str(config.OUTPUT_DIR),
        "output_dir_writable": config.is_output_dir_writable(),
        "bookdrop_epubs": _list_bookdrop_epubs(),
    }


@app.get("/api/stories/by-fiction/{fiction_id}")
async def get_story_by_fiction(fiction_id: str, request: Request) -> dict[str, Any]:
    _verify_api_token(request)
    story = db.get_story_by_fiction_id(fiction_id)
    if story is None:
        return {"tracked": False, "fiction_id": fiction_id}
    return {"tracked": True, "story": _enrich_story(story)}


@app.post("/api/ingest/chapters")
async def ingest_chapters_endpoint(
    payload: IngestChaptersRequest, request: Request
) -> dict[str, Any]:
    _verify_api_token(request)
    try:
        chapters = [
            epub_builder.IngestChapter(
                url=c.url,
                chapter_id=c.chapter_id,
                title=c.title,
                chapter_number=c.chapter_number,
                html=c.html,
                hidden_classes=c.hidden_classes,
                is_full_page=c.is_full_page,
            )
            for c in payload.chapters
        ]
        result = await sync_service.ingest_chapters(
            story_url=payload.story_url,
            title=payload.title,
            author=payload.author,
            chapters=chapters,
            exclude_author_notes=payload.exclude_author_notes,
            update_tracker=payload.update_tracker,
            trigger="extension",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sync_service.SyncConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to build EPUB: {exc}") from exc

    if result.get("story_created"):
        scheduler.sync_jobs_from_db()
    return result


@app.get("/api/extension/download")
async def download_extension_zip(
    request: Request,
    browser: Literal["chrome", "firefox"] = Query(default="chrome"),
) -> Response:
    ext_dir = config.EXTENSION_DIR
    if not ext_dir.exists() or not (ext_dir / "manifest.json").exists():
        raise HTTPException(status_code=404, detail="Extension bundle not found")

    server_url = str(request.base_url).rstrip("/")
    config_payload = json.dumps(
        {
            "defaultServerUrl": server_url,
            "requiresToken": bool(config.get_api_token()),
        },
        indent=2,
    ).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(ext_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ext_dir).as_posix()
            if rel == "config.json" or rel.startswith("."):
                continue
            if rel == "manifest.json" and browser == "firefox":
                manifest = json.loads(path.read_text(encoding="utf-8"))
                manifest["background"] = {"scripts": ["background.js"]}
                zf.writestr("manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
                continue
            zf.write(path, arcname=rel)
        zf.writestr("config.json", config_payload)

    filename = (
        "royal-roader-extension-firefox.zip"
        if browser == "firefox"
        else "royal-roader-extension.zip"
    )
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@app.put("/api/settings")
async def put_settings(payload: SettingsUpdate) -> dict[str, Any]:
    updates = {
        k: v
        for k, v in payload.model_dump(exclude_unset=True).items()
        if v is not None
    }
    if "slow_down_sleep_time" in updates:
        try:
            val = float(updates["slow_down_sleep_time"])
            if val < 0 or val > 60:
                raise ValueError("Delay must be between 0 and 60 seconds")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    settings = db.update_settings(updates)
    return {
        **settings,
        "default_css": config.DEFAULT_EINK_CSS,
        "personal_ini_preview": fanficfare_runner.build_personal_ini(
            custom_css=settings["custom_css"],
            exclude_author_notes=True,
            extra_ini=settings["extra_personal_ini"],
            slow_down_sleep_time=settings["slow_down_sleep_time"],
        ),
        "output_dir": str(config.OUTPUT_DIR),
        "output_dir_writable": config.is_output_dir_writable(),
        "bookdrop_epubs": _list_bookdrop_epubs(),
    }


@app.get("/api/stories/by-fiction/{fiction_id}")
async def get_story_by_fiction(fiction_id: str, request: Request) -> dict[str, Any]:
    _verify_api_token(request)
    story = db.get_story_by_fiction_id(fiction_id)
    if story is None:
        return {"tracked": False, "fiction_id": fiction_id}
    return {"tracked": True, "story": _enrich_story(story)}


@app.post("/api/ingest/chapters")
async def ingest_chapters_endpoint(
    payload: IngestChaptersRequest, request: Request
) -> dict[str, Any]:
    _verify_api_token(request)
    try:
        chapters = [
            epub_builder.IngestChapter(
                url=c.url,
                chapter_id=c.chapter_id,
                title=c.title,
                chapter_number=c.chapter_number,
                html=c.html,
                hidden_classes=c.hidden_classes,
                is_full_page=c.is_full_page,
            )
            for c in payload.chapters
        ]
        result = await sync_service.ingest_chapters(
            story_url=payload.story_url,
            title=payload.title,
            author=payload.author,
            chapters=chapters,
            exclude_author_notes=payload.exclude_author_notes,
            update_tracker=payload.update_tracker,
            trigger="extension",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sync_service.SyncConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to build EPUB: {exc}") from exc

    if result.get("story_created"):
        scheduler.sync_jobs_from_db()
    return result


@app.get("/api/extension/download")
async def download_extension_zip(
    request: Request,
    browser: Literal["chrome", "firefox"] = Query(default="chrome"),
) -> Response:
    ext_dir = config.EXTENSION_DIR
    if not ext_dir.exists() or not (ext_dir / "manifest.json").exists():
        raise HTTPException(status_code=404, detail="Extension bundle not found")

    server_url = str(request.base_url).rstrip("/")
    config_payload = json.dumps(
        {
            "defaultServerUrl": server_url,
            "requiresToken": bool(config.get_api_token()),
        },
        indent=2,
    ).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(ext_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ext_dir).as_posix()
            if rel == "config.json" or rel.startswith("."):
                continue
            if rel == "manifest.json" and browser == "firefox":
                manifest = json.loads(path.read_text(encoding="utf-8"))
                manifest["background"] = {"scripts": ["background.js"]}
                zf.writestr("manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
                continue
            zf.write(path, arcname=rel)
        zf.writestr("config.json", config_payload)

    filename = (
        "royal-roader-extension-firefox.zip"
        if browser == "firefox"
        else "royal-roader-extension.zip"
    )
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
