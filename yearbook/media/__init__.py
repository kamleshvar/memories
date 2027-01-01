"""Protected media delivery with authorization, caching rules and Range support.

Files are stored outside the static directory and are only reachable through
these routes.  Every request re-checks group visibility and access before any
bytes are served.
"""

from __future__ import annotations

from pathlib import Path

from flask import Blueprint, abort, send_file
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import Group, Media
from ..services.access import group_is_unlocked, is_admin
from ..services.storage import IMAGE_MIMETYPES, VIDEO_MIMETYPES, storage_dirs
from ..utils import clean_original_filename, file_extension

bp = Blueprint("media", __name__)

_PHOTO_VARIANTS = {"thumb", "display", "original"}
_VIDEO_VARIANTS = {"thumb", "poster", "stream", "original"}
_PRIVATE_CACHE = "private, max-age=600"
_PRIVATE_NO_STORE = "private, no-store"


def _send_stored(path: Path, mimetype: str, cache_control: str):
    if not path.is_file():
        abort(404)
    try:
        response = send_file(
            path,
            mimetype=mimetype,
            conditional=True,
            etag=True,
            last_modified=path.stat().st_mtime,
            max_age=0,
        )
    except OSError:
        abort(404)
    response.headers["Cache-Control"] = cache_control
    response.headers["Accept-Ranges"] = "bytes"
    return response


def _resolve_media_file(media: Media, variant: str) -> tuple[Path, str, str] | None:
    dirs = storage_dirs()
    if media.media_type == "photo":
        if variant not in _PHOTO_VARIANTS:
            return None
        original_path = dirs["photos"] / media.filename
        original_mime = IMAGE_MIMETYPES.get(file_extension(media.filename), "application/octet-stream")
        if variant == "thumb":
            if media.thumbnail_filename:
                return dirs["thumbnails"] / media.thumbnail_filename, "image/webp", _PRIVATE_CACHE
            return original_path, original_mime, _PRIVATE_NO_STORE
        if variant == "display":
            if media.display_filename:
                return dirs["thumbnails"] / media.display_filename, "image/webp", _PRIVATE_NO_STORE
            return original_path, original_mime, _PRIVATE_NO_STORE
        return original_path, original_mime, _PRIVATE_NO_STORE

    if media.media_type == "video":
        if variant not in _VIDEO_VARIANTS:
            return None
        if variant in {"thumb", "poster"}:
            if not media.thumbnail_filename:
                return None
            return dirs["thumbnails"] / media.thumbnail_filename, "image/jpeg", _PRIVATE_CACHE
        stream_mime = VIDEO_MIMETYPES.get(file_extension(media.filename), "application/octet-stream")
        return dirs["videos"] / media.filename, stream_mime, _PRIVATE_NO_STORE

    return None


def _authorized_media(media_id: int) -> Media:
    """Load a media row and enforce visibility + group access for every request."""
    media = db.session.get(Media, media_id)
    if media is None:
        abort(404)
    group = db.session.get(Group, media.group_id)
    if group is None:
        abort(404)
    if not group.is_active and not is_admin():
        abort(404)
    if not group_is_unlocked(group):
        abort(403)
    return media


@bp.get("/<int:media_id>/<variant>", endpoint="file")
def file(media_id: int, variant: str):
    media = _authorized_media(media_id)
    resolved = _resolve_media_file(media, variant)
    if resolved is None:
        abort(404)
    path, mimetype, cache_control = resolved
    return _send_stored(path, mimetype, cache_control)


def _download_filename(media: Media) -> str:
    """Friendly attachment name that matches the bytes actually stored."""
    original = clean_original_filename(media.original_filename or "")
    stem = Path(original).stem.strip(" .") or f"memory-{media.id}"
    ext = file_extension(media.filename)
    return f"{stem[:160]}{ext}"


@bp.get("/<int:media_id>/download", endpoint="download")
def download(media_id: int):
    """Stream the original photo or video as a file attachment."""
    media = _authorized_media(media_id)
    dirs = storage_dirs()
    ext = file_extension(media.filename)
    if media.media_type == "photo":
        path = dirs["photos"] / media.filename
        mimetype = IMAGE_MIMETYPES.get(ext, "application/octet-stream")
    elif media.media_type == "video":
        path = dirs["videos"] / media.filename
        mimetype = VIDEO_MIMETYPES.get(ext, "application/octet-stream")
    else:  # pragma: no cover - guarded by DB constraint
        abort(404)
    if not path.is_file():
        abort(404)
    try:
        response = send_file(
            path,
            mimetype=mimetype,
            as_attachment=True,
            download_name=_download_filename(media),
            conditional=False,
            etag=True,
            last_modified=path.stat().st_mtime,
            max_age=0,
        )
    except OSError:
        abort(404)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/group/<int:group_id>/cover", endpoint="cover")
def cover(group_id: int):
    group = db.session.get(Group, group_id)
    if group is None:
        abort(404)
    if not group.is_active and not is_admin():
        abort(404)
    if not group_is_unlocked(group):
        abort(403)
    if not group.cover_image:
        abort(404)
    dirs = storage_dirs()
    return _send_stored(dirs["thumbnails"] / group.cover_image, "image/webp", _PRIVATE_CACHE)
