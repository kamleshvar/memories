"""Model constraints, settings, persistence, and small storage helpers."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from yearbook.extensions import db
from yearbook.models import Admin, Group, Media, Setting
from yearbook.services import storage
from yearbook.services.groups import GroupValidationError, create_group, unique_slug
from yearbook.utils import format_date, format_duration, human_size, is_safe_redirect, parse_positive_int, slugify

from .conftest import photo_file


def test_default_setting_is_open_mode(app):
    assert Setting.get("access_mode") == "open"
    assert DB_SCALAR_ADMIN_COUNT() == 1


def DB_SCALAR_ADMIN_COUNT():
    return db.session.query(Admin).count()


def test_single_admin_constraint_rejects_second_row(app):
    db.session.add(Admin(id=2, password_hash="x"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_group_check_constraint_rejects_one_character_name(app):
    db.session.add(Group(name="X", slug="x", description=""))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_media_check_constraints(app, group):
    db.session.add(
        Media(group_id=group.id, filename="a.bin", media_type="audio", category="funny", captured_at=date.today())
    )
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()

    db.session.add(
        Media(group_id=group.id, filename="b.bin", media_type="photo", category="bogus", captured_at=date.today())
    )
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_media_requires_existing_group(app):
    db.session.add(
        Media(group_id=12345, filename="orphan.bin", media_type="photo", category="general", captured_at=date.today())
    )
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_unique_slug_and_slugify():
    assert slugify("The Terrace Lot") == "the-terrace-lot"
    assert slugify("  Café  déjà vu!! ") == "cafe-deja-vu"
    assert slugify("!!!") == "chapter"
    assert len(slugify("A" * 200)) == 80


def test_slug_helpers_in_db(app, group):
    assert unique_slug(group.name) == f"{group.slug}-2"
    assert unique_slug("Brand New Crew") == "brand-new-crew"


def test_group_password_hashing_and_empty_password(app):
    g = create_group("Password Crew", password="secret1")
    assert g.password_hash and g.password_hash != "secret1"
    assert g.check_password("secret1") and not g.check_password("wrong")
    assert not g.check_password("")

    g2 = create_group("No Password Crew", password="")
    assert g2.password_hash is None and not g2.has_password


def test_group_password_length_validation(app):
    with pytest.raises(GroupValidationError):
        create_group("Short Pass", password="abc")
    with pytest.raises(GroupValidationError):
        create_group("Long Pass", password="x" * 200)
    with pytest.raises(GroupValidationError):
        create_group("A")


def test_settings_get_set_bool(app):
    assert Setting.get("missing", "fallback") == "fallback"
    Setting.set("flag", "1")
    db.session.commit()
    assert Setting.get_bool("flag", False) is True
    Setting.set_bool("flag", False)
    db.session.commit()
    assert Setting.get_bool("flag", True) is False


def test_delete_group_cascades_media_rows(app, group, make_photo):
    photo = make_photo(group)
    pid = photo.id
    db.session.delete(group)
    db.session.commit()
    assert db.session.get(Media, pid) is None


def test_utils_helpers():
    assert human_size(0) == "0 B"
    assert human_size(1023) == "1023 B"
    assert human_size(1024) == "1.0 KB"
    assert human_size(5 * 1024 * 1024) == "5.0 MB"
    assert format_duration(None) == ""
    assert format_duration(5) == "0:05"
    assert format_duration(65) == "1:05"
    assert format_duration(3661) == "1:01:01"
    assert format_date(date(2026, 12, 28)) == "28 December 2026"
    assert format_date("2026-12-28", "%d.%m.%Y") == "28.12.2026"

    assert is_safe_redirect("/admin/") is True
    for unsafe in (None, "", "admin", "//evil.example", "https://evil.example", "/\\evil", "/ok\r\nX: y"):
        assert is_safe_redirect(unsafe) is False, unsafe

    assert parse_positive_int("4", 1) == 4
    assert parse_positive_int("abc", 7) == 7
    assert parse_positive_int("-2", 1) == 1
    assert parse_positive_int("100", 1, maximum=24) == 24


def test_storage_delete_is_safe_against_tampered_names(app, group):
    root = __import__("pathlib").Path(app.config["STORAGE_ROOT"])
    secret = root.parent / "outside.txt"
    secret.write_text("keep me")
    # A tampered DB row pointing outside the managed directory must not delete anything.
    fake = Media(filename="../outside.txt", media_type="photo", thumbnail_filename="../../outside.txt")
    storage.delete_media_files(fake)
    assert secret.exists()


def test_storage_usage_counts_only_managed_files(app, group, make_photo):
    before = storage.storage_usage_bytes()
    make_photo(group)
    after = storage.storage_usage_bytes()
    assert after > before
    # Temp/hidden files are ignored.
    (__import__("pathlib").Path(app.config["STORAGE_ROOT"]) / "photos" / ".hidden.part").write_bytes(b"x" * 10)
    assert storage.storage_usage_bytes() == after


def test_original_jpeg_extension_is_canonicalised(app, group):
    from yearbook.services.uploads import create_media_from_upload

    media = create_media_from_upload(photo_file("photo.JPEG"), group)
    assert media.filename.endswith(".jpg")
    assert media.file_size > 0
    files = storage.storage_dirs()
    assert (files["photos"] / media.filename).is_file()
