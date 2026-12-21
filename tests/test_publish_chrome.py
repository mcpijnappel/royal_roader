"""Tests for scripts/publish_chrome.py."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import publish_chrome  # noqa: E402


def _make_chrome_zip(path: Path, version: str = "1.1.0") -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"manifest_version": 3, "version": version}))
    return path


def _set_required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHROME_CLIENT_ID", "cid")
    monkeypatch.setenv("CHROME_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("CHROME_REFRESH_TOKEN", "rtok")
    monkeypatch.setenv("CHROME_PUBLISHER_ID", "pub-123")
    monkeypatch.setenv("CHROME_EXTENSION_ID", "ext-456")


def test_missing_env_vars_skip_when_flag_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    for name in publish_chrome.REQUIRED_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    zip_path = _make_chrome_zip(tmp_path / "chrome.zip")

    with patch.object(publish_chrome, "get_access_token") as mock_token:
        rc = publish_chrome.main(["--zip", str(zip_path), "--skip-if-unconfigured"])

    assert rc == 0
    mock_token.assert_not_called()
    assert "skipping Chrome Web Store publish" in capsys.readouterr().out


def test_missing_env_vars_fail_without_skip_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    for name in publish_chrome.REQUIRED_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    zip_path = _make_chrome_zip(tmp_path / "chrome.zip")

    rc = publish_chrome.main(["--zip", str(zip_path)])
    assert rc == 2
    assert "Missing Chrome Web Store env var(s)" in capsys.readouterr().err


def test_read_zip_version(tmp_path: Path):
    zip_path = _make_chrome_zip(tmp_path / "chrome.zip", version="1.2.3")
    assert publish_chrome.read_zip_version(zip_path) == "1.2.3"


def test_extract_known_versions():
    payload = {
        "publishedItemRevisionStatus": {
            "distributionChannels": [{"crxVersion": "1.0.0"}]
        },
        "submittedItemRevisionStatus": {
            "distributionChannels": [{"crxVersion": "1.1.0"}, {"crxVersion": None}]
        },
    }
    assert publish_chrome.extract_known_versions(payload) == {"1.0.0", "1.1.0"}
    assert publish_chrome.extract_known_versions({}) == set()
    assert publish_chrome.extract_known_versions(None) == set()


def test_main_skips_when_version_already_on_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    _set_required_env(monkeypatch)
    zip_path = _make_chrome_zip(tmp_path / "chrome.zip", version="1.1.0")

    status = {
        "publishedItemRevisionStatus": {
            "distributionChannels": [{"crxVersion": "1.1.0"}]
        }
    }
    with (
        patch.object(publish_chrome, "get_access_token", return_value="tok"),
        patch.object(publish_chrome, "fetch_item_status", return_value=status),
        patch.object(publish_chrome, "upload_package") as mock_upload,
        patch.object(publish_chrome, "publish_item") as mock_publish,
    ):
        rc = publish_chrome.main(["--zip", str(zip_path)])

    assert rc == 0
    mock_upload.assert_not_called()
    mock_publish.assert_not_called()
    assert "already has v1.1.0" in capsys.readouterr().out


def test_main_uploads_polls_in_progress_and_publishes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _set_required_env(monkeypatch)
    zip_path = _make_chrome_zip(tmp_path / "chrome.zip", version="1.2.0")

    status_before = {
        "publishedItemRevisionStatus": {
            "distributionChannels": [{"crxVersion": "1.1.0"}]
        }
    }
    status_poll_1 = {"lastAsyncUploadState": "IN_PROGRESS"}
    status_poll_2 = {"lastAsyncUploadState": "SUCCEEDED"}

    with (
        patch.object(publish_chrome, "get_access_token", return_value="tok"),
        patch.object(
            publish_chrome,
            "fetch_item_status",
            side_effect=[status_before, status_poll_1, status_poll_2],
        ) as mock_status,
        patch.object(publish_chrome, "upload_package", return_value={"uploadState": "IN_PROGRESS"}) as mock_upload,
        patch.object(publish_chrome, "publish_item", return_value={"state": "PENDING_REVIEW"}) as mock_publish,
        patch.object(publish_chrome.time, "sleep") as mock_sleep,
    ):
        rc = publish_chrome.main(["--zip", str(zip_path)])

    assert rc == 0
    mock_upload.assert_called_once_with("tok", "pub-123", "ext-456", zip_path)
    mock_publish.assert_called_once_with("tok", "pub-123", "ext-456")
    assert mock_status.call_count == 3
    assert mock_sleep.call_count == 2
