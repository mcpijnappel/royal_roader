"""Publish a packaged Chrome extension ZIP via Chrome Web Store API v2."""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

TOKEN_URL = "https://oauth2.googleapis.com/token"
API_BASE = "https://chromewebstore.googleapis.com/v2"
UPLOAD_BASE = "https://chromewebstore.googleapis.com/upload/v2"
CWS_SCOPE = "https://www.googleapis.com/auth/chromewebstore"
JWT_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:jwt-bearer"

REQUIRED_ID_VARS = (
    "CHROME_PUBLISHER_ID",
    "CHROME_EXTENSION_ID",
)
OAUTH_ENV_VARS = (
    "CHROME_CLIENT_ID",
    "CHROME_CLIENT_SECRET",
    "CHROME_REFRESH_TOKEN",
)
REQUIRED_ENV_VARS = REQUIRED_ID_VARS + OAUTH_ENV_VARS


class ChromeAPIError(RuntimeError):
    """Raised when a Chrome Web Store API or OAuth request fails."""


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace").strip()
        raise ChromeAPIError(f"HTTP {exc.code} from {method} {url}: {body}") from exc
    except urllib.error.URLError as exc:
        raise ChromeAPIError(f"Network error calling {method} {url}: {exc.reason}") from exc

    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ChromeAPIError(f"Invalid JSON from {method} {url}: {raw}") from exc
    return parsed if isinstance(parsed, dict) else {}


def read_zip_version(zip_path: Path) -> str:
    if not zip_path.is_file():
        raise FileNotFoundError(f"Extension ZIP not found: {zip_path}")
    with zipfile.ZipFile(zip_path, "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    version = str(manifest.get("version") or "").strip()
    if not version:
        raise ValueError(f"manifest.json in {zip_path} is missing a 'version' field")
    return version


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def load_service_account(sa_json_or_path: str) -> dict[str, Any]:
    raw = sa_json_or_path.strip()
    if not raw:
        raise ChromeAPIError("CHROME_SERVICE_ACCOUNT_JSON is empty.")
    try:
        if raw.startswith("{"):
            info = json.loads(raw)
        else:
            info = json.loads(Path(raw).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ChromeAPIError("Failed to parse Chrome service account JSON credentials.") from exc
    if not isinstance(info, dict) or not info.get("client_email") or not info.get("private_key"):
        raise ChromeAPIError(
            "Chrome service account JSON must contain 'client_email' and 'private_key'."
        )
    return info


def build_service_account_jwt(
    sa_info: dict[str, Any],
    *,
    scope: str = CWS_SCOPE,
    now: int | None = None,
) -> str:
    issued_at = int(time.time()) if now is None else int(now)
    token_uri = str(sa_info.get("token_uri") or TOKEN_URL)
    header_b64 = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url(
        json.dumps(
            {
                "iss": sa_info["client_email"],
                "scope": scope,
                "aud": token_uri,
                "iat": issued_at,
                "exp": issued_at + 3600,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    with tempfile.TemporaryDirectory(prefix="rr_cws_jwt_") as tmp_dir:
        key_path = Path(tmp_dir) / "sa.pem"
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(str(sa_info["private_key"]))
        try:
            proc = subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", str(key_path)],
                input=signing_input,
                capture_output=True,
                check=True,
            )
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ChromeAPIError("Failed to sign service account JWT using openssl.") from exc

    return f"{header_b64}.{payload_b64}.{_b64url(proc.stdout)}"


def get_access_token_from_service_account(sa_json_or_path: str) -> str:
    sa_info = load_service_account(sa_json_or_path)
    token_uri = str(sa_info.get("token_uri") or TOKEN_URL)
    assertion = build_service_account_jwt(sa_info)
    form = urllib.parse.urlencode(
        {
            "grant_type": JWT_GRANT_TYPE,
            "assertion": assertion,
        }
    ).encode("utf-8")
    payload = _http_json(
        token_uri,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data=form,
    )
    token = str(payload.get("access_token") or "").strip()
    if not token:
        raise ChromeAPIError(f"Service account OAuth response missing access_token: {payload}")
    return token


def get_access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    form = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    payload = _http_json(
        TOKEN_URL,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data=form,
    )
    token = str(payload.get("access_token") or "").strip()
    if not token:
        raise ChromeAPIError(f"OAuth token response missing access_token: {payload}")
    return token


def _item_path(publisher_id: str, extension_id: str) -> str:
    pub = urllib.parse.quote(publisher_id.strip(), safe="")
    ext = urllib.parse.quote(extension_id.strip(), safe="")
    return f"publishers/{pub}/items/{ext}"


def fetch_item_status(access_token: str, publisher_id: str, extension_id: str) -> dict[str, Any]:
    url = f"{API_BASE}/{_item_path(publisher_id, extension_id)}:fetchStatus"
    return _http_json(
        url,
        method="GET",
        headers={"Authorization": f"Bearer {access_token}"},
    )


def extract_known_versions(status_payload: dict[str, Any] | None) -> set[str]:
    versions: set[str] = set()
    if not isinstance(status_payload, dict):
        return versions
    for key in ("publishedItemRevisionStatus", "submittedItemRevisionStatus"):
        rev = status_payload.get(key)
        if not isinstance(rev, dict):
            continue
        channels = rev.get("distributionChannels")
        if not isinstance(channels, list):
            continue
        for channel in channels:
            if not isinstance(channel, dict):
                continue
            ver = channel.get("crxVersion")
            if ver:
                versions.add(str(ver).strip())
    return versions


def has_pending_submission(status_payload: dict[str, Any] | None) -> bool:
    if not isinstance(status_payload, dict):
        return False
    submitted = status_payload.get("submittedItemRevisionStatus")
    if not isinstance(submitted, dict):
        return False
    state = str(submitted.get("state") or "").strip().upper()
    if state in ("PENDING_REVIEW", "STAGED"):
        return True
    channels = submitted.get("distributionChannels")
    return isinstance(channels, list) and any(
        isinstance(c, dict) and c.get("crxVersion") for c in channels
    )


def upload_package(
    access_token: str,
    publisher_id: str,
    extension_id: str,
    zip_path: Path,
) -> dict[str, Any]:
    url = f"{UPLOAD_BASE}/{_item_path(publisher_id, extension_id)}:upload"
    zip_bytes = zip_path.read_bytes()
    return _http_json(
        url,
        method="POST",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/zip",
        },
        data=zip_bytes,
        timeout=120.0,
    )


def wait_for_upload(
    access_token: str,
    publisher_id: str,
    extension_id: str,
    initial_state: str,
    *,
    max_polls: int = 12,
    poll_interval: float = 5.0,
) -> str:
    state = (initial_state or "").strip().upper()
    if state == "SUCCEEDED":
        return state
    if state == "FAILED":
        raise ChromeAPIError("Chrome Web Store package upload processing failed (FAILED).")
    if state != "IN_PROGRESS":
        raise ChromeAPIError(f"Unexpected Chrome Web Store uploadState: {initial_state!r}")

    for attempt in range(1, max_polls + 1):
        time.sleep(poll_interval)
        status = fetch_item_status(access_token, publisher_id, extension_id)
        async_state = str(status.get("lastAsyncUploadState") or "").strip().upper()
        print(f"Upload poll {attempt}/{max_polls}: lastAsyncUploadState={async_state or 'UNKNOWN'}")
        if async_state == "SUCCEEDED":
            return async_state
        if async_state == "FAILED":
            raise ChromeAPIError("Chrome Web Store async upload processing failed (FAILED).")
    raise ChromeAPIError(f"Timed out waiting for Chrome Web Store upload after {max_polls} polls.")


def publish_item(access_token: str, publisher_id: str, extension_id: str) -> dict[str, Any]:
    url = f"{API_BASE}/{_item_path(publisher_id, extension_id)}:publish"
    return _http_json(
        url,
        method="POST",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        data=b"{}",
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", required=True, type=Path, help="Path to packaged Chrome ZIP")
    parser.add_argument(
        "--skip-if-unconfigured",
        action="store_true",
        help="Exit 0 with a message if required Chrome API env vars are missing",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify OAuth and fetch item status without uploading or publishing",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Upload even if :fetchStatus already reports the same crxVersion",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    missing_ids = [name for name in REQUIRED_ID_VARS if not os.environ.get(name, "").strip()]
    sa_json = os.environ.get("CHROME_SERVICE_ACCOUNT_JSON", "").strip()
    missing_oauth = [name for name in OAUTH_ENV_VARS if not os.environ.get(name, "").strip()]
    has_auth = bool(sa_json) or not missing_oauth

    missing: list[str] = list(missing_ids)
    if not has_auth:
        missing.append("CHROME_SERVICE_ACCOUNT_JSON (or CHROME_CLIENT_ID, CHROME_CLIENT_SECRET, CHROME_REFRESH_TOKEN)")

    if missing:
        msg = f"Missing Chrome Web Store config: {', '.join(missing)}"
        if args.skip_if_unconfigured:
            print(f"{msg} — skipping Chrome Web Store publish.")
            return 0
        print(f"Error: {msg}", file=sys.stderr)
        return 2

    publisher_id = os.environ["CHROME_PUBLISHER_ID"].strip()
    extension_id = os.environ["CHROME_EXTENSION_ID"].strip()

    try:
        version = read_zip_version(args.zip)
        print(f"Preparing Chrome Web Store publish for {args.zip} (v{version})")

        if sa_json:
            print("Authenticating via CHROME_SERVICE_ACCOUNT_JSON")
            access_token = get_access_token_from_service_account(sa_json)
        else:
            print("Authenticating via OAuth refresh token")
            access_token = get_access_token(
                os.environ["CHROME_CLIENT_ID"].strip(),
                os.environ["CHROME_CLIENT_SECRET"].strip(),
                os.environ["CHROME_REFRESH_TOKEN"].strip(),
            )
        status = fetch_item_status(access_token, publisher_id, extension_id)
        known_versions = extract_known_versions(status)
        print(
            f"Current store versions (published/submitted): "
            f"{', '.join(sorted(known_versions)) if known_versions else 'none'}"
        )

        if args.dry_run:
            print("Dry run complete — skipping upload and publish.")
            return 0

        if version in known_versions and not args.force:
            print(
                f"Chrome Web Store already has v{version} (published or pending review); "
                "skipping upload."
            )
            return 0

        if has_pending_submission(status) and not args.force:
            print(
                "Chrome Web Store currently has a submission pending review; "
                "skipping upload until review finishes."
            )
            return 0

        upload_resp = upload_package(access_token, publisher_id, extension_id, args.zip)
        initial_state = str(upload_resp.get("uploadState") or "")
        print(f"Upload response: uploadState={initial_state or 'UNKNOWN'}")

        wait_for_upload(access_token, publisher_id, extension_id, initial_state)

        publish_resp = publish_item(access_token, publisher_id, extension_id)
        state = publish_resp.get("state") or publish_resp
        print(f"Publish submitted successfully: {state}")
        return 0
    except (ChromeAPIError, FileNotFoundError, ValueError, zipfile.BadZipFile) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
