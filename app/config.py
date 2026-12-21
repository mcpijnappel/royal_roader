"""Configuration and defaults for Royal Roader."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", "/bookdrop"))
DB_PATH = Path(os.environ.get("DB_PATH", str(DATA_DIR / "royal_roader.db")))
STAGING_DIR = Path(os.environ.get("STAGING_DIR", str(DATA_DIR / "staging")))
PORT = int(os.environ.get("PORT", "8080"))
TZ = os.environ.get("TZ", "UTC")
API_TOKEN = os.environ.get("API_TOKEN", "").strip()
EXTENSION_DIR = Path(__file__).resolve().parent.parent / "extension"

GRIMMORY_URL = os.environ.get("GRIMMORY_URL", "").strip()
GRIMMORY_USERNAME = os.environ.get("GRIMMORY_USERNAME", "").strip()
GRIMMORY_PASSWORD = os.environ.get("GRIMMORY_PASSWORD", "").strip()
GRIMMORY_SHELF_NAME = os.environ.get("GRIMMORY_SHELF_NAME", "Kobo").strip() or "Kobo"

ENABLE_SERVER_SCHEDULER = os.environ.get("ENABLE_SERVER_SCHEDULER", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


def is_server_scheduler_enabled() -> bool:
    """Return True only when server-side FanFicFare scheduling is explicitly enabled."""
    return bool(ENABLE_SERVER_SCHEDULER)


CHROME_STORE_URL = os.environ.get("CHROME_STORE_URL", "").strip()
FIREFOX_XPI_URL = os.environ.get(
    "FIREFOX_XPI_URL",
    "https://github.com/mcpijnappel/royal_roader/releases/latest/download/royal-roader-firefox-signed.xpi",
).strip()
EXTENSION_RELEASES_URL = os.environ.get(
    "EXTENSION_RELEASES_URL",
    "https://github.com/mcpijnappel/royal_roader/releases/latest",
).strip()


def get_api_token() -> str:
    """Return configured API token if set, else empty string."""
    return (API_TOKEN or os.environ.get("API_TOKEN", "")).strip()


def resolve_fanficfare_bin() -> str:
    """Locate the FanFicFare CLI binary."""
    env_bin = os.environ.get("FANFICFARE_BIN")
    if env_bin:
        return env_bin
    which_bin = shutil.which("fanficfare")
    if which_bin:
        return which_bin
    venv_candidate = Path(sys.executable).parent / "fanficfare"
    if venv_candidate.exists():
        return str(venv_candidate)
    return "fanficfare"


FANFICFARE_BIN = resolve_fanficfare_bin()


DEFAULT_EINK_CSS = """/* Royal Road Kobo E-Ink Overrides */
table,
table.table,
table[style] {
    width: 100% !important;
    border-collapse: collapse !important;
    margin: 1em 0 !important;
    background-color: #efefef !important;
    color: #111111 !important;
    border: 1px solid #333333 !important;
}

table th,
table td,
table.table th,
table.table td {
    background-color: #efefef !important;
    color: #111111 !important;
    border: 1px solid #444444 !important;
    padding: 6px 8px !important;
    text-align: left !important;
    vertical-align: top !important;
}

table th {
    background-color: #dedede !important;
    font-weight: bold !important;
}

table tr {
    page-break-inside: avoid;
    break-inside: avoid;
}

div[style*="background"],
div[style*="border"],
.portlet,
.well,
.author-note-portlet {
    background-color: #efefef !important;
    color: #111111 !important;
    border: 1px solid #333333 !important;
    padding: 8px 10px !important;
    margin: 0.8em 0 !important;
}

table p,
table span,
table strong,
table b,
table em,
table a,
div[style*="background"] p,
div[style*="background"] span,
div[style*="background"] strong,
div[style*="background"] b,
div[style*="background"] em,
div[style*="background"] a,
.portlet p,
.portlet span,
.well p,
.well span {
    color: #111111 !important;
    background-color: transparent !important;
}
""".strip()


def ensure_runtime_dirs() -> None:
    """Create local data/staging directories on startup."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        # Output dir may be an unmounted or read-only volume during local dev/tests;
        # health endpoint & UI surface writability cleanly.
        pass


def is_output_dir_writable(output_dir: Path | None = None) -> bool:
    """Check whether the Bookdrop output directory exists and is writable."""
    target = output_dir or OUTPUT_DIR
    return target.exists() and target.is_dir() and os.access(target, os.W_OK)
