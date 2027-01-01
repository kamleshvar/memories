"""deploy/backup.py: online SQLite snapshot + storage tar, retention and restore."""

from __future__ import annotations

import io
import os
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PROJECT_ROOT / "deploy" / "backup.py"


def run_script(args, *, db_path: Path, storage: Path, backup_dir: Path):
    env = os.environ.copy()
    env.update(
        {
            "DATABASE_URL": f"sqlite:///{db_path}",
            "STORAGE_ROOT": str(storage),
            "BACKUP_DIR": str(backup_dir),
        }
    )
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.fixture()
def site(tmp_path):
    db_path = tmp_path / "instance" / "memories.db"
    db_path.parent.mkdir(parents=True)
    storage = tmp_path / "storage"
    (storage / "photos").mkdir(parents=True)
    (storage / "videos").mkdir()
    (storage / "photos" / "one.jpg").write_bytes(b"first-photo")
    (storage / "videos" / "clip.mp4").write_bytes(b"first-video")
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE memories (id INTEGER PRIMARY KEY, title TEXT)")
    conn.execute("INSERT INTO memories (title) VALUES ('Original one'), ('Original two')")
    conn.commit()
    conn.close()
    backup_dir = tmp_path / "backups"
    return db_path, storage, backup_dir


def archives(backup_dir: Path):
    return sorted(backup_dir.glob("cherished-memories-*.tar.gz"))


def test_backup_creates_archive_with_database_and_storage(site):
    db_path, storage, backup_dir = site
    result = run_script(["backup"], db_path=db_path, storage=storage, backup_dir=backup_dir)
    assert result.returncode == 0, result.stderr
    assert "Backup created" in result.stdout

    (archive,) = archives(backup_dir)
    with tarfile.open(archive, "r:gz") as tar:
        names = set(tar.getnames())
        assert "memories.db" in names
        assert "storage/photos/one.jpg" in names
        assert "storage/videos/clip.mp4" in names
        extracted = tar.extractfile("memories.db").read()

    tmp_db = backup_dir / "check.db"
    tmp_db.write_bytes(extracted)
    conn = sqlite3.connect(tmp_db)
    try:
        rows = conn.execute("SELECT title FROM memories ORDER BY id").fetchall()
    finally:
        conn.close()
    assert rows == [("Original one",), ("Original two",)]
    assert not list(backup_dir.glob("*.partial"))


def test_backup_captures_committed_wal_content(site):
    db_path, storage, backup_dir = site
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("INSERT INTO memories (title) VALUES ('Still in the WAL')")
    conn.commit()
    # Keep the writer connection open so the row stays in the -wal file.
    try:
        assert Path(str(db_path) + "-wal").exists()
        result = run_script(["backup"], db_path=db_path, storage=storage, backup_dir=backup_dir)
        assert result.returncode == 0, result.stderr
    finally:
        conn.close()
    (archive,) = archives(backup_dir)
    with tarfile.open(archive, "r:gz") as tar:
        extracted = tar.extractfile("memories.db").read()
    tmp_db = backup_dir / "check.db"
    tmp_db.write_bytes(extracted)
    conn = sqlite3.connect(tmp_db)
    try:
        titles = [row[0] for row in conn.execute("SELECT title FROM memories ORDER BY id")]
    finally:
        conn.close()
    assert titles == ["Original one", "Original two", "Still in the WAL"]


def test_backup_retention_keeps_only_newest_archives(site):
    db_path, storage, backup_dir = site
    backup_dir.mkdir()
    for index in range(4):
        (backup_dir / f"cherished-memories-2026010{index}-000000.tar.gz").write_bytes(b"old")
    result = run_script(["backup", "--keep", "2"], db_path=db_path, storage=storage, backup_dir=backup_dir)
    assert result.returncode == 0, result.stderr
    names = [path.name for path in archives(backup_dir)]
    assert len(names) == 2
    # Newest is the real backup; the other is the most recent old one.
    assert names[0] == "cherished-memories-20260103-000000.tar.gz"
    with tarfile.open(backup_dir / names[1], "r:gz") as tar:
        assert "memories.db" in tar.getnames()


def test_backup_fails_clearly_when_database_is_missing(tmp_path):
    missing = tmp_path / "instance" / "nope.db"
    result = run_script(
        ["backup"],
        db_path=missing,
        storage=tmp_path / "storage",
        backup_dir=tmp_path / "backups",
    )
    assert result.returncode != 0
    assert "Database not found" in result.stderr


def test_restore_requires_confirmation_and_changes_nothing(site):
    db_path, storage, backup_dir = site
    result = run_script(["backup"], db_path=db_path, storage=storage, backup_dir=backup_dir)
    assert result.returncode == 0, result.stderr
    (archive,) = archives(backup_dir)

    blocked = run_script(["restore", str(archive)], db_path=db_path, storage=storage, backup_dir=backup_dir)
    assert blocked.returncode != 0
    assert "--yes" in blocked.stderr
    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 2
    conn.close()
    assert (storage / "photos" / "one.jpg").read_bytes() == b"first-photo"
    assert len(archives(backup_dir)) == 1


def test_restore_replaces_database_storage_and_cleans_wal_and_shm(site):
    db_path, storage, backup_dir = site
    result = run_script(["backup"], db_path=db_path, storage=storage, backup_dir=backup_dir)
    assert result.returncode == 0, result.stderr
    (archive,) = archives(backup_dir)

    # Change everything after the backup.
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("INSERT INTO memories (title) VALUES ('Added later')")
    conn.commit()
    conn.close()
    (storage / "photos" / "one.jpg").write_bytes(b"overwritten")
    (storage / "photos" / "new.jpg").write_bytes(b"not-in-backup")
    (storage / "videos" / "clip.mp4").unlink()
    Path(str(db_path) + "-wal").write_bytes(b"stale wal")
    Path(str(db_path) + "-shm").write_bytes(b"stale shm")

    restored = run_script(
        ["restore", str(archive), "--yes"], db_path=db_path, storage=storage, backup_dir=backup_dir
    )
    assert restored.returncode == 0, restored.stderr
    assert "Restored" in restored.stdout
    assert "Safety backup" in restored.stdout

    conn = sqlite3.connect(db_path)
    try:
        titles = [row[0] for row in conn.execute("SELECT title FROM memories ORDER BY id")]
    finally:
        conn.close()
    assert titles == ["Original one", "Original two"]
    assert (storage / "photos" / "one.jpg").read_bytes() == b"first-photo"
    assert not (storage / "photos" / "new.jpg").exists()
    assert (storage / "videos" / "clip.mp4").read_bytes() == b"first-video"
    assert not Path(str(db_path) + "-wal").exists()
    assert not Path(str(db_path) + "-shm").exists()
    assert not list(db_path.parent.glob("twl-restore-*"))

    # The pre-restore safety archive holds the state that was just replaced.
    safety = [path for path in archives(backup_dir) if "pre-restore" in path.name]
    assert len(safety) == 1
    with tarfile.open(safety[0], "r:gz") as tar:
        extracted = tar.extractfile("memories.db").read()
    check_db = backup_dir / "safety.db"
    check_db.write_bytes(extracted)
    conn = sqlite3.connect(check_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 3
    finally:
        conn.close()


def test_restore_can_skip_the_safety_backup(site):
    db_path, storage, backup_dir = site
    assert run_script(["backup"], db_path=db_path, storage=storage, backup_dir=backup_dir).returncode == 0
    (archive,) = archives(backup_dir)
    (storage / "photos" / "one.jpg").write_bytes(b"changed")
    result = run_script(
        ["restore", str(archive), "--yes", "--no-safety-backup"],
        db_path=db_path,
        storage=storage,
        backup_dir=backup_dir,
    )
    assert result.returncode == 0, result.stderr
    assert not [p for p in archives(backup_dir) if "pre-restore" in p.name]
    assert (storage / "photos" / "one.jpg").read_bytes() == b"first-photo"


def test_restore_rejects_unsafe_or_unrelated_archives(site):
    db_path, storage, backup_dir = site
    backup_dir.mkdir()
    conn = sqlite3.connect(db_path)
    conn.close()

    unrelated = backup_dir / "unrelated.tar.gz"
    with tarfile.open(unrelated, "w:gz") as tar:
        data = b"hello"
        info = tarfile.TarInfo("notes.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    result = run_script(["restore", str(unrelated), "--yes"], db_path=db_path, storage=storage, backup_dir=backup_dir)
    assert result.returncode != 0
    assert "Unexpected file" in result.stderr

    traversal = backup_dir / "traversal.tar.gz"
    with tarfile.open(traversal, "w:gz") as tar:
        data = b"x"
        info = tarfile.TarInfo("memories.db")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
        evil = tarfile.TarInfo("../escape.txt")
        evil.size = len(data)
        tar.addfile(evil, io.BytesIO(data))
    result = run_script(["restore", str(traversal), "--yes"], db_path=db_path, storage=storage, backup_dir=backup_dir)
    assert result.returncode != 0
    assert "unsafe path" in result.stderr
    assert not (backup_dir.parent / "escape.txt").exists()

    missing = run_script(["restore", str(backup_dir / "nope.tar.gz"), "--yes"], db_path=db_path, storage=storage, backup_dir=backup_dir)
    assert missing.returncode != 0
    assert "Archive not found" in missing.stderr


def test_restore_rejects_a_corrupt_database_and_keeps_live_data(site):
    db_path, storage, backup_dir = site
    backup_dir.mkdir()
    bad = backup_dir / "bad.tar.gz"
    with tarfile.open(bad, "w:gz") as tar:
        data = b"this is not a sqlite database" * 20
        info = tarfile.TarInfo("memories.db")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    result = run_script(["restore", str(bad), "--yes"], db_path=db_path, storage=storage, backup_dir=backup_dir)
    assert result.returncode != 0
    assert "integrity" in result.stderr.lower() or "not a database" in result.stderr.lower()
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 2
    finally:
        conn.close()
