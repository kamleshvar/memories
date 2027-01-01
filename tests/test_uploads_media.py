"""Upload pipeline, validation rules, metadata editing and cleanup."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from yearbook.extensions import db
from yearbook.models import Media

from .conftest import make_image_bytes, photo_file, stored_files


def upload(client, group, files, **fields):
    data = {"group_id": str(group.id), **fields}
    data["files"] = [(fs.stream, fs.filename, fs.content_type) for fs in files]
    return client.post("/admin/api/upload", data=data, content_type="multipart/form-data")


def test_photo_upload_creates_original_thumb_and_display(admin_client, app, make_group):
    group = make_group()
    response = upload(
        admin_client,
        group,
        [photo_file("Terrace Night.JPG", width=2400, height=1600, label="terrace")],
        caption="  The terrace at night  ",
        category="unforgettable",
        captured_at="2026-12-28",
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["uploaded_count"] == 1 and payload["error_count"] == 0
    assert payload["group"] == {"id": group.id, "name": group.name}
    item = payload["uploaded"][0]
    assert item["media_type"] == "photo"
    assert item["caption"] == "The terrace at night"
    assert item["category"] == "unforgettable"
    assert item["captured_at"] == "2026-12-28"
    assert item["original_filename"] == "Terrace Night.JPG"
    assert item["width"] == 2400 and item["height"] == 1600
    assert item["thumb_url"].endswith(f"/media/{item['id']}/thumb?v={item['id']}")
    assert item["display_url"] and item["original_url"]

    media = db.session.get(Media, item["id"])
    assert media.group_id == group.id and media.original_filename == "Terrace Night.JPG"
    files = stored_files(app, media)
    assert len(files) == 3  # original + thumb + display
    root = Path(app.config["STORAGE_ROOT"])
    # Random stored names, never derived from the user-supplied filename.
    assert "terrace" not in media.filename.lower()
    assert (root / "photos" / media.filename).stat().st_size > 0
    for name in (media.thumbnail_filename, media.display_filename):
        with Image.open(root / "thumbnails" / name) as img:
            assert img.format == "WEBP"
    with Image.open(root / "thumbnails" / media.thumbnail_filename) as thumb:
        assert max(thumb.size) == app.config["THUMBNAIL_MAX"]
    with Image.open(root / "thumbnails" / media.display_filename) as display:
        assert max(display.size) == app.config["DISPLAY_MAX"]
    # The stored original is the untouched uploaded JPEG.
    with Image.open(root / "photos" / media.filename) as original:
        assert original.format == "JPEG" and original.size == (2400, 1600)


def test_png_and_webp_are_accepted(admin_client, make_group):
    group = make_group()
    png = FileFactory.png("shot.png")
    webp = FileFactory.webp("shot.webp")
    response = upload(admin_client, group, [png, webp])
    payload = response.get_json()
    assert response.status_code == 200
    assert payload["uploaded_count"] == 2


class FileFactory:
    @staticmethod
    def png(name, size=(320, 240)):
        return _buffer_file(name, make_image_bytes(*size, fmt="PNG"), "image/png")

    @staticmethod
    def webp(name, size=(320, 240)):
        return _buffer_file(name, make_image_bytes(*size, fmt="WEBP"), "image/webp")


def _buffer_file(name, data, content_type):
    from werkzeug.datastructures import FileStorage

    return FileStorage(stream=io.BytesIO(data), filename=name, content_type=content_type)


def test_video_upload_creates_stream_and_poster(admin_client, app, make_group, video_file):
    group = make_group()
    response = upload(
        admin_client,
        group,
        [video_file("terrace-night.mp4")],
        caption="Three seconds of noise",
        category="funny",
        captured_at="2026-12-30",
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    item = response.get_json()["uploaded"][0]
    assert item["media_type"] == "video"
    assert item["stream_url"].endswith(f"/media/{item['id']}/stream?v={item['id']}")
    assert item["poster_url"].endswith(f"/media/{item['id']}/poster?v={item['id']}")
    assert item["thumb_url"].endswith(f"/media/{item['id']}/thumb?v={item['id']}")
    assert item["original_url"] is None and item["display_url"] is None
    assert 1.5 <= item["duration"] <= 2.6
    assert item["width"] == 320 and item["height"] == 240
    assert item["duration_label"].startswith("0:0")

    media = db.session.get(Media, item["id"])
    root = Path(app.config["STORAGE_ROOT"])
    assert (root / "videos" / media.filename).is_file()
    assert (root / "photos" / media.filename).exists() is False
    poster = root / "thumbnails" / media.thumbnail_filename
    assert poster.is_file() and media.thumbnail_filename.endswith("_poster.jpg")
    with Image.open(poster) as img:
        assert img.size == (320, 240)


def test_partial_batch_reports_per_file_errors_and_client_ids(admin_client, app, make_group):
    group = make_group()
    not_image = _buffer_file("broken.jpg", b"this is not an image at all", "image/jpeg")
    good = photo_file("good.jpg")
    response = upload(
        admin_client,
        group,
        [not_image, good],
        captions=json.dumps(["Broken one", "Good one"]),
        client_ids=json.dumps(["client-bad", "client-good"]),
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["uploaded_count"] == 1 and payload["error_count"] == 1
    assert payload["uploaded"][0]["client_id"] == "client-good"
    assert payload["uploaded"][0]["caption"] == "Good one"
    assert payload["errors"][0]["client_id"] == "client-bad"
    assert payload["errors"][0]["filename"] == "broken.jpg"
    assert payload["errors"][0]["code"] == "invalid_content"
    assert "does not match" in payload["errors"][0]["error"]
    # Only the valid file produced a row and files on disk.
    rows = db.session.scalars(db.select(Media)).all()
    assert len(rows) == 1 and rows[0].caption == "Good one"
    root = Path(app.config["STORAGE_ROOT"])
    assert len(list((root / "photos").glob("*.jpg"))) == 1


def test_all_invalid_batch_returns_422_with_json(admin_client, make_group):
    group = make_group()
    txt = _buffer_file("notes.txt", b"hello", "text/plain")
    mov = _buffer_file("clip.mov", b"\x00\x00\x00\x14ftypqt  " + b"0" * 100, "video/quicktime")
    response = upload(admin_client, group, [txt, mov])
    assert response.status_code == 422
    payload = response.get_json()
    assert payload["ok"] is False
    assert payload["uploaded_count"] == 0 and payload["error_count"] == 2
    by_name = {e["filename"]: e for e in payload["errors"]}
    assert "Unsupported file type" in by_name["notes.txt"]["error"]
    assert "Convert MOV clips to MP4 first" in by_name["clip.mov"]["error"]
    assert db.session.scalar(db.select(db.func.count(Media.id))) == 0


def test_spoofed_content_is_rejected(admin_client, make_group):
    group = make_group()
    png_named_jpg = _buffer_file("actually-a-png.jpg", make_image_bytes(fmt="PNG"), "image/jpeg")
    fake_video = _buffer_file("fake.mp4", b"\x00\x00\x00\x14ftypisom" + b"0" * 64, "video/mp4")
    response = upload(admin_client, group, [png_named_jpg, fake_video])
    assert response.status_code == 422
    errors = {e["filename"]: e for e in response.get_json()["errors"]}
    assert errors["actually-a-png.jpg"]["code"] == "invalid_content"
    assert errors["fake.mp4"]["code"] == "invalid_content"


def test_mov_is_rejected_with_conversion_hint(admin_client, make_group, video_bytes):
    group = make_group()
    mov = _buffer_file("clip.mov", video_bytes, "video/quicktime")
    response = upload(admin_client, group, [mov])
    assert response.status_code == 422
    payload = response.get_json()
    assert "Convert MOV clips to MP4 first" in payload["errors"][0]["error"]


def test_upload_size_limits_and_empty_files(admin_client, app, make_group):
    group = make_group()
    app.config["MAX_PHOTO_SIZE"] = 1024
    big = _buffer_file("big.jpg", make_image_bytes(800, 600), "image/jpeg")
    response = upload(admin_client, group, [big])
    assert response.status_code == 422
    error = response.get_json()["errors"][0]
    assert error["code"] == "too_large"
    assert "larger than" in error["error"]

    empty = _buffer_file("empty.jpg", b"", "image/jpeg")
    app.config["MAX_PHOTO_SIZE"] = 25 * 1024 * 1024
    response = upload(admin_client, group, [empty])
    assert response.status_code == 422
    # An empty file is reported as "No file was selected" or "empty" depending on filename handling.
    assert response.get_json()["errors"][0]["code"] in {"empty", "invalid_type"}


def test_upload_requires_group_files_and_valid_metadata(admin_client, make_group):
    group = make_group()
    no_group = admin_client.post(
        "/admin/api/upload",
        data={"files": [(io.BytesIO(make_image_bytes()), "a.jpg")]},
        content_type="multipart/form-data",
    )
    assert no_group.status_code == 400
    assert "Choose a group" in no_group.get_json()["error"]

    missing_group = admin_client.post(
        "/admin/api/upload",
        data={"group_id": "99999", "files": [(io.BytesIO(make_image_bytes()), "a.jpg")]},
        content_type="multipart/form-data",
    )
    assert missing_group.status_code == 400

    no_files = admin_client.post(
        "/admin/api/upload", data={"group_id": str(group.id)}, content_type="multipart/form-data"
    )
    assert no_files.status_code == 400
    assert "at least one" in no_files.get_json()["error"]

    bad_category = upload(admin_client, group, [photo_file()], category="boring")
    assert bad_category.status_code == 400
    assert bad_category.get_json()["code"] == "invalid_category"

    bad_date = upload(admin_client, group, [photo_file()], captured_at="28-12-2026")
    assert bad_date.status_code == 400
    assert bad_date.get_json()["code"] == "invalid_date"


def test_upload_limits_file_count(admin_client, app, make_group):
    group = make_group()
    app.config["MAX_FILES_PER_UPLOAD"] = 2
    response = upload(admin_client, group, [photo_file("a.jpg"), photo_file("b.jpg"), photo_file("c.jpg")])
    assert response.status_code == 400
    assert "at most 2 files" in response.get_json()["error"]


def test_captions_beyond_500_and_overlong_limit(admin_client, make_group):
    group = make_group()
    response = upload(admin_client, group, [photo_file()], caption="x" * 501)
    assert response.status_code == 422
    assert response.get_json()["errors"][0]["code"] == "invalid_caption"


def test_default_caption_and_category_from_batch_fields(admin_client, make_group):
    group = make_group()
    response = upload(
        admin_client,
        group,
        [photo_file("one.jpg"), photo_file("two.jpg")],
        caption="Batch caption",
        category="special",
    )
    payload = response.get_json()
    assert payload["uploaded_count"] == 2
    assert {item["caption"] for item in payload["uploaded"]} == {"Batch caption"}
    assert {item["category"] for item in payload["uploaded"]} == {"special"}


def test_media_edit_updates_metadata_and_moves_group(admin_client, make_group, make_photo):
    first = make_group("First Group")
    second = make_group("Second Group")
    media = make_photo(first, caption="Original caption", category="funny", captured_at="2026-01-05")

    page = admin_client.get(f"/admin/media/{media.id}/edit")
    assert page.status_code == 200
    assert "Edit memory — Studio" in page.get_data(as_text=True)

    response = admin_client.post(
        f"/admin/media/{media.id}/edit",
        data={
            "caption": "  Updated caption  ",
            "category": "special",
            "captured_at": "2026-11-19",
            "group_id": str(second.id),
        },
    )
    assert response.status_code == 302
    assert f"group={second.id}" in response.headers["Location"]
    db.session.refresh(media)
    assert media.caption == "Updated caption"
    assert media.category == "special"
    assert media.captured_at.isoformat() == "2026-11-19"
    assert media.group_id == second.id


def test_media_edit_rejects_invalid_input(admin_client, make_group, make_photo):
    group = make_group()
    media = make_photo(group, caption="Keep me")
    response = admin_client.post(
        f"/admin/media/{media.id}/edit",
        data={"caption": "x" * 501, "category": "funny", "captured_at": "2026-02-02", "group_id": str(group.id)},
    )
    assert response.status_code == 200
    assert "500 characters" in response.get_data(as_text=True)

    response = admin_client.post(
        f"/admin/media/{media.id}/edit",
        data={"caption": "ok", "category": "not-a-category", "captured_at": "2026-02-02", "group_id": str(group.id)},
    )
    assert response.status_code == 200
    assert "valid category" in response.get_data(as_text=True)

    response = admin_client.post(
        f"/admin/media/{media.id}/edit",
        data={"caption": "ok", "category": "funny", "captured_at": "bad-date", "group_id": str(group.id)},
    )
    assert response.status_code == 200
    assert "YYYY-MM-DD" in response.get_data(as_text=True)
    db.session.refresh(media)
    assert media.caption == "Keep me"

    response = admin_client.post(
        f"/admin/media/{media.id}/edit",
        data={"caption": "ok", "category": "funny", "captured_at": "2026-02-02", "group_id": "99999"},
    )
    assert response.status_code == 200
    db.session.refresh(media)
    assert media.caption == "Keep me"


def test_media_delete_removes_row_and_all_files(admin_client, app, make_group, make_photo, make_video):
    group = make_group()
    photo = make_photo(group)
    video = make_video(group)
    photo_files = stored_files(app, photo)
    video_files = stored_files(app, video)
    assert len(photo_files) == 3 and len(video_files) == 2

    response = admin_client.post(f"/admin/media/{photo.id}/delete")
    assert response.status_code == 302
    assert db.session.get(Media, photo.id) is None
    assert all(not p.exists() for p in photo_files)
    # The sibling video is untouched.
    assert db.session.get(Media, video.id) is not None

    admin_client.post(f"/admin/media/{video.id}/delete")
    assert db.session.get(Media, video.id) is None
    assert all(not p.exists() for p in video_files)


def test_media_delete_requires_admin(client, make_group, make_photo):
    group = make_group()
    media = make_photo(group)
    assert client.post(f"/admin/media/{media.id}/delete").status_code == 302
    assert db.session.get(Media, media.id) is not None


def test_studio_library_filters_and_pagination(admin_client, make_group, make_photo, make_video):
    first = make_group("Hostel 204")
    second = make_group("Sunday Riders")
    for index in range(4):
        make_photo(first, caption=f"Hostel photo {index}", category="funny" if index % 2 else "special")
    make_video(first, caption="Hostel clip", category="unforgettable")
    make_photo(second, caption="Riders photo", category="general")

    all_page = admin_client.get("/admin/media").get_data(as_text=True)
    assert "Hostel photo" in all_page and "Riders photo" in all_page

    filtered = admin_client.get(f"/admin/media?group={first.id}&type=video").get_data(as_text=True)
    assert "Hostel clip" in filtered
    assert "Hostel photo" not in filtered and "Riders photo" not in filtered

    category = admin_client.get(f"/admin/media?category=special").get_data(as_text=True)
    assert "Hostel photo" in category and "Hostel clip" not in category

    # 5 media in the first group; MEDIA_PER_PAGE is 18, force overflow with a smaller page size check on the query param.
    out_of_range = admin_client.get("/admin/media?page=99")
    assert out_of_range.status_code == 200

    # Unknown filters fall back safely instead of erroring.
    assert admin_client.get("/admin/media?type=bogus&category=bogus").status_code == 200


def test_stored_file_names_are_random_and_traversal_safe(admin_client, app, make_group):
    group = make_group()
    tricky = photo_file("../../etc/passwd.jpg")
    response = upload(admin_client, group, [tricky])
    assert response.status_code == 200
    media = db.session.get(Media, response.get_json()["uploaded"][0]["id"])
    # Only the display name is sanitised; the on-disk name is a random token.
    assert media.filename.endswith(".jpg")
    assert "passwd" not in media.filename and ".." not in media.filename
    assert media.original_filename in {"passwd.jpg", "../../etc/passwd.jpg"} or "passwd.jpg" in media.original_filename
    root = Path(app.config["STORAGE_ROOT"])
    assert (root / "photos" / media.filename).is_file()
    assert not (root / "photos" / ".." / "passwd.jpg").exists()
