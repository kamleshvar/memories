"""Database models for The Year We Lived."""

from __future__ import annotations

import secrets
from datetime import date, datetime, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def utcnow() -> datetime:
    """Naive UTC timestamp (portable across SQLite / other databases)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Display labels used in templates, filters and API responses.
CATEGORY_LABELS = {
    "funny": "Funny Moments",
    "special": "Special Days",
    "unforgettable": "Unforgettable Memories",
    "general": "Everyday",
}
CATEGORY_CHOICES = tuple(CATEGORY_LABELS.keys())
DEFAULT_CATEGORY = "general"

# Filters exposed in the gallery.  "photographs" and "videos" filter by media
# type; the remaining values filter by semantic category.
FILTERS = {
    "all": "All Memories",
    "photographs": "Photographs",
    "videos": "Videos",
    "funny": "Funny Moments",
    "special": "Special Days",
    "unforgettable": "Unforgettable Memories",
}
FILTER_ORDER = tuple(FILTERS.keys())

MEDIA_TYPES = ("photo", "video")

ACCESS_OPEN = "open"
ACCESS_LOCKED = "locked"
ACCESS_MODES = (ACCESS_OPEN, ACCESS_LOCKED)


class Group(db.Model):
    __tablename__ = "groups"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    slug = db.Column(db.String(120), nullable=False, unique=True, index=True)
    description = db.Column(db.Text, nullable=False, default="")
    cover_image = db.Column(db.String(255), nullable=True)
    password_hash = db.Column(db.String(255), nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    media = db.relationship(
        "Media",
        back_populates="group",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Media.captured_at.desc(), Media.id.desc()",
    )

    __table_args__ = (
        db.CheckConstraint("length(name) >= 2", name="group_name_min_length"),
        db.Index("ix_groups_active_created", "is_active", "created_at"),
    )

    def set_password(self, password: str | None) -> None:
        self.password_hash = generate_password_hash(password) if password else None

    def check_password(self, password: str) -> bool:
        if not self.password_hash or not password:
            return False
        return check_password_hash(self.password_hash, password)

    @property
    def has_password(self) -> bool:
        return bool(self.password_hash)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Group {self.id} {self.slug!r}>"


class Media(db.Model):
    __tablename__ = "media"

    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(
        db.Integer,
        db.ForeignKey("groups.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename = db.Column(db.String(255), nullable=False, unique=True)
    original_filename = db.Column(db.String(255), nullable=False, default="")
    media_type = db.Column(db.String(10), nullable=False)
    caption = db.Column(db.String(500), nullable=False, default="")
    category = db.Column(db.String(30), nullable=False, default=DEFAULT_CATEGORY)
    captured_at = db.Column(db.Date, nullable=False, default=date.today)
    file_size = db.Column(db.BigInteger, nullable=False, default=0)
    # Derived technical metadata (not part of the public payload).
    thumbnail_filename = db.Column(db.String(255), nullable=True)
    display_filename = db.Column(db.String(255), nullable=True)
    width = db.Column(db.Integer, nullable=True)
    height = db.Column(db.Integer, nullable=True)
    duration = db.Column(db.Float, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    group = db.relationship("Group", back_populates="media")

    __table_args__ = (
        db.CheckConstraint("media_type IN ('photo', 'video')", name="media_type_valid"),
        db.CheckConstraint(
            "category IN ('funny', 'special', 'unforgettable', 'general')",
            name="media_category_valid",
        ),
        db.CheckConstraint("file_size >= 0", name="media_file_size_non_negative"),
        db.Index("ix_media_group_captured", "group_id", "captured_at", "id"),
        db.Index("ix_media_group_type_captured", "group_id", "media_type", "captured_at"),
        db.Index("ix_media_group_category_captured", "group_id", "category", "captured_at"),
    )

    @property
    def category_label(self) -> str:
        return CATEGORY_LABELS.get(self.category, self.category.title())

    @property
    def is_video(self) -> bool:
        return self.media_type == "video"

    @property
    def is_photo(self) -> bool:
        return self.media_type == "photo"

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Media {self.id} {self.media_type} group={self.group_id}>"


class Admin(db.Model):
    """Exactly one administrator row exists (id = 1)."""

    __tablename__ = "admins"

    id = db.Column(db.Integer, primary_key=True, default=1)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint("id = 1", name="admin_singleton"),
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        if not password or not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)

    def __repr__(self) -> str:  # pragma: no cover
        return "<Admin id=1>"


class Setting(db.Model):
    """Small key/value store for archive-wide switches."""

    __tablename__ = "settings"

    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(255), nullable=False, default="")

    @classmethod
    def get(cls, key: str, default: str | None = None) -> str | None:
        row = db.session.get(cls, key)
        return row.value if row is not None else default

    @classmethod
    def set(cls, key: str, value: str) -> None:
        row = db.session.get(cls, key)
        if row is None:
            db.session.add(cls(key=key, value=value))
        else:
            row.value = value

    @classmethod
    def get_bool(cls, key: str, default: bool) -> bool:
        raw = cls.get(key)
        if raw is None:
            return default
        return raw == "1"

    @classmethod
    def set_bool(cls, key: str, value: bool) -> None:
        cls.set(key, "1" if value else "0")
