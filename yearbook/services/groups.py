"""Group management operations used by the studio."""

from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import Group, Media, utcnow
from ..utils import MAX_DESCRIPTION, MAX_NAME, MAX_PASSWORD, MIN_PASSWORD, clean_text, slugify
from . import storage
from .storage import UploadError

logger = logging.getLogger(__name__)


class GroupValidationError(ValueError):
    """User-facing group form validation error."""


def _validate_name(name: str | None) -> str:
    try:
        cleaned = clean_text(name, MAX_NAME, "Group name")
    except ValueError as exc:
        raise GroupValidationError(str(exc)) from exc
    if len(cleaned) < 2:
        raise GroupValidationError("Group name must be at least 2 characters.")
    return cleaned


def _validate_description(description: str | None) -> str:
    try:
        return clean_text(description, MAX_DESCRIPTION, "Description")
    except ValueError as exc:
        raise GroupValidationError(str(exc)) from exc


def _validate_password(password: str | None) -> str | None:
    if password is None or password == "":
        return None
    if len(password) < MIN_PASSWORD:
        raise GroupValidationError(f"Group password must be at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise GroupValidationError(f"Group password must be {MAX_PASSWORD} characters or fewer.")
    return password


def unique_slug(name: str) -> str:
    base = slugify(name)
    candidate = base
    counter = 2
    while db.session.scalar(select(Group.id).where(Group.slug == candidate)) is not None:
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def get_group(group_id: int) -> Group | None:
    return db.session.get(Group, group_id)


def list_groups(*, include_inactive: bool = False) -> list[Group]:
    stmt = select(Group).order_by(Group.created_at.asc(), Group.id.asc())
    if not include_inactive:
        stmt = stmt.where(Group.is_active.is_(True))
    return list(db.session.scalars(stmt).all())


def group_stats(group_ids: list[int] | None = None) -> dict[int, dict[str, int]]:
    """Counts for many groups in one aggregate query (avoids N+1)."""
    stmt = select(Group.id).order_by(Group.id.asc())
    if group_ids is not None:
        if not group_ids:
            return {}
        stmt = stmt.where(Group.id.in_(group_ids))
    ids = list(db.session.scalars(stmt).all())
    stats = {gid: {"photos": 0, "videos": 0, "total": 0} for gid in ids}
    rows = db.session.execute(
        select(Media.group_id, Media.media_type, func.count(Media.id))
        .where(Media.group_id.in_(ids))
        .group_by(Media.group_id, Media.media_type)
    ).all()
    for gid, media_type, count in rows:
        bucket = stats.setdefault(gid, {"photos": 0, "videos": 0, "total": 0})
        if media_type == "video":
            bucket["videos"] += int(count)
        else:
            bucket["photos"] += int(count)
        bucket["total"] += int(count)
    return stats


def create_group(
    name: str,
    description: str = "",
    password: str | None = None,
    is_active: bool = True,
    cover_file=None,
) -> Group:
    clean_name = _validate_name(name)
    clean_description = _validate_description(description)
    clean_password = _validate_password(password)

    new_cover = None
    if cover_file is not None and getattr(cover_file, "filename", ""):
        new_cover = storage.save_cover_upload(cover_file)

    group = Group(
        name=clean_name,
        slug=unique_slug(clean_name),
        description=clean_description,
        cover_image=new_cover["filename"] if new_cover else None,
        is_active=bool(is_active),
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    group.set_password(clean_password)
    try:
        db.session.add(group)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        if new_cover:
            storage.delete_cover_file(new_cover["filename"])
        logger.exception("Could not create group")
        raise GroupValidationError("The group could not be saved. Please try again.")
    return group


def update_group(
    group: Group,
    name: str,
    description: str,
    password: str | None = None,
    remove_password: bool = False,
    is_active: bool = True,
    cover_file=None,
) -> Group:
    clean_name = _validate_name(name)
    clean_description = _validate_description(description)
    clean_password = _validate_password(password)
    if clean_password and remove_password:
        raise GroupValidationError("Enter a new password or choose to remove it, not both.")

    new_cover = None
    if cover_file is not None and getattr(cover_file, "filename", ""):
        new_cover = storage.save_cover_upload(cover_file)

    old_cover = group.cover_image
    group.name = clean_name
    group.description = clean_description
    group.is_active = bool(is_active)
    group.updated_at = utcnow()
    if clean_password:
        group.set_password(clean_password)
    elif remove_password:
        group.password_hash = None
    if new_cover:
        group.cover_image = new_cover["filename"]
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        if new_cover:
            storage.delete_cover_file(new_cover["filename"])
        logger.exception("Could not update group %s", group.id)
        raise GroupValidationError("The group could not be updated. Please try again.")
    if new_cover and old_cover and old_cover != new_cover["filename"]:
        storage.delete_cover_file(old_cover)
    return group


def delete_group(group: Group) -> int:
    """Delete a group, its media rows and every stored file."""
    media_rows = [
        {
            "filename": m.filename,
            "media_type": m.media_type,
            "thumbnail_filename": m.thumbnail_filename,
            "display_filename": m.display_filename,
        }
        for m in group.media
    ]
    cover = group.cover_image
    count = len(media_rows)
    try:
        db.session.delete(group)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Could not delete group %s", group.id)
        raise GroupValidationError("The group could not be deleted. Please try again.")

    for row in media_rows:
        storage.delete_media_files(Media(**row))
    storage.delete_cover_file(cover)
    return count


def toggle_group(group: Group) -> bool:
    group.is_active = not group.is_active
    group.updated_at = utcnow()
    db.session.commit()
    return group.is_active
