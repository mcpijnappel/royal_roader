"""Grimmory / BookLore REST API client for auto-adding exported books to the Kobo shelf."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests


@dataclass(frozen=True)
class GrimmoryConfig:
    """Connection settings for Grimmory / BookLore."""

    url: str
    username: str
    password: str
    shelf_name: str = "Kobo"

    @property
    def base_url(self) -> str:
        return (self.url or "").strip().rstrip("/")

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.username.strip() and self.password)


def _extract_list(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("content", "data", "items", "books", "shelves"):
            val = payload.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


def _auth_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def login(cfg: GrimmoryConfig, timeout: int = 10) -> str:
    """Authenticate against Grimmory /api/v1/auth/login and return JWT token."""
    if not cfg.is_configured:
        raise RuntimeError("Grimmory URL, username, and password are required")

    resp = requests.post(
        f"{cfg.base_url}/api/v1/auth/login",
        json={"username": cfg.username.strip(), "password": cfg.password},
        timeout=timeout,
    )
    if not resp.ok:
        raise RuntimeError(f"Grimmory login failed (HTTP {resp.status_code}): {resp.text[:200]}")

    data = resp.json()
    for key in ("accessToken", "token", "jwt"):
        tok = data.get(key)
        if isinstance(tok, str) and tok.strip():
            return tok.strip()
    raise RuntimeError("Grimmory login succeeded but response contained no access token")


def list_shelves(cfg: GrimmoryConfig, token: str, timeout: int = 10) -> list[dict[str, Any]]:
    """Fetch all shelves visible to the authenticated user."""
    resp = requests.get(
        f"{cfg.base_url}/api/v1/shelves",
        headers=_auth_headers(token),
        timeout=timeout,
    )
    if not resp.ok:
        raise RuntimeError(f"Grimmory list shelves failed (HTTP {resp.status_code})")
    return _extract_list(resp.json())


def find_shelf(shelves: list[dict[str, Any]], shelf_name: str) -> dict[str, Any] | None:
    """Case-insensitive lookup of a shelf by name."""
    target = (shelf_name or "").strip().lower()
    if not target:
        return None
    for shelf in shelves:
        name = str(shelf.get("name") or "").strip().lower()
        if name == target:
            return shelf
    return None


def find_book_id(
    cfg: GrimmoryConfig,
    token: str,
    *,
    filename: str,
    book_title: str,
    timeout: int = 10,
) -> int | None:
    """Locate an imported book in Grimmory by filename or title."""
    resp = requests.get(
        f"{cfg.base_url}/api/v1/books",
        headers=_auth_headers(token),
        timeout=timeout,
    )
    if not resp.ok:
        raise RuntimeError(f"Grimmory list books failed (HTTP {resp.status_code})")

    target_file = Path(filename).name.lower()
    target_title = (book_title or "").strip().lower()

    for book in _extract_list(resp.json()):
        book_id = book.get("id")
        if book_id is None:
            continue

        file_name = str(book.get("fileName") or "").strip().lower()
        file_path = str(book.get("filePath") or "").strip().lower()
        meta = book.get("metadata") if isinstance(book.get("metadata"), dict) else {}
        title = str(meta.get("title") or book.get("title") or "").strip().lower()

        if file_name and file_name == target_file:
            return int(book_id)
        if file_path and file_path.endswith(target_file):
            return int(book_id)
        if target_title and title == target_title:
            return int(book_id)

    return None


def assign_book_to_shelf(
    cfg: GrimmoryConfig,
    token: str,
    *,
    book_id: int,
    shelf_id: int,
    timeout: int = 10,
) -> None:
    """Assign a book to a Grimmory shelf via POST /api/v1/books/shelves."""
    resp = requests.post(
        f"{cfg.base_url}/api/v1/books/shelves",
        headers=_auth_headers(token),
        json={
            "bookIds": [int(book_id)],
            "shelvesToAssign": [int(shelf_id)],
            "shelvesToUnassign": [],
        },
        timeout=timeout,
    )
    if not resp.ok:
        raise RuntimeError(
            f"Grimmory assign shelf failed (HTTP {resp.status_code}): {resp.text[:200]}"
        )


def test_connection(cfg: GrimmoryConfig) -> dict[str, Any]:
    """Verify Grimmory credentials and check whether target shelf exists."""
    token = login(cfg)
    shelves = list_shelves(cfg, token)
    shelf = find_shelf(shelves, cfg.shelf_name)
    return {
        "ok": True,
        "shelf_found": shelf is not None,
        "shelf_id": shelf.get("id") if shelf else None,
        "shelf_name": shelf.get("name") if shelf else cfg.shelf_name,
        "available_shelves": [str(s.get("name") or "") for s in shelves if s.get("name")],
    }


def wait_and_assign_to_kobo_shelf(
    cfg: GrimmoryConfig,
    *,
    filename: str,
    book_title: str,
    max_wait_seconds: int = 30,
    poll_interval: float = 2.0,
) -> str:
    """Poll Grimmory until the dropped EPUB is indexed, then add it to the target shelf."""
    token = login(cfg)
    shelves = list_shelves(cfg, token)
    shelf = find_shelf(shelves, cfg.shelf_name)
    if shelf is None or shelf.get("id") is None:
        available = ", ".join(str(s.get("name")) for s in shelves if s.get("name")) or "(none)"
        raise RuntimeError(
            f"Grimmory shelf '{cfg.shelf_name}' not found. Available shelves: {available}"
        )

    shelf_id = int(shelf["id"])
    shelf_label = str(shelf.get("name") or cfg.shelf_name)

    deadline = time.monotonic() + max(0, max_wait_seconds)
    book_id: int | None = None
    while True:
        book_id = find_book_id(cfg, token, filename=filename, book_title=book_title)
        if book_id is not None:
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(poll_interval)

    if book_id is None:
        return (
            f"Grimmory: '{filename}' was not yet indexed within {max_wait_seconds}s; "
            f"add to '{shelf_label}' manually if needed."
        )

    assign_book_to_shelf(cfg, token, book_id=book_id, shelf_id=shelf_id)
    return f"Grimmory: added book #{book_id} to shelf '{shelf_label}' (id={shelf_id})."
