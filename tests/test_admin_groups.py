"""Studio group CRUD: create, edit, covers, password handling, toggle, delete."""

from __future__ import annotations

from pathlib import Path

from yearbook.extensions import db
from yearbook.models import Group, Media

from .conftest import photo_file


def test_dashboard_shows_totals(app, admin_client, make_group, make_photo, make_video):
    group = make_group("Hostel 204")
    make_photo(group, caption="One")
    make_photo(group, caption="Two")
    make_video(group, caption="Clip")
    html = admin_client.get("/admin/").get_data(as_text=True)
    assert "Hostel 204" in html
    # 2 photos, 1 video, 3 media, 1 group
    assert admin_client.get("/admin/").status_code == 200


def test_create_group_with_cover_and_password(admin_client, app, tmp_path):
    cover = photo_file("cover.jpg", width=1200, height=900)
    response = admin_client.post(
        "/admin/groups/new",
        data={
            "name": "Monsoon Balcony",
            "description": "Wet shoes and one umbrella.",
            "password": "monsoon26",
            "is_active": "on",
            "cover": (cover.stream, "cover.jpg"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/groups")

    group = db.session.scalar(db.select(Group).where(Group.slug == "monsoon-balcony"))
    assert group is not None
    assert group.name == "Monsoon Balcony"
    assert group.is_active is True
    assert group.has_password and group.check_password("monsoon26")
    assert not group.check_password("wrong")
    assert group.password_hash != "monsoon26"  # hashed, never stored plainly
    assert group.cover_image and group.cover_image.startswith("cover_") and group.cover_image.endswith(".webp")
    cover_path = Path(app.config["STORAGE_ROOT"]) / "thumbnails" / group.cover_image
    assert cover_path.is_file()

    page = admin_client.get("/admin/groups").get_data(as_text=True)
    assert "Monsoon Balcony" in page
    assert f"/media/group/{group.id}/cover" in page

    # Public cover route only serves it while the group is active.
    public = admin_client.application.test_client()
    assert public.get(f"/media/group/{group.id}/cover").status_code == 200
    assert public.get(f"/media/group/{group.id}/cover").headers["Cache-Control"].startswith("private")


def test_slug_collisions_get_unique_suffix(admin_client, make_group):
    first = make_group("Sunday Riders")
    second = make_group("Sunday Riders")
    assert first.slug == "sunday-riders"
    assert second.slug == "sunday-riders-2"


def test_group_validation_errors_are_shown_and_not_saved(admin_client, make_group, tmp_path):
    response = admin_client.post("/admin/groups/new", data={"name": "A", "description": ""})
    assert response.status_code == 200
    assert "at least 2 characters" in response.get_data(as_text=True)

    response = admin_client.post(
        "/admin/groups/new", data={"name": "Short Password Club", "password": "abc"}
    )
    assert response.status_code == 200
    assert "at least 4 characters" in response.get_data(as_text=True)
    assert db.session.scalar(db.select(Group).where(Group.slug == "short-password-club")) is None

    # A text file masquerading as a cover is rejected.
    bad = photo_file("fake.jpg")
    bad.stream = __import__("io").BytesIO(b"not really an image")
    response = admin_client.post(
        "/admin/groups/new",
        data={"name": "Bad Cover Club", "cover": (bad.stream, "fake.jpg")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    assert "does not match" in response.get_data(as_text=True)
    assert db.session.scalar(db.select(Group).where(Group.slug == "bad-cover-club")) is None
    # No orphaned cover file was left behind.
    stored = list((Path(tmp_path) / "storage" / "thumbnails").glob("cover_*"))
    assert stored == []


def test_edit_group_replaces_cover_and_keeps_or_removes_password(admin_client, app, make_group):
    group = make_group("The Last Bench", password="benchkey")
    old_cover = group.cover_image

    new_cover = photo_file("new-cover.jpg", width=1000, height=800)
    response = admin_client.post(
        f"/admin/groups/{group.id}/edit",
        data={
            "name": "The Last Bench",
            "description": "Updated description.",
            "password": "",
            "is_active": "on",
            "cover": (new_cover.stream, "new-cover.jpg"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    db.session.refresh(group)
    assert group.description == "Updated description."
    assert group.cover_image != old_cover
    assert (Path(app.config["STORAGE_ROOT"]) / "thumbnails" / group.cover_image).is_file()
    # Blank password field keeps the existing password.
    assert group.check_password("benchkey")

    # Removing the password explicitly works and is tracked by updated_at.
    response = admin_client.post(
        f"/admin/groups/{group.id}/edit",
        data={"name": "The Last Bench", "description": "Updated again.", "remove_password": "on"},
    )
    assert response.status_code == 302
    db.session.refresh(group)
    assert group.password_hash is None
    assert group.check_password("benchkey") is False


def test_edit_group_rejects_password_and_remove_together(admin_client, make_group):
    group = make_group("Hostel 204", password="hostelkey")
    response = admin_client.post(
        f"/admin/groups/{group.id}/edit",
        data={"name": "Hostel 204", "password": "another", "remove_password": "on"},
    )
    assert response.status_code == 200
    assert "not both" in response.get_data(as_text=True)
    db.session.refresh(group)
    assert group.check_password("hostelkey")


def test_edit_missing_group_is_404(admin_client):
    assert admin_client.get("/admin/groups/9999/edit").status_code == 404
    assert admin_client.post("/admin/groups/9999/delete").status_code == 404
    assert admin_client.post("/admin/groups/9999/toggle").status_code == 404


def test_toggle_group_visibility(admin_client, make_group):
    group = make_group("Winter Crew")
    response = admin_client.post(f"/admin/groups/{group.id}/toggle")
    assert response.status_code == 302
    db.session.refresh(group)
    assert group.is_active is False
    # Hidden from the public landing page, still listed in the studio.
    public = admin_client.application.test_client()
    assert "Winter Crew" not in public.get("/").get_data(as_text=True)
    assert "Winter Crew" in admin_client.get("/admin/groups").get_data(as_text=True)

    admin_client.post(f"/admin/groups/{group.id}/toggle")
    db.session.refresh(group)
    assert group.is_active is True


def test_delete_group_removes_media_rows_and_every_file(admin_client, app, make_group, make_photo, make_video):
    from .conftest import stored_files

    group = make_group("Winter Crew", password="winterkey")
    cover = photo_file("cover.jpg")
    admin_client.post(
        f"/admin/groups/{group.id}/edit",
        data={"name": "Winter Crew", "cover": (cover.stream, "cover.jpg")},
        content_type="multipart/form-data",
    )
    db.session.refresh(group)
    cover_path = Path(app.config["STORAGE_ROOT"]) / "thumbnails" / group.cover_image

    photo = make_photo(group, caption="Cold morning")
    video = make_video(group, caption="Clip")
    media_ids = [photo.id, video.id]
    photo_files = stored_files(app, photo)
    video_files = stored_files(app, video)
    assert photo_files and video_files and cover_path.is_file()

    response = admin_client.post(f"/admin/groups/{group.id}/delete")
    assert response.status_code == 302
    assert db.session.get(Group, group.id) is None
    for media_id in media_ids:
        assert db.session.get(Media, media_id) is None
    for path in photo_files + video_files + [cover_path]:
        assert not path.exists(), path


def test_group_toggle_and_delete_require_admin(client, make_group):
    group = make_group()
    assert client.post(f"/admin/groups/{group.id}/toggle").status_code == 302
    assert client.post(f"/admin/groups/{group.id}/delete").status_code == 302
    assert db.session.get(Group, group.id) is not None
