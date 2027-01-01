"""Shared pytest fixtures: isolated app, database and storage per test."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from yearbook import create_app, ensure_admin
from yearbook.extensions import db as _db
from yearbook.models import Group, Media, Setting
from yearbook.services.groups import create_group
from yearbook.services.uploads import create_media_from_upload

ADMIN_PASSWORD = "2k26"


# ---------------------------------------------------------------------------
# Image / video factories
# ---------------------------------------------------------------------------
def make_image_bytes(width=640, height=480, color=(70, 90, 110), fmt="JPEG", label=""):
    image = Image.new("RGB", (width, height), color)
    if label:
        from PIL import ImageDraw

        ImageDraw.Draw(image).text((24, 24), label, fill=(250, 250, 250))
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    image.close()
    return buffer.getvalue()


def photo_file(
    filename="frame.jpg",
    *,
    width=640,
    height=480,
    color=(70, 90, 110),
    fmt="JPEG",
    content_type="image/jpeg",
    label="",
):
    data = make_image_bytes(width, height, color, fmt, label)
    return FileStorage(stream=io.BytesIO(data), filename=filename, content_type=content_type)


@pytest.fixture(scope="session")
def video_bytes(tmp_path_factory):
    """A tiny real MP4 generated with the bundled ffmpeg (cached for the session)."""
    import imageio_ffmpeg

    target = tmp_path_factory.mktemp("video") / "sample.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=24",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(target),
        ],
        check=True,
    )
    return target.read_bytes()


@pytest.fixture()
def video_file(video_bytes):
    def _make(filename="clip.mp4"):
        return FileStorage(stream=io.BytesIO(video_bytes), filename=filename, content_type="video/mp4")

    return _make


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------
def build_app(tmp_path: Path, **overrides):
    storage = tmp_path / "storage"
    config = {
        "TESTING": True,
        "APP_ENV": "development",
        "SECRET_KEY": "test-secret-key-" + "a" * 48,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
        "STORAGE_ROOT": str(storage),
        "ADMIN_PASSWORD": ADMIN_PASSWORD,
        "ADMIN_PASSWORD_HASH": "",
        "SYNC_ADMIN_ON_STARTUP": False,
        "WTF_CSRF_ENABLED": False,
        "RATELIMIT_ENABLED": False,
        "MEMORIES_PER_PAGE": 3,
        "PREFERRED_URL_SCHEME": "http",
    }
    config.update(overrides)
    app = create_app(config)
    return app


@pytest.fixture()
def app(tmp_path):
    application = build_app(tmp_path)
    with application.app_context():
        _db.create_all()
        ensure_admin(application)
        yield application
        _db.session.remove()
        _db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def admin_client(app):
    c = app.test_client()
    response = c.post("/admin/login", data={"password": ADMIN_PASSWORD})
    assert response.status_code == 302, response.get_data(as_text=True)
    assert response.headers["Location"].endswith("/admin/")
    return c


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------
@pytest.fixture()
def make_group(app):
    counter = {"n": 0}

    def _make(name="The Terrace Lot", description="A chapter of 2026.", password=None, is_active=True, cover=None):
        counter["n"] += 1
        return create_group(
            name=f"{name}" if counter["n"] == 1 else f"{name} {counter['n']}",
            description=description,
            password=password,
            is_active=is_active,
            cover_file=cover,
        )

    return _make


@pytest.fixture()
def group(make_group):
    return make_group(password="groupkey")


@pytest.fixture()
def visitor_client(app):
    """A signed-out visitor with a clean session."""
    return app.test_client()


@pytest.fixture()
def locked_mode(app):
    Setting.set("access_mode", "locked")
    _db.session.commit()
    return Setting.get("access_mode")


@pytest.fixture()
def make_photo(app):
    def _make(group, *, caption="", category="general", captured_at="2026-05-01", filename="frame.jpg", **image_kwargs):
        media = create_media_from_upload(
            photo_file(filename=filename, **image_kwargs),
            group,
            caption=caption,
            category=category,
            captured_at=captured_at,
        )
        return media

    return _make


@pytest.fixture()
def make_video(app, video_file):
    def _make(group, *, caption="", category="general", captured_at="2026-06-01", filename="clip.mp4"):
        return create_media_from_upload(
            video_file(filename=filename),
            group,
            caption=caption,
            category=category,
            captured_at=captured_at,
        )

    return _make


def stored_files(app, media: Media) -> list[Path]:
    """Every existing on-disk file belonging to a media row."""
    root = Path(app.config["STORAGE_ROOT"])
    folder = "videos" if media.media_type == "video" else "photos"
    candidates = [root / folder / media.filename]
    for name in (media.thumbnail_filename, media.display_filename):
        if name:
            candidates.append(root / "thumbnails" / name)
    return [p for p in candidates if p.exists()]


@pytest.fixture()
def captured_media_row(app):
    """Used by tests to fabricate a bare row (storage tests)."""
    return Media
