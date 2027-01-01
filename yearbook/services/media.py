"""Read-side media queries, filtering, pagination and serialization."""

from __future__ import annotations

import math

from flask import current_app, url_for
from sqlalchemy import case, func, select
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import FILTERS, Group, Media
from ..utils import format_date, format_date_short, format_duration


def normalize_filter(value: str | None) -> str:
    return value if value in FILTERS else "all"


def _filter_conditions(group_id: int, filter_name: str) -> list:
    conditions = [Media.group_id == group_id]
    if filter_name == "photographs":
        conditions.append(Media.media_type == "photo")
    elif filter_name == "videos":
        conditions.append(Media.media_type == "video")
    elif filter_name in {"funny", "special", "unforgettable"}:
        conditions.append(Media.category == filter_name)
    return conditions


def paginate_media(
    group_id: int,
    filter_name: str = "all",
    page: int = 1,
    per_page: int | None = None,
    *,
    clamp: bool = False,
) -> dict:
    """Return one filtered page of media using two efficient queries."""
    filter_name = normalize_filter(filter_name)
    cfg = current_app.config
    per_page = per_page or cfg["MEMORIES_PER_PAGE"]
    per_page = max(1, min(int(per_page), cfg["MAX_PAGE_SIZE"]))
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 1
    page = max(1, page)

    conditions = _filter_conditions(group_id, filter_name)
    total = int(db.session.scalar(select(func.count(Media.id)).where(*conditions)) or 0)
    pages = math.ceil(total / per_page) if total else 0
    if clamp and pages and page > pages:
        page = pages
    items = list(
        db.session.scalars(
            select(Media)
            .where(*conditions)
            .order_by(Media.captured_at.desc(), Media.id.desc())
            .limit(per_page)
            .offset((page - 1) * per_page)
        ).all()
    )
    return {
        "items": items,
        "page": page,
        "per_page": per_page,
        "total": total,
        "pages": pages,
        "has_prev": page > 1,
        "has_next": page < pages,
        "prev_page": page - 1 if page > 1 else None,
        "next_page": page + 1 if page < pages else None,
    }


def serialize_media(media: Media) -> dict:
    """JSON-safe payload used by the gallery API and lightbox."""
    is_video = media.media_type == "video"
    if media.width and media.height and media.height > 0:
        aspect = media.width / media.height
    else:
        aspect = 16 / 9 if is_video else 4 / 3
    aspect = round(max(0.62, min(aspect, 1.85)), 4)
    data = {
        "aspect_ratio": aspect,
        "id": media.id,
        "group_id": media.group_id,
        "media_type": media.media_type,
        "caption": media.caption or "",
        "category": media.category,
        "category_label": media.category_label,
        "captured_at": media.captured_at.isoformat() if media.captured_at else "",
        "date_label": format_date_short(media.captured_at),
        "date_long": format_date(media.captured_at),
        "width": media.width,
        "height": media.height,
        "duration": media.duration,
        "duration_label": format_duration(media.duration) if is_video else "",
        "has_thumbnail": bool(media.thumbnail_filename),
        "thumb_url": url_for("media.file", media_id=media.id, variant="thumb", v=media.id),
        "download_url": url_for("media.download", media_id=media.id, v=media.id),
        "created_at": media.created_at.isoformat() if media.created_at else "",
    }
    if is_video:
        data.update(
            {
                "display_url": None,
                "stream_url": url_for("media.file", media_id=media.id, variant="stream", v=media.id),
                "poster_url": (
                    url_for("media.file", media_id=media.id, variant="poster", v=media.id)
                    if media.thumbnail_filename
                    else None
                ),
                "original_url": None,
            }
        )
    else:
        data.update(
            {
                "display_url": url_for("media.file", media_id=media.id, variant="display", v=media.id),
                "stream_url": None,
                "poster_url": None,
                "original_url": url_for("media.file", media_id=media.id, variant="original", v=media.id),
            }
        )
    return data


def filter_counts(group_id: int) -> dict[str, int]:
    """Counts for every gallery filter in a single aggregate query."""
    row = db.session.execute(
        select(
            func.count(Media.id),
            func.coalesce(func.sum(case((Media.media_type == "photo", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Media.media_type == "video", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Media.category == "funny", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Media.category == "special", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Media.category == "unforgettable", 1), else_=0)), 0),
        ).where(Media.group_id == group_id)
    ).one()
    return {
        "all": int(row[0] or 0),
        "photographs": int(row[1] or 0),
        "videos": int(row[2] or 0),
        "funny": int(row[3] or 0),
        "special": int(row[4] or 0),
        "unforgettable": int(row[5] or 0),
    }


def recent_media(limit: int = 6, *, only_public: bool = True) -> list[Media]:
    """Most recent frames across active groups (for landing previews)."""
    stmt = (
        select(Media)
        .join(Group, Media.group_id == Group.id)
        .options(selectinload(Media.group))
        .where(Group.is_active.is_(True))
        .order_by(Media.created_at.desc(), Media.id.desc())
        .limit(limit * 3 if only_public else limit)
    )
    items = list(db.session.scalars(stmt).all())
    if only_public:
        from .access import group_is_unlocked

        items = [m for m in items if group_is_unlocked(m.group)][:limit]
    return items


def reel_photos(
    limit: int = 12,
    *,
    group_id: int | None = None,
    only_public: bool = True,
) -> list[Media]:
    """Evenly spaced photographs from across the year for the animated reel.

    Photographs are ordered oldest to newest and then sampled at even
    intervals, so the reel tells the story of the chapter(s) rather than only
    showing whatever was uploaded last.  In locked mode only groups the
    visitor can already open are included.
    """
    stmt = (
        select(Media)
        .join(Group, Media.group_id == Group.id)
        .options(selectinload(Media.group))
        .where(
            Group.is_active.is_(True),
            Media.media_type == "photo",
            Media.thumbnail_filename.is_not(None),
        )
        .order_by(Media.captured_at.asc(), Media.id.asc())
    )
    if group_id is not None:
        stmt = stmt.where(Media.group_id == group_id)
    items = list(db.session.scalars(stmt).all())
    if only_public:
        from .access import group_is_unlocked

        items = [m for m in items if group_is_unlocked(m.group)]
    if limit > 0 and len(items) > limit:
        last = len(items) - 1
        step = last / (limit - 1) if limit > 1 else 0
        picks = sorted({round(i * step) for i in range(limit)})
        items = [items[i] for i in picks]
    return items


def reel_is_available(*, only_public: bool = True) -> bool:
    """Cheap existence check for the Reel navigation link.

    Unlike :func:`reel_photos` this never loads the media rows themselves; it
    only asks whether at least one photograph exists in a chapter the current
    visitor is allowed to open.
    """
    from .access import group_is_unlocked

    groups = list(
        db.session.scalars(select(Group).where(Group.is_active.is_(True))).all()
    )
    for group in groups:
        if only_public and not group_is_unlocked(group):
            continue
        exists = db.session.scalar(
            select(Media.id)
            .where(
                Media.group_id == group.id,
                Media.media_type == "photo",
                Media.thumbnail_filename.is_not(None),
            )
            .limit(1)
        )
        if exists is not None:
            return True
    return False


def latest_photo_for_group(group_id: int) -> Media | None:
    return db.session.scalar(
        select(Media)
        .where(Media.group_id == group_id, Media.media_type == "photo")
        .order_by(Media.captured_at.desc(), Media.id.desc())
        .limit(1)
    )
