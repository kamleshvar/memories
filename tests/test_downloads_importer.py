"""Downloads (photos + videos), HEIC conversion and the folder importer CLI."""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from yearbook.extensions import db
from yearbook.models import Group, Media, Setting
from yearbook.services import storage
from yearbook.services.importer import import_folder

from .conftest import make_image_bytes


def upload(client, group, files, **fields):
    data = {"group_id": str(group.id), **fields}
    data["files"] = [(fs.stream, fs.filename, fs.content_type) for fs in files]
    return client.post("/admin/api/upload", data=data, content_type="multipart/form-data")


# ---------------------------------------------------------------------------
# Download route
# ---------------------------------------------------------------------------
def test_photo_download_is_an_attachment_with_the_original_bytes(client, app, group, make_photo):
    photo = make_photo(group, filename="Terrace Night.JPG")
    root = Path(app.config["STORAGE_ROOT"])
    original_bytes = (root / "photos" / photo.filename).read_bytes()

    response = client.get(f"/media/{photo.id}/download")
    assert response.status_code == 200
    assert response.mimetype == "image/jpeg"
    disposition = response.headers["Content-Disposition"]
    assert disposition.startswith("attachment;")
    assert re.search(r'filename="?Terrace Night\.jpg"?', disposition)
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.data == original_bytes


def test_video_download_is_an_attachment_with_the_original_bytes(client, app, group, make_video, video_bytes):
    video = make_video(group, filename="terrace-night.mp4")
    response = client.get(f"/media/{video.id}/download")
    assert response.status_code == 200
    assert response.mimetype == "video/mp4"
    disposition = response.headers["Content-Disposition"]
    assert disposition.startswith("attachment;")
    assert re.search(r'filename="?terrace-night\.mp4"?', disposition)
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.data == video_bytes


def test_download_url_is_part_of_the_public_payload(client, group, make_photo, make_video):
    photo = make_photo(group, caption="Photo")
    video = make_video(group, caption="Video")
    payload = client.get(f"/api/groups/{group.slug}/memories", query_string={"per_page": 24}).get_json()
    by_id = {item["id"]: item for item in payload["items"]}
    assert by_id[photo.id]["download_url"].endswith(f"/media/{photo.id}/download?v={photo.id}")
    assert by_id[video.id]["download_url"].endswith(f"/media/{video.id}/download?v={video.id}")
    # The download endpoint is distinct from the stream variant route.
    assert by_id[photo.id]["download_url"] != by_id[photo.id]["original_url"]
    assert by_id[video.id]["download_url"] != by_id[video.id]["stream_url"]


def test_download_round_trip_for_unicode_and_spaced_names(admin_client, app, make_group):
    group = make_group()
    response = upload(
        admin_client,
        group,
        [FileStorage(stream=io.BytesIO(make_image_bytes()), filename="उत्सव की रात (1).jpg", content_type="image/jpeg")],
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    item = response.get_json()["uploaded"][0]
    assert item["original_filename"] == "उत्सव की रात (1).jpg"
    download = admin_client.get(f"/media/{item['id']}/download")
    assert download.status_code == 200
    disposition = download.headers["Content-Disposition"]
    assert disposition.startswith("attachment;")
    assert "filename*=UTF-8''" in disposition
    assert download.data[:3] == b"\xff\xd8\xff"

    # A file uploaded without an extension-like suffix in its stored name keeps
    # the canonical extension from the bytes we actually serve.
    from yearbook.media import _download_filename
    from yearbook.models import Media

    bare = Media(id=99, filename="abc123.jpg", original_filename="holiday snap", media_type="photo")
    assert _download_filename(bare) == "holiday snap.jpg"
    sneaky = Media(id=100, filename="abc123.jpg", original_filename="../../etc/passwd", media_type="photo")
    assert _download_filename(sneaky) == "passwd.jpg"


def test_download_respects_locked_mode_and_inactive_groups(client, group, make_photo, locked_mode, make_group):
    photo = make_photo(group)
    # Locked group, visitor has not unlocked it.
    assert client.get(f"/media/{photo.id}/download").status_code == 403
    # Unlock only this group, then the download works; another locked group stays blocked.
    client.post(f"/g/{group.slug}/unlock", data={"password": "groupkey"})
    assert client.get(f"/media/{photo.id}/download").status_code == 200

    hidden = make_group("Winter Crew", is_active=False)
    hidden_photo = make_photo(hidden)
    assert client.get(f"/media/{hidden_photo.id}/download").status_code == 404


def test_download_admin_bypass_and_missing_media(admin_client, group, make_photo, locked_mode):
    photo = make_photo(group)
    assert admin_client.get(f"/media/{photo.id}/download").status_code == 200
    assert admin_client.get("/media/99999/download").status_code == 404


# ---------------------------------------------------------------------------
# HEIC photographs
# ---------------------------------------------------------------------------
def heic_file(name="IMG_0104.HEIC", size=(640, 480)):
    import pillow_heif

    pillow_heif.register_heif_opener()
    buffer = io.BytesIO()
    Image.new("RGB", size, (95, 120, 85)).save(buffer, format="HEIF", quality=80)
    return FileStorage(stream=io.BytesIO(buffer.getvalue()), filename=name, content_type="image/heic")


@pytest.mark.skipif(not storage.HEIF_AVAILABLE, reason="pillow-heif is not installed")
def test_heic_upload_is_converted_to_jpeg(admin_client, app, make_group):
    group = make_group()
    response = upload(admin_client, group, [heic_file()], caption="From an iPhone")
    assert response.status_code == 200, response.get_data(as_text=True)
    item = response.get_json()["uploaded"][0]
    assert item["media_type"] == "photo"
    assert item["original_filename"] == "IMG_0104.jpg"  # extension follows the stored JPEG
    assert item["width"] == 640 and item["height"] == 480
    assert item["display_url"] and item["original_url"]

    media = db.session.get(Media, item["id"])
    root = Path(app.config["STORAGE_ROOT"])
    stored_original = root / "photos" / media.filename
    assert media.filename.endswith(".jpg")
    with Image.open(stored_original) as img:
        assert img.format == "JPEG" and img.size == (640, 480)
    with Image.open(root / "thumbnails" / media.thumbnail_filename) as thumb:
        assert thumb.format == "WEBP"
    assert media.file_size == stored_original.stat().st_size

    original = admin_client.get(f"/media/{media.id}/original")
    assert original.status_code == 200 and original.mimetype == "image/jpeg"
    download = admin_client.get(f"/media/{media.id}/download")
    assert re.search(r'filename="?IMG_0104\.jpg"?', download.headers["Content-Disposition"])
    assert download.data[:3] == b"\xff\xd8\xff"


@pytest.mark.skipif(not storage.HEIF_AVAILABLE, reason="pillow-heif is not installed")
def test_heic_can_be_used_as_group_cover(admin_client, app, make_group):
    group = make_group()
    cover = heic_file("cover.heic", size=(900, 600))
    response = admin_client.post(
        f"/admin/groups/{group.id}/edit",
        data={"name": group.name, "cover": (cover.stream, "cover.heic")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    db.session.refresh(group)
    assert group.cover_image.endswith(".webp")
    assert (Path(app.config["STORAGE_ROOT"]) / "thumbnails" / group.cover_image).is_file()


def test_fake_heic_is_rejected(admin_client, make_group):
    group = make_group()
    fake = FileStorage(stream=io.BytesIO(b"\x00\x00\x00\x18ftypheic" + b"0" * 200), filename="fake.heic", content_type="image/heic")
    response = upload(admin_client, group, [fake])
    assert response.status_code == 422
    assert response.get_json()["errors"][0]["code"] == "invalid_content"


# ---------------------------------------------------------------------------
# Folder importer
# ---------------------------------------------------------------------------
def _source_folder(tmp_path):
    folder = tmp_path / "memories"
    folder.mkdir()
    for index in range(3):
        (folder / f"IMG_00{index}.jpg").write_bytes(make_image_bytes(400 + index * 10, 300, (60 + index * 10, 70, 90), label=f"photo {index}"))
    (folder / "Pasted image (10).png").write_bytes(make_image_bytes(500, 350, fmt="PNG"))
    (folder / "notes.txt").write_text("not media")
    (folder / "clip.mov").write_bytes(b"\x00\x00\x00\x14ftypqt  " + b"0" * 100)
    (folder / ".hidden.jpg").write_bytes(make_image_bytes())
    sub = folder / "sub"
    sub.mkdir()
    (sub / "nested.jpg").write_bytes(make_image_bytes(320, 240, (190, 60, 40), label="nested"))
    return folder


def test_import_folder_cli_creates_protected_group_and_skips_reruns(app, tmp_path):
    folder = _source_folder(tmp_path)
    runner = app.test_cli_runner()

    result = runner.invoke(
        args=["import-folder", str(folder), "--group", "Friends", "--password", "friends who are growing together"]
    )
    assert result.exit_code == 0, result.output
    assert "Imported 4 of 5 supported files" in result.output
    assert "Skipped 1" in result.output
    assert "notes.txt" in result.output
    assert "clip.mov" in result.output and "Convert the clip to MP4" in result.output
    assert ".hidden.jpg" not in result.output

    group = db.session.scalar(db.select(Group).where(Group.slug == "friends"))
    assert group is not None and group.name == "Friends"
    assert group.check_password("friends who are growing together")
    assert not group.check_password("friends who are growing together ")
    assert group.media and len(group.media) == 4
    assert {m.caption for m in group.media} == {""}
    assert {m.category for m in group.media} == {"general"}
    # Nothing from the source folder was moved or deleted.
    assert (folder / "IMG_000.jpg").is_file() and (folder / "clip.mov").is_file()

    # Re-running skips everything already imported (no duplicates).
    rerun = runner.invoke(args=["import-folder", str(folder), "--group", "Friends"])
    assert rerun.exit_code == 0, rerun.output
    assert "Imported 0 of 5 supported files" in rerun.output
    assert len(db.session.scalars(db.select(Media)).all()) == 4
    db.session.refresh(group)
    assert group.check_password("friends who are growing together")  # password kept

    # Recursive import picks up the nested photo only.
    recursive = runner.invoke(args=["import-folder", str(folder), "--group", "Friends", "--recursive"])
    assert recursive.exit_code == 0, recursive.output
    assert "Imported 1 of 6 supported files" in recursive.output


def test_import_folder_cli_options_and_errors(app, tmp_path, admin_client, make_group):
    folder = _source_folder(tmp_path)
    runner = app.test_cli_runner()
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(make_image_bytes(1200, 800))

    result = runner.invoke(
        args=[
            "import-folder", str(folder), "--group", "Sunday Riders", "--password", "riderkey",
            "--description", "Early alarms and empty highways.", "--category", "special",
            "--date", "2026-08-15", "--cover", str(cover),
        ]
    )
    assert result.exit_code == 0, result.output
    group = db.session.scalar(db.select(Group).where(Group.slug == "sunday-riders"))
    assert group.description == "Early alarms and empty highways."
    assert group.cover_image and group.cover_image.startswith("cover_")
    assert group.check_password("riderkey")
    media = db.session.scalars(db.select(Media).where(Media.group_id == group.id)).all()
    assert len(media) == 4
    assert all(m.category == "special" for m in media)
    assert all(m.captured_at.isoformat() == "2026-08-15" for m in media)
    stored = storage.storage_dirs()
    assert all((stored["photos"] / m.filename).is_file() for m in media)

    # Missing folder / short password / bad date produce friendly CLI errors.
    missing = runner.invoke(args=["import-folder", str(tmp_path / "nope"), "--group", "Ghosts"])
    assert missing.exit_code != 0
    short_pass = runner.invoke(args=["import-folder", str(folder), "--group", "Short Pass", "--password", "abc"])
    assert short_pass.exit_code != 0 and "at least 4 characters" in short_pass.output
    bad_date = runner.invoke(args=["import-folder", str(folder), "--group", "Bad Date", "--date", "15-08-2026"])
    assert bad_date.exit_code != 0 and "YYYY-MM-DD" in bad_date.output
    assert db.session.scalar(db.select(Group).where(Group.slug == "bad-date")) is None
    assert db.session.scalar(db.select(Group).where(Group.slug == "short-pass")) is None


def test_import_folder_function_does_not_duplicate_when_password_changes(app, tmp_path):
    folder = _source_folder(tmp_path)
    first = import_folder(folder, "Friends", password="first-key", category="funny")
    assert len(first["imported"]) == 4
    assert len(first["skipped"]) == 1 and len(first["failed"]) == 1

    second = import_folder(folder, "friends", password="second-key")  # same slug -> same group
    assert len(second["imported"]) == 0
    assert second["group"].id == first["group"].id
    assert second["group"].check_password("second-key")
    assert len(second["group"].media) == 4


def test_import_folder_detects_exif_date_when_available(app, tmp_path):
    folder = tmp_path / "exif"
    folder.mkdir()
    from PIL import Image

    exif = Image.Exif()
    exif[36867] = "2026:03:21 18:45:00"
    img = Image.new("RGB", (320, 240), (40, 60, 80))
    img.save(folder / "IMG_EXIF.jpg", "JPEG", exif=exif.tobytes())
    result = import_folder(folder, "EXIF Crew")
    assert len(result["imported"]) == 1
    assert result["imported"][0].captured_at.isoformat() == "2026-03-21"


def test_set_access_mode_cli(app):
    runner = app.test_cli_runner()
    locked = runner.invoke(args=["set-access-mode", "locked"])
    assert locked.exit_code == 0
    assert Setting.get("access_mode") == "locked"

    opened = runner.invoke(args=["set-access-mode", "open"])
    assert opened.exit_code == 0
    assert Setting.get("access_mode") == "open"

    invalid = runner.invoke(args=["set-access-mode", "chaos"])
    assert invalid.exit_code != 0
