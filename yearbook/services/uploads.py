"""Create media records from validated uploads, with cleanup on failure."""

from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import CATEGORY_CHOICES, DEFAULT_CATEGORY, Media, utcnow
from ..utils import clean_original_filename, clean_text, file_extension, parse_date
from . import storage
from .storage import UploadError, VIDEO

logger = logging.getLogger(__name__)


def _cleanup_stored(stored: dict) -> None:
    placeholder = Media(
        filename=stored["filename"],
        media_type=stored["media_type"],
        thumbnail_filename=stored.get("thumbnail_filename"),
        display_filename=stored.get("display_filename"),
    )
    try:
        storage.delete_media_files(placeholder)
    except Exception:  # pragma: no cover - best effort cleanup
        logger.exception("Cleanup failed for stored upload")


def detect_media_type(filename: str | None) -> str:
    from ..utils import file_extension

    ext = file_extension(filename)
    if ext in storage.IMAGE_EXTENSIONS:
        return storage.PHOTO
    if ext in storage.VIDEO_EXTENSIONS:
        return storage.VIDEO
    if ext == ".mov":
        raise UploadError(
            "Videos must be MP4, M4V or WebM files. Convert MOV clips to MP4 first.",
            code="invalid_type",
        )
    raise UploadError(
        f"Unsupported file type. Upload JPG, PNG, WebP, GIF"
        f"{', HEIC' if storage.HEIF_AVAILABLE else ''}, MP4, M4V or WebM files.",
        code="invalid_type",
    )


def validate_metadata(caption: str | None, category: str | None, captured_at) -> tuple[str, str, object]:
    try:
        clean_caption = clean_text(caption, 500, "Caption")
    except ValueError as exc:
        raise UploadError(str(exc), code="invalid_caption") from exc
    clean_category = (category or DEFAULT_CATEGORY).strip().lower()
    if clean_category not in CATEGORY_CHOICES:
        raise UploadError("Choose a valid category.", code="invalid_category")
    try:
        clean_date = parse_date(captured_at)
    except (ValueError, TypeError) as exc:
        raise UploadError("Date must use the YYYY-MM-DD format.", code="invalid_date") from exc
    return clean_caption, clean_category, clean_date


def create_media_from_upload(
    file_storage,
    group,
    *,
    caption: str | None = "",
    category: str | None = DEFAULT_CATEGORY,
    captured_at=None,
) -> Media:
    """Validate and persist one uploaded photo or video."""
    from flask import current_app

    if group is None or getattr(group, "id", None) is None:
        raise UploadError("Choose a group for this memory.", code="invalid_group")
    if not getattr(file_storage, "filename", None):
        raise UploadError("No file was selected.", code="empty")

    filename = file_storage.filename
    # Peek at the extension to pick the correct pipeline; the storage layer
    # performs full signature, MIME and decoder validation.
    media_type = detect_media_type(filename)
    clean_caption, clean_category, clean_date = validate_metadata(caption, category, captured_at)

    if media_type == VIDEO:
        stored = storage.save_video_upload(file_storage)
    else:
        stored = storage.save_photo_upload(file_storage)

    # Keep a human-friendly original name, but always match the extension of
    # the bytes we actually stored (e.g. HEIC is converted to JPEG, .JPEG -> .jpg).
    original_name = clean_original_filename(filename)
    stored_ext = stored.get("ext")
    if stored_ext and file_extension(original_name) != stored_ext:
        original_name = f"{Path(original_name).stem or 'memory'}{stored_ext}"

    media = Media(
        group_id=group.id,
        filename=stored["filename"],
        original_filename=original_name,
        media_type=media_type,
        caption=clean_caption,
        category=clean_category,
        captured_at=clean_date,
        file_size=stored["file_size"],
        thumbnail_filename=stored.get("thumbnail_filename"),
        display_filename=stored.get("display_filename"),
        width=stored.get("width"),
        height=stored.get("height"),
        duration=stored.get("duration"),
        created_at=utcnow(),
    )
    try:
        db.session.add(media)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        _cleanup_stored(stored)
        logger.exception("Database error while saving uploaded media")
        raise UploadError(
            "The file was processed but could not be saved. Please try again.",
            code="database_error",
        )
    return media
