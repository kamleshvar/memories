#!/usr/bin/env python3
"""Back up and restore The Year We Lived (SQLite database + media storage).

Usage (run from the project root, with the same .env the app uses)::

    python deploy/backup.py backup                 # create a new archive
    python deploy/backup.py backup --keep 30       # keep the newest 30
    python deploy/backup.py restore backups/cherished-memories-20260101-033000.tar.gz --yes

``backup``
    Uses SQLite's online backup API, so it is safe while the site is running
    (it captures committed WAL content too), then packs the database and the
    whole ``storage/`` folder (photos, videos, thumbnails, covers) into one
    ``.tar.gz``.  Archives land in ``BACKUP_DIR`` (default ``./backups``) and
    the newest ``--keep`` (default 14) are retained.

``restore``
    Validates the archive first, takes a safety backup of what is about to be
    replaced (unless ``--no-safety-backup``), restores the database and
    ``storage/``, and removes stale ``-wal``/``-shm``/``-journal`` files.
    Stop the service (``sudo systemctl stop cherished-memories``) before
    restoring and start it again afterwards.

No third-party modules are required; only the standard library and SQLAlchemy
(already a project dependency, used to read ``DATABASE_URL``).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy.engine import make_url  # noqa: E402

ARCHIVE_PREFIX = "cherished-memories-"
DB_MEMBER = "memories.db"
STORAGE_MEMBER = "storage"
SQLITE_SUFFIXES = ("-wal", "-shm", "-journal")


def load_config() -> tuple[Path, Path, Path]:
    """Return (database_path, storage_root, backup_dir) from the app config."""
    from config import Config  # imported late so .env / env vars are honoured

    url = make_url(Config.SQLALCHEMY_DATABASE_URI)
    if not url.drivername.startswith("sqlite") or not url.database or url.database == ":memory:":
        raise SystemExit(
            "Only file-based SQLite databases are supported by this script "
            f"(DATABASE_URL is {Config.SQLALCHEMY_DATABASE_URI!r})."
        )
    db_path = Path(url.database).expanduser().resolve()
    storage_root = Path(Config.STORAGE_ROOT).expanduser()
    if not storage_root.is_absolute():
        storage_root = (PROJECT_ROOT / storage_root).resolve()
    else:
        storage_root = storage_root.resolve()
    backup_dir = Path(os.environ.get("BACKUP_DIR", str(PROJECT_ROOT / "backups"))).expanduser().resolve()
    return db_path, storage_root, backup_dir


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _snapshot_sqlite(source: Path, destination: Path) -> None:
    """Consistent copy of a live SQLite database via the online backup API."""
    if not source.is_file():
        raise SystemExit(f"Database not found: {source}")
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30)
    try:
        dst = sqlite3.connect(str(destination))
        try:
            src.backup(dst)
            dst.commit()
            result = dst.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise SystemExit(f"Copied database failed integrity check: {result!r}")
        finally:
            dst.close()
    finally:
        src.close()


def _make_archive(db_path: Path, storage_root: Path, archive_path: Path) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_archive = archive_path.with_name(archive_path.name + ".partial")
    with tempfile.TemporaryDirectory(prefix="twl-backup-") as tmp:
        snapshot = Path(tmp) / DB_MEMBER
        _snapshot_sqlite(db_path, snapshot)
        with tarfile.open(tmp_archive, "w:gz") as tar:
            tar.add(snapshot, arcname=DB_MEMBER)
            if storage_root.is_dir():
                tar.add(storage_root, arcname=STORAGE_MEMBER)
    os.replace(tmp_archive, archive_path)


def _prune(backup_dir: Path, keep: int) -> list[Path]:
    if keep <= 0:
        return []
    archives = sorted(
        backup_dir.glob(f"{ARCHIVE_PREFIX}*.tar.gz"),
        key=lambda path: path.name,
        reverse=True,
    )
    removed = archives[keep:]
    for old in removed:
        try:
            old.unlink()
        except OSError:
            pass
    return removed


def create_backup(
    *,
    keep: int = 14,
    label: str | None = None,
    db_path: Path | None = None,
    storage_root: Path | None = None,
    backup_dir: Path | None = None,
) -> Path:
    """Create an archive, prune old ones and return the new archive's path."""
    if db_path is None or storage_root is None or backup_dir is None:
        cfg_db, cfg_storage, cfg_backups = load_config()
        db_path = db_path or cfg_db
        storage_root = storage_root or cfg_storage
        backup_dir = backup_dir or cfg_backups
    backup_dir.mkdir(parents=True, exist_ok=True)
    name = f"{ARCHIVE_PREFIX}{label + '-' if label else ''}{_timestamp()}.tar.gz"
    archive_path = backup_dir / name
    counter = 1
    while archive_path.exists():
        archive_path = backup_dir / f"{name[:-7]}-{counter}.tar.gz"
        counter += 1
    _make_archive(db_path, storage_root, archive_path)
    _prune(backup_dir, keep)
    return archive_path


def _member_name(member: tarfile.TarInfo) -> str:
    """Archive-relative path with any single leading ``./`` removed."""
    raw = member.name
    if raw.startswith("/") or raw.startswith("\\"):
        raise SystemExit(f"Refusing unsafe path in archive: {member.name!r}")
    name = raw[2:] if raw.startswith("./") else raw
    if ".." in Path(name).parts or "\\" in name:
        raise SystemExit(f"Refusing unsafe path in archive: {member.name!r}")
    return name


def _safe_members(tar: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members = tar.getmembers()
    for member in members:
        name = _member_name(member)
        if not (member.isfile() or member.isdir()):
            raise SystemExit(f"Refusing special file in archive: {member.name!r}")
        if not (name == DB_MEMBER or name == STORAGE_MEMBER or name.startswith(STORAGE_MEMBER + "/")):
            raise SystemExit(f"Unexpected file in archive: {member.name!r}")
    return members


def _validate_archive(archive_path: Path) -> None:
    if not archive_path.is_file():
        raise SystemExit(f"Archive not found: {archive_path}")
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            names = {_member_name(m) for m in _safe_members(tar)}
    except (tarfile.TarError, OSError) as exc:
        raise SystemExit(f"Not a readable backup archive: {archive_path} ({exc})") from exc
    if DB_MEMBER not in names:
        raise SystemExit(f"Archive {archive_path} does not contain {DB_MEMBER}.")


def restore_backup(
    archive_path: Path,
    *,
    yes: bool = False,
    safety_backup: bool = True,
    db_path: Path | None = None,
    storage_root: Path | None = None,
    backup_dir: Path | None = None,
) -> Path | None:
    """Restore ``archive_path``; returns the path of the safety backup if made."""
    if db_path is None or storage_root is None or backup_dir is None:
        cfg_db, cfg_storage, cfg_backups = load_config()
        db_path = db_path or cfg_db
        storage_root = storage_root or cfg_storage
        backup_dir = backup_dir or cfg_backups
    archive_path = Path(archive_path)
    _validate_archive(archive_path)
    if not yes:
        raise SystemExit("Restore replaces the live database and storage. Re-run with --yes to confirm.")

    safety_path: Path | None = None
    if safety_backup and db_path.is_file():
        safety_path = create_backup(
            keep=0,
            label="pre-restore",
            db_path=db_path,
            storage_root=storage_root,
            backup_dir=backup_dir,
        )

    db_path.parent.mkdir(parents=True, exist_ok=True)
    storage_root.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="twl-restore-", dir=str(db_path.parent)))
    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            _safe_members(tar)
            tar.extractall(staging, filter="data")

        restored_db = staging / DB_MEMBER
        # Verify the database inside the archive before touching live data.
        try:
            check = sqlite3.connect(f"file:{restored_db}?mode=ro", uri=True)
            try:
                result = check.execute("PRAGMA integrity_check").fetchone()
            finally:
                check.close()
        except sqlite3.DatabaseError as exc:
            raise SystemExit(f"Database inside the archive failed integrity check: {exc}") from exc
        if not result or result[0] != "ok":
            raise SystemExit(f"Database inside the archive failed integrity check: {result!r}")

        # Swap storage: move the old one aside, put the restored one in place.
        old_storage = storage_root.with_name(storage_root.name + ".restore-old")
        if old_storage.exists():
            shutil.rmtree(old_storage)
        restored_storage = staging / STORAGE_MEMBER
        if storage_root.exists():
            os.replace(storage_root, old_storage)
        if restored_storage.is_dir():
            os.replace(restored_storage, storage_root)
        else:
            storage_root.mkdir(parents=True, exist_ok=True)
        if old_storage.exists():
            shutil.rmtree(old_storage, ignore_errors=True)

        # Replace the database and clear stale SQLite side files.
        for suffix in SQLITE_SUFFIXES:
            side = Path(str(db_path) + suffix)
            if side.exists():
                side.unlink()
        os.replace(restored_db, db_path)
        for suffix in SQLITE_SUFFIXES:
            side = Path(str(db_path) + suffix)
            if side.exists():
                side.unlink()
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return safety_path


def _cmd_backup(args: argparse.Namespace) -> int:
    archive = create_backup(keep=args.keep)
    size_mb = archive.stat().st_size / (1024 * 1024)
    print(f"Backup created: {archive} ({size_mb:.1f} MB)")
    return 0


def _cmd_restore(args: argparse.Namespace) -> int:
    safety = restore_backup(
        Path(args.archive),
        yes=args.yes,
        safety_backup=not args.no_safety_backup,
    )
    if safety:
        print(f"Safety backup of the previous state: {safety}")
    print(f"Restored: {Path(args.archive).resolve()}")
    print("Start the service again (e.g. sudo systemctl start cherished-memories).")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Back up / restore The Year We Lived.")
    sub = parser.add_subparsers(dest="command", required=True)

    backup = sub.add_parser("backup", help="Create a new database + storage archive.")
    backup.add_argument("--keep", type=int, default=14, help="Number of archives to retain (default 14, 0 = keep all).")
    backup.set_defaults(func=_cmd_backup)

    restore = sub.add_parser("restore", help="Restore database + storage from an archive.")
    restore.add_argument("archive", help="Path to a .tar.gz created by the backup command.")
    restore.add_argument("--yes", action="store_true", help="Confirm replacing the live database and storage.")
    restore.add_argument(
        "--no-safety-backup",
        action="store_true",
        help="Do not save a pre-restore backup of the current state.",
    )
    restore.set_defaults(func=_cmd_restore)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
