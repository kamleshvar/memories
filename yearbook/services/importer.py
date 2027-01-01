"""Bulk import of an existing folder of photographs and films (studio CLI).

Originals in the source folder are only read, never modified or moved.  Every
supported file is processed through the same validation pipeline as a studio
upload, so HEIC photographs are converted to JPEG and videos get a poster.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select

from ..extensions import db
from ..models import CATEGORY_CHOICES, Group, Media
from ..utils import file_extension, parse_date, slugify
from . import groups as group_service
from . import storage
from .dedupe import Fingerprint, duplicate_reason, fingerprint_media, fingerprint_path
from .storage import UploadError
from .uploads import create_media_from_upload

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = storage.IMAGE_EXTENSIONS | storage.VIDEO_EXTENSIONS
_VIDEO_SOURCE_EXTENSIONS = {".mov"}  # known but unsupported; reported clearly


def _natural_key(path: Path):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", path.name)]


def _exif_date(path: Path) -> date | None:
    """Capture date from EXIF when the file carries one (photos only)."""
    if file_extension(path.name) not in storage.IMAGE_EXTENSIONS:
        return None
    try:
        from PIL import Image

        with Image.open(path) as image:
            exif = image.getexif()
            raw = exif.get(36867) or exif.get(306)  # DateTimeOriginal, DateTime
    except Exception:
        return None
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S").date()
    except ValueError:
        return None


def _find_group(name: str) -> Group | None:
    slug = slugify(name)
    return db.session.scalar(select(Group).where(Group.slug == slug))


def import_folder(
    folder,
    group_name: str,
    *,
    password: str | None = None,
    description: str | None = None,
    category: str = "general",
    captured_at: str | None = None,
    cover=None,
    recursive: bool = False,
    skip_existing: bool = True,
) -> dict:
    """Create (or reuse) a group and import every supported file in ``folder``."""
    source = Path(folder).expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"Folder not found: {source}")
    if category not in CATEGORY_CHOICES:
        raise ValueError(f"Category must be one of: {', '.join(CATEGORY_CHOICES)}")
    group_name = (group_name or "").strip()
    if len(group_name) < 2:
        raise ValueError("Group name must be at least 2 characters.")
    if captured_at:
        try:
            captured_at = parse_date(captured_at)
        except ValueError as exc:
            raise ValueError("--date must use the YYYY-MM-DD format.") from exc

    group = _find_group(group_name)
    if group is None:
        group = group_service.create_group(
            name=group_name,
            description=description or "",
            password=password,
            is_active=True,
            cover_file=cover,
        )
    else:
        changed = False
        if password:
            group.set_password(password)
            changed = True
        if description is not None and description != group.description:
            group.description = description
            changed = True
        if cover is not None:
            new_cover = storage.save_cover_upload(cover)
            old_cover = group.cover_image
            group.cover_image = new_cover["filename"]
            if old_cover and old_cover != new_cover["filename"]:
                storage.delete_cover_file(old_cover)
            changed = True
        if changed:
            db.session.commit()

    candidates = (
        sorted((p for p in source.rglob("*") if p.is_file()), key=_natural_key)
        if recursive
        else sorted((p for p in source.iterdir() if p.is_file()), key=_natural_key)
    )
    existing_stems = {Path(m.original_filename or "").stem.lower() for m in group.media}
    # Fingerprints of what is already stored in this group, so the same
    # photograph is never imported twice under a different file name (or in a
    # different format such as PNG instead of JPEG).
    existing_fingerprints: list[Fingerprint] = []
    for existing in group.media:
        fingerprint = fingerprint_media(existing)
        if fingerprint is not None:
            existing_fingerprints.append(fingerprint)

    imported: list[Media] = []
    skipped: list[tuple[str, str]] = []
    failed: list[tuple[str, str]] = []
    total_supported = 0

    for path in candidates:
        if path.name.startswith(".") or not path.is_file():
            continue
        ext = file_extension(path.name)
        if ext == ".heic" and ext not in storage.IMAGE_EXTENSIONS:  # pragma: no cover - pillow-heif missing
            failed.append((path.name, "HEIC support is not installed (pip install pillow-heif)."))
            continue
        if ext in _VIDEO_SOURCE_EXTENSIONS:
            total_supported += 1
            failed.append((path.name, "MOV is not supported. Convert the clip to MP4 and import it again."))
            continue
        if ext not in SUPPORTED_EXTENSIONS:
            skipped.append((path.name, "Unsupported file type"))
            continue
        total_supported += 1
        if skip_existing and path.stem.lower() in existing_stems:
            skipped.append((path.name, "Already in this group"))
            continue
        media_kind = storage.PHOTO if ext in storage.IMAGE_EXTENSIONS else storage.VIDEO
        candidate_fp = fingerprint_path(path, media_kind)
        if candidate_fp is not None and any(
            duplicate_reason(known, candidate_fp) for known in existing_fingerprints
        ):
            skipped.append((path.name, "Duplicate of a memory already in this group"))
            continue

        when = captured_at or _exif_date(path) or date.fromtimestamp(path.stat().st_mtime)
        try:
            from werkzeug.datastructures import FileStorage

            with open(path, "rb") as handle:
                upload = FileStorage(stream=handle, filename=path.name, content_type=None)
                media = create_media_from_upload(
                    upload, group, caption="", category=category, captured_at=when
                )
        except UploadError as exc:
            failed.append((path.name, exc.message))
            continue
        except OSError as exc:
            logger.warning("Could not read %s: %s", path, exc)
            failed.append((path.name, "The file could not be read."))
            continue
        imported.append(media)
        existing_stems.add(path.stem.lower())
        if candidate_fp is not None:
            existing_fingerprints.append(candidate_fp)

    return {
        "group": group,
        "source": str(source),
        "total_supported": total_supported,
        "imported": imported,
        "skipped": skipped,
        "failed": failed,
    }
