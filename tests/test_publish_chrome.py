"""Tests for scripts/publish_chrome.py."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import urllib.parse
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


def _clear_all_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*publish_chrome.REQUIRED_ENV_VARS, "CHROME_SERVICE_ACCOUNT_JSON"):
        monkeypatch.delenv(name, raising=False)


def _generate_test_rsa_keypair() -> tuple[str, str]:
    priv = subprocess.run(
        ["openssl", "genrsa", "2048"],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    pub = subprocess.run(
        ["openssl", "rsa", "-pubout"],
        input=priv,
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    return priv, pub


def test_missing_env_vars_skip_when_flag_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    _clear_all_env(monkeypatch)
    zip_path = _make_chrome_zip(tmp_path / "chrome.zip")

    with patch.object(publish_chrome, "get_access_token") as mock_token:
        rc = publish_chrome.main(["--zip", str(zip_path), "--skip-if-unconfigured"])

    assert rc == 0
    mock_token.assert_not_called()
    assert "skipping Chrome Web Store publish" in capsys.readouterr().out


def test_missing_env_vars_fail_without_skip_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    _clear_all_env(monkeypatch)
    zip_path = _make_chrome_zip(tmp_path / "chrome.zip")

    rc = publish_chrome.main(["--zip", str(zip_path)])
    assert rc == 2
    assert "Missing Chrome Web Store config" in capsys.readouterr().err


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


def test_build_service_account_jwt_verifies_with_openssl(tmp_path: Path):
    priv_pem, pub_pem = _generate_test_rsa_keypair()
    sa_info = {
        "client_email": "publisher@example.iam.gserviceaccount.com",
        "private_key": priv_pem,
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    token = publish_chrome.build_service_account_jwt(sa_info, now=1700000000)
    parts = token.split(".")
    assert len(parts) == 3

    def _b64_decode(s: str) -> bytes:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

    header = json.loads(_b64_decode(parts[0]))
    payload = json.loads(_b64_decode(parts[1]))
    assert header == {"alg": "RS256", "typ": "JWT"}
    assert payload["iss"] == "publisher@example.iam.gserviceaccount.com"
    assert payload["scope"] == publish_chrome.CWS_SCOPE
    assert payload["iat"] == 1700000000
    assert payload["exp"] == 1700003600

    pub_file = tmp_path / "pub.pem"
    sig_file = tmp_path / "sig.bin"
    pub_file.write_text(pub_pem, encoding="utf-8")
    sig_file.write_bytes(_b64_decode(parts[2]))
    subprocess.run(
        ["openssl", "dgst", "-sha256", "-verify", str(pub_file), "-signature", str(sig_file)],
        input=f"{parts[0]}.{parts[1]}".encode("ascii"),
        capture_output=True,
        check=True,
    )


def test_get_access_token_from_service_account_posts_jwt_bearer():
    priv_pem, _ = _generate_test_rsa_keypair()
    sa_json = json.dumps(
        {
            "client_email": "publisher@example.iam.gserviceaccount.com",
            "private_key": priv_pem,
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )
    captured = {}

    def fake_http_json(url, *, method="GET", headers=None, data=None, timeout=60.0):
        captured["url"] = url
        captured["method"] = method
        captured["form"] = urllib.parse.parse_qs(data.decode("utf-8"))
        return {"access_token": "sa-access-tok"}

    with patch.object(publish_chrome, "_http_json", side_effect=fake_http_json):
        tok = publish_chrome.get_access_token_from_service_account(sa_json)

    assert tok == "sa-access-tok"
    assert captured["url"] == "https://oauth2.googleapis.com/token"
    assert captured["method"] == "POST"
    assert captured["form"]["grant_type"] == [publish_chrome.JWT_GRANT_TYPE]
    assert len(captured["form"]["assertion"][0].split(".")) == 3


def test_main_uses_service_account_without_oauth_vars(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _clear_all_env(monkeypatch)
    monkeypatch.setenv("CHROME_PUBLISHER_ID", "pub-123")
    monkeypatch.setenv("CHROME_EXTENSION_ID", "ext-456")
    monkeypatch.setenv("CHROME_SERVICE_ACCOUNT_JSON", '{"client_email":"a@b","private_key":"k"}')
    zip_path = _make_chrome_zip(tmp_path / "chrome.zip", version="1.3.0")

    with (
        patch.object(publish_chrome, "get_access_token_from_service_account", return_value="sa-tok") as mock_sa,
        patch.object(publish_chrome, "get_access_token") as mock_oauth,
        patch.object(publish_chrome, "fetch_item_status", return_value={}),
        patch.object(publish_chrome, "upload_package", return_value={"uploadState": "SUCCEEDED"}) as mock_upload,
        patch.object(publish_chrome, "publish_item", return_value={"state": "PENDING_REVIEW"}) as mock_publish,
    ):
        rc = publish_chrome.main(["--zip", str(zip_path)])

    assert rc == 0
    mock_sa.assert_called_once()
    mock_oauth.assert_not_called()
    mock_upload.assert_called_once_with("sa-tok", "pub-123", "ext-456", zip_path)
    mock_publish.assert_called_once_with("sa-tok", "pub-123", "ext-456")


def test_main_skips_when_another_version_pending_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    _set_required_env(monkeypatch)
    zip_path = _make_chrome_zip(tmp_path / "chrome.zip", version="1.1.1")

    status = {
        "submittedItemRevisionStatus": {
            "state": "PENDING_REVIEW",
            "distributionChannels": [{"crxVersion": "1.1.0"}],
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
    assert "pending review" in capsys.readouterr().out
