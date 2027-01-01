"""Animated photo reel, duplicate detection/removal and duplicate-free imports."""

from __future__ import annotations

import io
import re
from pathlib import Path

from PIL import Image
from werkzeug.datastructures import FileStorage

from yearbook.extensions import db
from yearbook.models import Media
from yearbook.services.dedupe import find_duplicates
from yearbook.services.importer import import_folder
from yearbook.services.uploads import create_media_from_upload

from .conftest import make_image_bytes


def upload_photo(group, filename: str, data: bytes, **meta):
    meta.setdefault("captured_at", "2026-05-01")
    return create_media_from_upload(
        FileStorage(stream=io.BytesIO(data), filename=filename, content_type="image/jpeg"),
        group,
        **meta,
    )


def png_of(jpeg_bytes: bytes) -> bytes:
    """Losslessly re-save the decoded JPEG pixels as PNG (same picture, new format)."""
    with Image.open(io.BytesIO(jpeg_bytes)) as image:
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        return buffer.getvalue()


def reel_slides(html: str) -> list[str]:
    return re.findall(r'class="reel__slide[^"]*"(.*?)</a>', html, flags=re.S)


def reel_captions(html: str) -> list[str]:
    return re.findall(r'data-reel-slide.*?data-caption="([^"]*)"', html, flags=re.S)


# ---------------------------------------------------------------------------
# Reel on the landing page
# ---------------------------------------------------------------------------
def test_landing_has_no_reel_when_archive_is_empty(client):
    html = client.get("/").get_data(as_text=True)
    assert "data-reel" not in html
    assert 'id="reel"' not in html


def test_landing_reel_samples_evenly_across_the_year_and_skips_videos(
    client, group, make_photo, make_video
):
    for day in range(1, 16):
        make_photo(group, caption=f"Frame {day:02d}", captured_at=f"2026-03-{day:02d}")
    make_video(group, caption="A moving film", captured_at="2026-03-20")

    html = client.get("/").get_data(as_text=True)
    captions = reel_captions(html)
    assert len(captions) == 12
    assert len(reel_slides(html)) == 12
    assert html.count("data-reel-thumb") == 12
    assert captions[0] == "Frame 01"
    assert captions[-1] == "Frame 15"
    assert "A moving film" not in captions
    # Even sampling: the 15 frames are spread across the 12 slots in order.
    assert captions == sorted(captions)

    # The reel is wired with controls, a counter, a film strip and chapter links.
    assert 'data-reel-toggle' in html and 'data-reel-prev' in html and 'data-reel-next' in html
    assert 'data-reel-progress' in html and 'data-reel-strip' in html
    assert 'data-reel-current>01<' in html
    assert f'href="/g/{group.slug}/memories"' in html
    assert f'data-open-label="Open {group.name}"' in html
    assert 'src="/static/js/reel.js"' in html
    # Accessible carousel semantics: the first slide is exposed, the rest hidden.
    slides = re.findall(r'<a class="reel__slide[^>]*>', html, flags=re.S)
    assert 'aria-hidden="false" tabindex="0"' in slides[0]
    assert all('aria-hidden="true" tabindex="-1"' in tag for tag in slides[1:])


def test_group_intro_reel_only_contains_that_groups_photographs(client, make_group, make_photo):
    friends = make_group("Friends")
    others = make_group("Others")
    make_photo(friends, caption="Friends one", captured_at="2026-02-01")
    make_photo(friends, caption="Friends two", captured_at="2026-04-01")
    make_photo(others, caption="Somebody else", captured_at="2026-03-01")

    html = client.get(f"/g/{friends.slug}").get_data(as_text=True)
    assert html.count("data-reel-slide") == 2
    assert reel_captions(html) == ["Friends one", "Friends two"]  # oldest first
    assert "Somebody else" not in html
    assert 'id="chapter-reel"' in html
    assert 'class="strip"' not in html  # the old static strip is gone


def test_group_intro_without_photographs_has_no_reel(client, make_group):
    empty = make_group("Empty Chapter")
    html = client.get(f"/g/{empty.slug}").get_data(as_text=True)
    assert "data-reel" not in html


def test_reel_respects_locked_mode_until_the_group_is_unlocked(
    client, group, make_photo, locked_mode
):
    make_photo(group, caption="Locked frame", captured_at="2026-06-01")

    before = client.get("/").get_data(as_text=True)
    assert "data-reel" not in before
    assert "Locked frame" not in before

    response = client.post(f"/g/{group.slug}/unlock", data={"password": "groupkey"})
    assert response.status_code == 302

    after = client.get("/").get_data(as_text=True)
    assert after.count("data-reel-slide") == 1
    assert reel_captions(after) == ["Locked frame"]
    # A single-photograph reel renders without a film strip.
    assert "data-reel-thumb" not in after


def test_reel_excludes_hidden_groups(client, make_group, make_photo):
    hidden = make_group("Hidden", is_active=False)
    make_photo(hidden, caption="Behind the curtain", captured_at="2026-01-10")
    visible = make_group("Visible")
    make_photo(visible, caption="Out in the open", captured_at="2026-01-11")

    html = client.get("/").get_data(as_text=True)
    assert reel_captions(html) == ["Out in the open"]
    assert "Behind the curtain" not in html


# ---------------------------------------------------------------------------
# Duplicate detection & removal
# ---------------------------------------------------------------------------
def test_find_duplicates_flags_exact_and_reencoded_photos(app, make_group):
    group = make_group()
    jpeg_bytes = make_image_bytes(640, 480, (40, 70, 110), label="one")
    original = upload_photo(group, "IMG_0001.jpg", jpeg_bytes, caption="Original")
    exact = upload_photo(group, "renamed copy.jpg", jpeg_bytes, caption="Exact copy")
    png_copy = upload_photo(group, "same-frame.png", png_of(jpeg_bytes), caption="PNG copy")
    distinct = upload_photo(
        group, "IMG_0002.jpg", make_image_bytes(800, 600, (200, 190, 180), label="two"), caption="Different"
    )

    duplicates = find_duplicates(group)
    found = sorted((d["duplicate"].id, d["keep"].id, d["reason"]) for d in duplicates)
    assert found == sorted(
        [
            (exact.id, original.id, "identical file"),
            (png_copy.id, original.id, "visually identical"),
        ]
    )
    assert distinct.id not in {d["duplicate"].id for d in duplicates}


def test_dedupe_cli_reports_then_removes_duplicates_and_their_files(app, make_group):
    group = make_group()
    jpeg_bytes = make_image_bytes(640, 480, (40, 70, 110), label="one")
    original = upload_photo(group, "IMG_0001.jpg", jpeg_bytes, caption="Original")
    exact = upload_photo(group, "renamed copy.jpg", jpeg_bytes, caption="Exact copy")
    png_copy = upload_photo(group, "same-frame.png", png_of(jpeg_bytes), caption="PNG copy")
    distinct = upload_photo(
        group, "IMG_0002.jpg", make_image_bytes(800, 600, (200, 190, 180), label="two"), caption="Different"
    )

    runner = app.test_cli_runner()
    report = runner.invoke(args=["dedupe-media"])
    assert report.exit_code == 0, report.output
    assert "2 duplicates" in report.output
    assert "renamed copy.jpg" in report.output and "same-frame.png" in report.output
    assert "IMG_0001.jpg" in report.output
    assert "Run again with --apply" in report.output
    # Dry run: nothing has been changed.
    assert db.session.query(Media).count() == 4

    applied = runner.invoke(args=["dedupe-media", "--apply"])
    assert applied.exit_code == 0, applied.output
    assert "Removed 2 duplicates" in applied.output

    db.session.expire_all()
    remaining = db.session.scalars(db.select(Media).order_by(Media.id)).all()
    assert [row.id for row in remaining] == [original.id, distinct.id]

    root = Path(app.config["STORAGE_ROOT"])
    for gone in (exact, png_copy):
        assert not (root / "photos" / gone.filename).exists()
        assert not (root / "thumbnails" / gone.thumbnail_filename).exists()
        assert not (root / "thumbnails" / gone.display_filename).exists()
    for kept in (original, distinct):
        assert (root / "photos" / kept.filename).is_file()
        assert (root / "thumbnails" / kept.thumbnail_filename).is_file()
        assert (root / "thumbnails" / kept.display_filename).is_file()

    # Idempotent: a second scan finds nothing.
    again = runner.invoke(args=["dedupe-media", "--apply"])
    assert again.exit_code == 0 and "No duplicate photographs found." in again.output

    # --group limits the scan; unknown slugs fail clearly.
    scoped = runner.invoke(args=["dedupe-media", "--group", group.slug])
    assert scoped.exit_code == 0 and "No duplicate photographs found." in scoped.output
    missing = runner.invoke(args=["dedupe-media", "--group", "not-a-group"])
    assert missing.exit_code != 0 and "not-a-group" in missing.output


def test_duplicates_are_only_removed_within_one_group(app, make_group):
    first = make_group("First Crew")
    second = make_group("Second Crew")
    data = make_image_bytes(320, 240, (10, 20, 30))
    keep_first = upload_photo(first, "a.jpg", data)
    keep_second = upload_photo(second, "b.jpg", data)

    assert find_duplicates(first) == []
    assert find_duplicates(second) == []

    runner = app.test_cli_runner()
    result = runner.invoke(args=["dedupe-media", "--apply"])
    assert result.exit_code == 0, result.output
    assert "No duplicate photographs found." in result.output
    assert db.session.get(Media, keep_first.id) is not None
    assert db.session.get(Media, keep_second.id) is not None


def test_cli_keeps_the_oldest_copy_even_when_duplicate_comes_first_alphabetically(app, make_group):
    group = make_group()
    jpeg_bytes = make_image_bytes(500, 400, (90, 60, 30), label="oldest")
    oldest = upload_photo(group, "zzz-first-upload.jpg", jpeg_bytes)
    newer = upload_photo(group, "aaa-second-upload.jpg", jpeg_bytes)
    find_duplicates(group)
    runner = app.test_cli_runner()
    result = runner.invoke(args=["dedupe-media", "--apply"])
    assert result.exit_code == 0, result.output
    db.session.expire_all()
    ids = [row.id for row in db.session.scalars(db.select(Media)).all()]
    assert ids == [oldest.id]
    assert db.session.get(Media, newer.id) is None


def test_running_dedupe_through_the_service_deletes_record_and_files(app, make_group):
    from yearbook.services.dedupe import dedupe_group

    group = make_group()
    data = make_image_bytes(400, 300, (5, 70, 140), label="dup")
    keeper = upload_photo(group, "one.jpg", data)
    duplicate = upload_photo(group, "two.jpg", data)
    removed = dedupe_group(group, apply=True)
    assert [entry["duplicate"].id for entry in removed] == [duplicate.id]
    db.session.expire_all()
    assert db.session.get(Media, keeper.id) is not None
    assert db.session.get(Media, duplicate.id) is None


# ---------------------------------------------------------------------------
# Folder importer never adds duplicates
# ---------------------------------------------------------------------------
def test_import_folder_skips_same_photo_under_new_names_and_formats(app, tmp_path):
    folder = tmp_path / "memories"
    folder.mkdir()
    jpeg_bytes = make_image_bytes(640, 480, (50, 60, 70), label="dup source")
    (folder / "IMG_100.jpg").write_bytes(jpeg_bytes)
    (folder / "renamed-copy.jpg").write_bytes(jpeg_bytes)
    (folder / "same-frame.png").write_bytes(png_of(jpeg_bytes))
    (folder / "IMG_101.jpg").write_bytes(make_image_bytes(800, 600, (180, 90, 40), label="other"))

    result = import_folder(folder, "Crew")
    assert len(result["imported"]) == 2
    skipped = dict(result["skipped"])
    assert skipped["renamed-copy.jpg"] == "Duplicate of a memory already in this group"
    assert skipped["same-frame.png"] == "Duplicate of a memory already in this group"
    assert result["total_supported"] == 4
    assert result["failed"] == []

    # Existing rows in the group are protected too: a re-run with new names
    # for an already-imported picture is skipped, not imported again.
    second = tmp_path / "second"
    second.mkdir()
    (second / "fresh-name.jpg").write_bytes(make_image_bytes(800, 600, (180, 90, 40), label="other"))
    again = import_folder(second, "Crew")
    assert again["imported"] == []
    assert again["skipped"][0][1] == "Duplicate of a memory already in this group"
    assert db.session.query(Media).count() == 2
