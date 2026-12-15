"""Tests for the PUID/PGID container entrypoint."""

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from app import entrypoint


def test_resolve_uid_gid_variants():
    assert entrypoint.resolve_uid_gid({}) == (None, None)
    assert entrypoint.resolve_uid_gid({"PUID": "1000", "PGID": "1001"}) == (1000, 1001)
    assert entrypoint.resolve_uid_gid({"USER_ID": "1026", "GROUP_ID": "100"}) == (1026, 100)
    assert entrypoint.resolve_uid_gid({"PUID": "500", "USER_ID": "999"}) == (500, None)

    with pytest.raises(ValueError):
        entrypoint.resolve_uid_gid({"PUID": "-1"})


def test_chown_tree_visits_root_dirs_and_files(tmp_path: Path):
    sub = tmp_path / "staging"
    sub.mkdir()
    f = sub / "test.txt"
    f.write_text("ok", encoding="utf-8")

    uid = os.getuid()
    gid = os.getgid()
    calls: list[Path] = []

    def spy_chown(path, u, g, *, follow_symlinks=True):
        assert u == uid
        assert g == gid
        assert follow_symlinks is False
        calls.append(Path(path))

    with patch("os.chown", side_effect=spy_chown):
        entrypoint.chown_tree(tmp_path, uid, gid)

    assert set(calls) == {tmp_path, sub, f}
