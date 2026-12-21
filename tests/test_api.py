"""API and sync workflow tests using FastAPI TestClient and mocked FanFicFare calls."""

import asyncio
import json
import threading
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import config, db, events, main, royalroad, sync_service
from tests.test_fanficfare_runner import _create_minimal_epub


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    output_dir = tmp_path / "bookdrop"
    staging_dir = data_dir / "staging"
    db_path = data_dir / "royal_roader.db"
    output_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(config, "STAGING_DIR", staging_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)

    return {"data_dir": data_dir, "output_dir": output_dir, "staging_dir": staging_dir, "db_path": db_path}


def test_health_crud_and_settings(isolated_env):
    with TestClient(main.app) as client:
        res = client.get("/health")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "ok"
        assert body["output_dir_writable"] is True

        ui_res = client.get("/")
        assert ui_res.status_code == 200
        assert "Royal Roader" in ui_res.text
        assert f"/static/app.js?v={main.ASSET_VERSION}" in ui_res.text
        assert f"/static/style.css?v={main.ASSET_VERSION}" in ui_res.text

        privacy_res = client.get("/privacy")
        assert privacy_res.status_code == 200
        assert "Privacy Policy" in privacy_res.text

        # Create a story
        create_res = client.post(
            "/api/stories",
            json={
                "url": "https://www.royalroad.com/fiction/36735/the-primal-hunter",
                "title": "The Primal Hunter",
                "author": "Zogarth",
                "last_chapter_number": 1230,
                "schedule_type": "weekly",
                "schedule_day": 5,
                "schedule_hour": 7,
                "schedule_minute": 30,
                "exclude_author_notes": True,
            },
        )
        assert create_res.status_code == 201
        story = create_res.json()
        assert story["fiction_id"] == "36735"
        assert story["next_run_at"] is None

        # Duplicate fiction ID rejected
        dup_res = client.post(
            "/api/stories",
            json={"url": "https://www.royalroad.com/fiction/36735", "title": "Dup"},
        )
        assert dup_res.status_code == 409

        # Edit last_chapter_number and schedule
        upd_res = client.put(
            f"/api/stories/{story['id']}",
            json={
                "last_chapter_number": 1232,
                "schedule_type": "manual",
                "exclude_author_notes": False,
            },
        )
        assert upd_res.status_code == 200
        updated = upd_res.json()
        assert updated["last_chapter_number"] == 1232
        assert updated["next_run_at"] is None
        assert updated["exclude_author_notes"] is False

        # Settings update & preview
        set_res = client.put(
            "/api/settings",
            json={"slow_down_sleep_time": "4", "extra_personal_ini": "remove_spoilers: true"},
        )
        assert set_res.status_code == 200
        settings_body = set_res.json()
        assert "slow_down_sleep_time: 4" in settings_body["personal_ini_preview"]
        assert "remove_spoilers: true" in settings_body["personal_ini_preview"]

        # Delete story
        del_res = client.delete(f"/api/stories/{story['id']}")
        assert del_res.status_code == 200
        assert client.get("/api/stories").json() == []


def test_server_scheduler_opt_in(isolated_env, monkeypatch):
    monkeypatch.setattr(config, "ENABLE_SERVER_SCHEDULER", True)
    with TestClient(main.app) as client:
        create_res = client.post(
            "/api/stories",
            json={
                "url": "https://www.royalroad.com/fiction/36735/the-primal-hunter",
                "title": "The Primal Hunter",
                "author": "Zogarth",
                "schedule_type": "weekly",
                "schedule_day": 5,
                "schedule_hour": 7,
                "schedule_minute": 30,
            },
        )
        assert create_res.status_code == 201
        story = create_res.json()
        assert story["next_run_at"] is not None

        upd_res = client.put(
            f"/api/stories/{story['id']}",
            json={"schedule_type": "manual"},
        )
        assert upd_res.status_code == 200
        assert upd_res.json()["next_run_at"] is None


def test_index_extension_store_links(isolated_env, monkeypatch):
    monkeypatch.setattr(config, "CHROME_STORE_URL", "")
    with TestClient(main.app) as client:
        res_default = client.get("/")
        assert res_default.status_code == 200
        assert "royal-roader-firefox-signed.xpi" in res_default.text
        assert "Chrome Web Store (In Review)" in res_default.text
        assert 'id="ext-server-url-copy"' in res_default.text

    store_url = "https://chromewebstore.google.com/detail/royal-roader/abcdefghijklmnopqrstuvwxyzabcdef"
    monkeypatch.setattr(config, "CHROME_STORE_URL", store_url)
    with TestClient(main.app) as client:
        res_live = client.get("/")
        assert res_live.status_code == 200
        assert store_url in res_live.text
        assert "Install from Chrome Web Store" in res_live.text
        assert "Chrome Web Store (In Review)" not in res_live.text


def test_incremental_sync_exports_epub_and_preserves_tracker_on_error(isolated_env):
    db.init_db()
    story = db.create_story(
        {
            "url": "https://www.royalroad.com/fiction/56272/zenith-of-sorcery",
            "fiction_id": "56272",
            "title": "Zenith of Sorcery",
            "author": "nobody103",
            "last_chapter_number": 84,
            "schedule_type": "daily",
        }
    )

    fake_toc = royalroad.StoryTOC(
        url="https://www.royalroad.com/fiction/56272/zenith-of-sorcery",
        fiction_id="56272",
        title="Zenith of Sorcery",
        author="nobody103",
        chapters=[
            royalroad.ChapterInfo(
                index=1,
                url="https://www.royalroad.com/fiction/56272/zenith-of-sorcery/chapter/1001/ch-84",
                chapter_id="1001",
                title="Chapter 84: Previous",
                chapter_number=84,
            ),
            royalroad.ChapterInfo(
                index=2,
                url="https://www.royalroad.com/fiction/56272/zenith-of-sorcery/chapter/1002/ch-85",
                chapter_id="1002",
                title="Chapter 85: New Chapter",
                chapter_number=85,
            ),
        ],
    )

    def fake_cli(story_url, start_index, end_index, personal_ini_content, staging_dir, timeout_seconds=600):
        assert start_index == 2
        assert end_index == 2
        run_dir = staging_dir / "fake_run"
        run_dir.mkdir(parents=True, exist_ok=True)
        epub = run_dir / "story.epub"
        _create_minimal_epub(epub)
        return epub, "Mock FanFicFare downloaded 1 chapter"

    with (
        patch("app.royalroad.inspect_story_toc", return_value=fake_toc),
        patch("app.fanficfare_runner.run_fanficfare_cli", side_effect=fake_cli),
    ):
        run = asyncio.run(sync_service.sync_story(story["id"], trigger="manual"))

    assert run["status"] == "success"
    assert run["output_filename"] == "Zenith of Sorcery - Ch 85.epub"
    assert (isolated_env["output_dir"] / "Zenith of Sorcery - Ch 85.epub").exists()

    updated_story = db.get_story(story["id"])
    assert updated_story["last_chapter_number"] == 85
    assert updated_story["last_chapter_id"] == "1002"
    assert updated_story["last_status"] == "ok"

    # Subsequent check with same TOC yields no_new_chapters
    with patch("app.royalroad.inspect_story_toc", return_value=fake_toc):
        noop_run = asyncio.run(sync_service.sync_story(story["id"], trigger="scheduled"))
    assert noop_run["status"] == "no_new_chapters"

    # Simulated failure on Ch 86 MUST NOT advance tracker beyond Ch 85
    newer_toc = royalroad.StoryTOC(
        url=fake_toc.url,
        fiction_id="56272",
        title="Zenith of Sorcery",
        author="nobody103",
        chapters=[
            *fake_toc.chapters,
            royalroad.ChapterInfo(
                index=3,
                url="https://www.royalroad.com/fiction/56272/zenith-of-sorcery/chapter/1003/ch-86",
                chapter_id="1003",
                title="Chapter 86: Broken",
                chapter_number=86,
            ),
        ],
    )
    with (
        patch("app.royalroad.inspect_story_toc", return_value=newer_toc),
        patch(
            "app.fanficfare_runner.run_fanficfare_cli",
            side_effect=RuntimeError("503 Service Unavailable"),
        ),
    ):
        err_run = asyncio.run(sync_service.sync_story(story["id"], trigger="manual"))

    assert err_run["status"] == "error"
    assert "503 Service Unavailable" in err_run["error_message"]
    after_err = db.get_story(story["id"])
    assert after_err["last_chapter_number"] == 85
    assert after_err["last_chapter_id"] == "1002"
    assert after_err["last_status"] == "error"

    # Custom range with update_tracker=False does not move tracker
    def fake_cli_custom(story_url, start_index, end_index, personal_ini_content, staging_dir, timeout_seconds=600):
        assert start_index == 1
        assert end_index == 2
        run_dir = staging_dir / "fake_custom"
        run_dir.mkdir(parents=True, exist_ok=True)
        epub = run_dir / "story.epub"
        _create_minimal_epub(epub)
        return epub, "Custom range downloaded"

    with (
        patch("app.royalroad.inspect_story_toc", return_value=newer_toc),
        patch("app.fanficfare_runner.run_fanficfare_cli", side_effect=fake_cli_custom),
    ):
        custom_run = asyncio.run(
            sync_service.sync_custom_range(
                story["id"], start=84, end=85, mode="chapter_number", update_tracker=False
            )
        )
    assert custom_run["status"] == "success"
    assert custom_run["output_filename"] == "Zenith of Sorcery - Ch 84-85.epub"
    assert db.get_story(story["id"])["last_chapter_number"] == 85


def test_ingest_chapters_and_extension_download(isolated_env, monkeypatch):
    with TestClient(main.app, base_url="http://localhost:8085") as client:
        # Initially untracked
        lookup = client.get("/api/stories/by-fiction/71045")
        assert lookup.status_code == 200
        assert lookup.json()["tracked"] is False

        # Download extension ZIP and inspect manifest + baked config.json
        dl = client.get("/api/extension/download")
        assert dl.status_code == 200
        assert dl.headers["content-type"] == "application/zip"

        zip_path = isolated_env["data_dir"] / "ext.zip"
        zip_path.write_bytes(dl.content)
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())
            assert "manifest.json" in names
            assert "background.js" in names
            assert "content.js" in names
            assert "popup.js" in names
            assert "config.json" in names
            cfg = json.loads(zf.read("config.json").decode("utf-8"))
            assert cfg["defaultServerUrl"] == "http://localhost:8085"
            assert cfg["requiresToken"] is False
            chrome_manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert chrome_manifest["background"] == {"service_worker": "background.js"}
            assert "browser_specific_settings" not in chrome_manifest
            assert chrome_manifest["host_permissions"] == [
                "https://www.royalroad.com/*",
                "https://royalroad.com/*",
            ]

        # Firefox download uses background.scripts and AMO data_collection_permissions
        dl_ff = client.get("/api/extension/download?browser=firefox")
        assert dl_ff.status_code == 200
        ff_zip = isolated_env["data_dir"] / "ext_ff.zip"
        ff_zip.write_bytes(dl_ff.content)
        with zipfile.ZipFile(ff_zip, "r") as zf:
            ff_manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert ff_manifest["background"] == {"scripts": ["background.js"]}
            assert ff_manifest["browser_specific_settings"]["gecko"][
                "data_collection_permissions"
            ] == {"required": ["none"]}

        # Ingest a chapter without API token configured -> auto-tracks story & writes EPUB
        ingest = client.post(
            "/api/ingest/chapters",
            json={
                "story_url": "https://www.royalroad.com/fiction/71045/zenith-of-sorcery",
                "title": "Zenith of Sorcery",
                "author": "nobody103",
                "exclude_author_notes": True,
                "chapters": [
                    {
                        "url": "https://www.royalroad.com/fiction/71045/zenith-of-sorcery/chapter/99901/ch-86",
                        "chapter_id": "99901",
                        "title": "Chapter 86: A Quiet Evening",
                        "chapter_number": 86,
                        "html": "<div class='author-note-portlet'>Note</div><p>Chapter prose here.</p>",
                        "hidden_classes": [],
                    }
                ],
            },
        )
        assert ingest.status_code == 200
        body = ingest.json()
        assert body["story_created"] is True
        assert body["output_filename"] == "Zenith of Sorcery - Ch 86.epub"
        assert (isolated_env["output_dir"] / "Zenith of Sorcery - Ch 86.epub").exists()

        # Verify story is now tracked at Ch 86
        lookup2 = client.get("/api/stories/by-fiction/71045")
        assert lookup2.status_code == 200
        assert lookup2.json()["tracked"] is True
        assert lookup2.json()["story"]["last_chapter_number"] == 86
        assert lookup2.json()["story"]["last_chapter_id"] == "99901"

        # Enable API_TOKEN -> verify unauthorized blocked & authorized succeeds
        monkeypatch.setattr(config, "API_TOKEN", "top-secret-token")
        unauth = client.get("/api/stories/by-fiction/71045")
        assert unauth.status_code == 401
        auth = client.get(
            "/api/stories/by-fiction/71045",
            headers={"X-API-Key": "top-secret-token"},
        )
        assert auth.status_code == 200

        # Ingest full-page HTML with token
        full_html = """<html><head><style>.trap1{display:none;}</style></head>
        <body><div class="chapter-inner chapter-content"><p>Full page body</p><span class="trap1">bad</span></div></body></html>"""
        ingest_full = client.post(
            "/api/ingest/chapters",
            headers={"X-API-Key": "top-secret-token"},
            json={
                "story_url": "https://www.royalroad.com/fiction/71045/zenith-of-sorcery",
                "title": "Zenith of Sorcery",
                "chapters": [
                    {
                        "url": "https://www.royalroad.com/fiction/71045/zenith-of-sorcery/chapter/99902/ch-87",
                        "chapter_id": "99902",
                        "title": "Chapter 87: Background",
                        "chapter_number": 87,
                        "html": full_html,
                        "is_full_page": True,
                    }
                ],
            },
        )
        assert ingest_full.status_code == 200
        assert ingest_full.json()["output_filename"] == "Zenith of Sorcery - Ch 87.epub"
        assert (isolated_env["output_dir"] / "Zenith of Sorcery - Ch 87.epub").exists()


def test_inspect_and_add_story_without_502_when_cloudflare_blocks(isolated_env):
    with TestClient(main.app) as client:
        with patch(
            "app.royalroad.inspect_story_toc",
            side_effect=RuntimeError("403 Client Error: Forbidden"),
        ) as mock_inspect:
            # Inspect returns 200 with blocked=True and slug-derived title (never 502)
            insp = client.post(
                "/api/stories/inspect",
                json={"url": "https://www.royalroad.com/fiction/36049/the-primal-hunter"},
            )
            assert insp.status_code == 200
            insp_body = insp.json()
            assert insp_body["blocked"] is True
            assert insp_body["title"] == "The Primal Hunter"
            assert "Cloudflare" in insp_body["warning"]

            # Creating a story without title derives slug title immediately without calling inspect_story_toc
            mock_inspect.reset_mock()
            create_res = client.post(
                "/api/stories",
                json={"url": "https://www.royalroad.com/fiction/36049/the-primal-hunter"},
            )
            assert create_res.status_code == 201
            story = create_res.json()
            assert story["title"] == "The Primal Hunter"
            mock_inspect.assert_not_called()

            # Loading live chapters when blocked returns 422 JSON (never 502)
            chap_res = client.get(f"/api/stories/{story['id']}/chapters")
            assert chap_res.status_code == 422
            assert "browser extension" in chap_res.json()["detail"].lower()


def test_grimmory_settings_test_and_auto_assign_on_ingest(isolated_env):
    with TestClient(main.app) as client:
        # Save Grimmory settings; password must not be echoed back in response
        put_res = client.put(
            "/api/settings",
            json={
                "grimmory_url": "http://booklore:6060",
                "grimmory_username": "admin",
                "grimmory_password": "my-secret-password",
                "grimmory_shelf_name": "Kobo",
            },
        )
        assert put_res.status_code == 200
        body = put_res.json()
        assert "grimmory_password" not in body
        assert body["grimmory_password_set"] is True
        assert body["grimmory_url"] == "http://booklore:6060"
        assert body["grimmory_shelf_name"] == "Kobo"

        # Blank password on subsequent PUT keeps saved password
        put_keep = client.put("/api/settings", json={"grimmory_password": ""})
        assert put_keep.status_code == 200
        assert put_keep.json()["grimmory_password_set"] is True

        # Test connection endpoint (mocked success and failure)
        with patch(
            "app.grimmory_client.test_connection",
            return_value={
                "ok": True,
                "shelf_found": True,
                "shelf_id": 7,
                "shelf_name": "Kobo",
                "available_shelves": ["Kobo"],
            },
        ):
            ok_test = client.post("/api/settings/test-grimmory", json={})
            assert ok_test.status_code == 200
            assert ok_test.json()["shelf_id"] == 7

        with patch(
            "app.grimmory_client.test_connection",
            side_effect=RuntimeError("Grimmory login failed (HTTP 401)"),
        ):
            bad_test = client.post("/api/settings/test-grimmory", json={})
            assert bad_test.status_code == 422
            assert "401" in bad_test.json()["detail"]

        # Ingesting a chapter triggers Grimmory auto-assign and appends log output
        with patch(
            "app.grimmory_client.wait_and_assign_to_kobo_shelf",
            return_value="Grimmory: added book #101 to shelf 'Kobo' (id=7).",
        ) as mock_assign:
            ingest = client.post(
                "/api/ingest/chapters",
                json={
                    "story_url": "https://www.royalroad.com/fiction/36049/the-primal-hunter",
                    "title": "The Primal Hunter",
                    "chapters": [
                        {
                            "url": "https://www.royalroad.com/fiction/36049/the-primal-hunter/chapter/555/ch-1445",
                            "chapter_id": "555",
                            "title": "Chapter 1445: Next",
                            "chapter_number": 1445,
                            "html": "<p>Test body</p>",
                        }
                    ],
                },
            )
            assert ingest.status_code == 200
            run_id = ingest.json()["run_id"]
            mock_assign.assert_called_once()

        run_detail = client.get(f"/api/runs/{run_id}").json()
        assert "added book #101 to shelf 'Kobo'" in run_detail["log_output"]


def test_events_bus_and_sse_stream_endpoint():
    async def run_check():
        events.set_loop(asyncio.get_running_loop())

        class DummyRequest:
            async def is_disconnected(self):
                return False

        stream = main._sse_event_stream(DummyRequest())
        first_chunk = await anext(stream)
        assert first_chunk == ": connected\n\n"

        # Publish from a separate worker thread
        t = threading.Thread(
            target=events.publish,
            args=("run_updated", {"run_id": 77, "status": "success"}),
        )
        t.start()
        t.join()

        event_chunk = await asyncio.wait_for(anext(stream), timeout=2.0)
        assert event_chunk.startswith("event: update\ndata: ")
        payload = json.loads(event_chunk.split("data: ", 1)[1].strip())
        assert payload == {"type": "run_updated", "run_id": 77, "status": "success"}
        await stream.aclose()

        # Verify response headers from /api/events route handler
        resp = await main.stream_events(DummyRequest())
        assert resp.media_type == "text/event-stream"
        assert resp.headers.get("X-Accel-Buffering") == "no"
        assert resp.headers.get("Cache-Control") == "no-cache"
        await resp.body_iterator.aclose()

    asyncio.run(run_check())
