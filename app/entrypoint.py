"""Container entrypoint supporting PUID/PGID (or USER_ID/GROUP_ID) privilege drop."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping


def resolve_uid_gid(env: Mapping[str, str]) -> tuple[int | None, int | None]:
    """Parse optional PUID/USER_ID and PGID/GROUP_ID from environment variables."""
    raw_uid = (env.get("PUID") or env.get("USER_ID") or "").strip()
    raw_gid = (env.get("PGID") or env.get("GROUP_ID") or "").strip()

    uid = int(raw_uid) if raw_uid else None
    gid = int(raw_gid) if raw_gid else None

    if uid is not None and uid < 0:
        raise ValueError(f"UID must be non-negative, got {uid}")
    if gid is not None and gid < 0:
        raise ValueError(f"GID must be non-negative, got {gid}")
    return uid, gid


def chown_tree(root: Path, uid: int, gid: int) -> None:
    """Recursively chown a directory tree without following symlinks."""
    os.chown(root, uid, gid, follow_symlinks=False)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        for name in dirnames:
            os.chown(dp / name, uid, gid, follow_symlinks=False)
        for name in filenames:
            os.chown(dp / name, uid, gid, follow_symlinks=False)


def main() -> None:
    data_dir = Path(os.environ.get("DATA_DIR", "/data"))
    staging_dir = Path(os.environ.get("STAGING_DIR", str(data_dir / "staging")))
    output_dir = Path(os.environ.get("OUTPUT_DIR", "/bookdrop"))
    port = os.environ.get("PORT", "8080")

    uid, gid = resolve_uid_gid(os.environ)

    if os.geteuid() == 0 and (uid is not None or gid is not None):
        target_uid = uid if uid is not None else 0
        target_gid = gid if gid is not None else target_uid

        data_dir.mkdir(parents=True, exist_ok=True)
        staging_dir.mkdir(parents=True, exist_ok=True)
        chown_tree(data_dir, target_uid, target_gid)

        # Create output mountpoint only if missing; never recursively chown Bookdrop
        output_dir.mkdir(parents=True, exist_ok=True)

        os.environ["HOME"] = str(data_dir)
        os.setgroups([])
        os.setgid(target_gid)
        os.setuid(target_uid)

    os.execvp(
        sys.executable,
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            str(port),
        ],
    )


if __name__ == "__main__":
    main()
