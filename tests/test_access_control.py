"""Access control: open vs locked mode, per-group sessions, protected media, Range."""

from __future__ import annotations

import time
from pathlib import Path

from yearbook.extensions import db
from yearbook.models import Setting
from yearbook.services.access import grant_group_access
from yearbook.services.media import paginate_media


# ---------------------------------------------------------------------------
# Open mode (interim default)
# ---------------------------------------------------------------------------
def test_open_mode_serves_everything_without_passwords(client, make_group, make_photo, make_video, locked_mode):
    group = make_group("The Terrace Lot", password="terracekey")
    photo = make_photo(group)
    video = make_video(group)
    Setting.set("access_mode", "open")
    db.session.commit()

    assert client.get(f"/g/{group.slug}").status_code == 200
    assert client.get(f"/g/{group.slug}/memories").status_code == 200
    assert client.get(f"/api/groups/{group.slug}/memories").status_code == 200
    assert client.get(f"/media/{photo.id}/thumb").status_code == 200
    assert client.get(f"/media/{video.id}/stream").status_code == 200
    intro = client.get(f"/g/{group.slug}").get_data(as_text=True)
    assert "/unlock" not in intro
    assert client.get(f"/g/{group.slug}/unlock").status_code == 302


# ---------------------------------------------------------------------------
# Locked mode
# ---------------------------------------------------------------------------
def test_locked_mode_redirects_to_unlock_and_unlock_sets_group_only(admin_client, make_group, make_photo, locked_mode):
    group = make_group("The Terrace Lot", password="terracekey")
    other = make_group("Hostel 204", password="hostelkey")
    photo = make_photo(group)
    photo_other = make_photo(other)

    visitor = admin_client.application.test_client()  # fresh, not signed in

    gate = visitor.get(f"/g/{group.slug}")
    assert gate.status_code == 302
    assert f"/g/{group.slug}/unlock" in gate.headers["Location"]
    assert visitor.get(f"/g/{group.slug}/memories").status_code == 302
    assert visitor.get(f"/api/groups/{group.slug}/memories").status_code == 403
    assert visitor.get(f"/media/{photo.id}/thumb").status_code == 403
    assert visitor.get(f"/media/{photo.id}/original").status_code == 403
    assert visitor.get(f"/media/group/{group.id}/cover").status_code == 403

    # Wrong password keeps the gate up.
    wrong = visitor.post(f"/g/{group.slug}/unlock", data={"password": "nope"})
    assert wrong.status_code == 200
    assert "doesn’t open this chapter" in wrong.get_data(as_text=True)
    assert visitor.get(f"/g/{group.slug}").status_code == 302

    # Correct password unlocks this group and lands on the safe next page.
    ok = visitor.post(
        f"/g/{group.slug}/unlock",
        data={"password": "terracekey", "next": f"/g/{group.slug}/memories"},
    )
    assert ok.status_code == 302
    assert ok.headers["Location"].endswith(f"/g/{group.slug}/memories")
    assert visitor.get(f"/g/{group.slug}/memories").status_code == 200
    assert visitor.get(f"/media/{photo.id}/thumb").status_code == 200
    assert visitor.get(f"/api/groups/{group.slug}/memories").status_code == 200

    # The unlock is scoped to that single group (no cross-group access).
    assert visitor.get(f"/g/{other.slug}").status_code == 302
    assert visitor.get(f"/media/{photo_other.id}/thumb").status_code == 403
    assert visitor.get(f"/api/groups/{other.slug}/memories").status_code == 403


def test_unlock_next_cannot_redirect_to_another_group_or_external_site(visitor_client, group, locked_mode):
    client = visitor_client
    response = client.post(
        f"/g/{group.slug}/unlock",
        data={"password": "groupkey", "next": "https://evil.example/phish"},
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"/g/{group.slug}")

    response = client.post(
        f"/g/{group.slug}/unlock",
        data={"password": "groupkey", "next": "/g/other-group/memories"},
    )
    assert response.headers["Location"].endswith(f"/g/{group.slug}")


def test_group_without_password_stays_open_in_locked_mode(visitor_client, make_group, locked_mode):
    group = make_group("Sunday Riders")  # no password
    client = visitor_client
    assert client.get(f"/g/{group.slug}").status_code == 200
    assert client.get(f"/g/{group.slug}/memories").status_code == 200
    assert client.get(f"/api/groups/{group.slug}/memories").status_code == 200


def test_unlock_get_redirects_when_already_unlocked_or_no_password(visitor_client, group, locked_mode):
    client = visitor_client
    assert client.get(f"/g/{group.slug}/unlock").status_code == 200

    response = client.post(f"/g/{group.slug}/unlock", data={"password": "groupkey"})
    assert response.status_code == 302
    # Once unlocked, visiting the gate again just forwards.
    again = client.get(f"/g/{group.slug}/unlock")
    assert again.status_code == 302
    assert again.headers["Location"].endswith(f"/g/{group.slug}")


def test_group_unlock_expires(visitor_client, app, group, locked_mode):
    client = visitor_client
    client.post(f"/g/{group.slug}/unlock", data={"password": "groupkey"})
    assert client.get(f"/g/{group.slug}").status_code == 200

    with client.session_transaction() as sess:
        access = sess["group_access"]
        access[str(group.id)] = time.time() - 1
        sess["group_access"] = access
    assert client.get(f"/g/{group.slug}").status_code == 302


def test_admin_bypasses_group_passwords_in_locked_mode(admin_client, group, make_photo, locked_mode):
    photo = make_photo(group)
    assert admin_client.get(f"/g/{group.slug}").status_code == 200
    assert admin_client.get(f"/media/{photo.id}/original").status_code == 200
    assert admin_client.get(f"/api/groups/{group.slug}/memories").status_code == 200


def test_landing_hides_covers_of_locked_groups(visitor_client, group, locked_mode):
    client = visitor_client
    html = client.get("/").get_data(as_text=True)
    assert group.name in html
    assert f"/media/group/{group.id}/cover" not in html


# ---------------------------------------------------------------------------
# Media variant rules & caching
# ---------------------------------------------------------------------------
def test_photo_variants_and_cache_headers(client, group, make_photo):
    photo = make_photo(group)
    thumb = client.get(f"/media/{photo.id}/thumb")
    assert thumb.status_code == 200 and thumb.mimetype == "image/webp"
    assert thumb.headers["Cache-Control"] == "private, max-age=600"
    assert thumb.headers["X-Content-Type-Options"] == "nosniff"

    display = client.get(f"/media/{photo.id}/display")
    assert display.status_code == 200 and display.mimetype == "image/webp"
    assert display.headers["Cache-Control"] == "private, no-store"

    original = client.get(f"/media/{photo.id}/original")
    assert original.status_code == 200 and original.mimetype == "image/jpeg"
    assert original.headers["Cache-Control"] == "private, no-store"

    # Photo routes never expose video variants or unknown variants.
    assert client.get(f"/media/{photo.id}/stream").status_code == 404
    assert client.get(f"/media/{photo.id}/poster").status_code == 404
    assert client.get(f"/media/{photo.id}/secret").status_code == 404
    assert client.get("/media/99999/thumb").status_code == 404


def test_video_variants_and_cache_headers(client, group, make_video):
    video = make_video(group)
    poster = client.get(f"/media/{video.id}/poster")
    assert poster.status_code == 200 and poster.mimetype == "image/jpeg"
    assert poster.headers["Cache-Control"] == "private, max-age=600"
    assert client.get(f"/media/{video.id}/thumb").status_code == 200

    stream = client.get(f"/media/{video.id}/stream")
    assert stream.status_code == 200 and stream.mimetype == "video/mp4"
    assert stream.headers["Cache-Control"] == "private, no-store"
    assert stream.headers["Accept-Ranges"] == "bytes"

    original = client.get(f"/media/{video.id}/original")
    assert original.status_code == 200 and original.mimetype == "video/mp4"
    assert original.headers["Cache-Control"] == "private, no-store"

    assert client.get(f"/media/{video.id}/display").status_code == 404


def test_video_stream_supports_range_requests(client, group, make_video, video_bytes):
    video = make_video(group)
    url = f"/media/{video.id}/stream"

    first = client.get(url, headers={"Range": "bytes=0-99"})
    assert first.status_code == 206
    assert first.headers["Content-Range"] == f"bytes 0-99/{len(video_bytes)}"
    assert first.headers["Content-Length"] == "100"
    assert first.headers["Accept-Ranges"] == "bytes"
    assert first.data == video_bytes[:100]

    middle = client.get(url, headers={"Range": "bytes=100-299"})
    assert middle.status_code == 206
    assert middle.data == video_bytes[100:300]

    tail = client.get(url, headers={"Range": "bytes=-50"})
    assert tail.status_code == 206
    assert tail.data == video_bytes[-50:]

    open_ended = client.get(url, headers={"Range": "bytes=1000-"})
    assert open_ended.status_code == 206
    assert open_ended.data == video_bytes[1000:]

    unsatisfiable = client.get(url, headers={"Range": f"bytes={len(video_bytes) + 10}-"})
    assert unsatisfiable.status_code == 416


def test_inactive_group_media_is_hidden_from_public_but_visible_to_admin(admin_client, make_group, make_photo):
    group = make_group("Winter Crew", is_active=False)
    photo = make_photo(group)
    visitor = admin_client.application.test_client()

    assert visitor.get(f"/media/{photo.id}/thumb").status_code == 404
    assert visitor.get(f"/media/{photo.id}/original").status_code == 404
    assert visitor.get(f"/media/group/{group.id}/cover").status_code == 404
    assert admin_client.get(f"/media/{photo.id}/thumb").status_code == 200


def test_cover_route_returns_404_when_group_has_no_cover(client, group):
    assert client.get(f"/media/group/{group.id}/cover").status_code == 404
    assert client.get("/media/group/99999/cover").status_code == 404


def test_path_traversal_via_media_routes_is_impossible(client, group, make_photo):
    photo = make_photo(group)
    for path in (
        f"/media/{photo.id}/../../config.py",
        f"/media/{photo.id}/..%2f..%2fconfig.py",
        f"/media/{photo.id}/thumb/../../../etc/passwd",
        "/media/group/1/cover/../../config.py",
    ):
        response = client.get(path)
        assert response.status_code in {400, 404}, path
        assert b"SECRET_KEY" not in response.data


def test_static_storage_is_not_publicly_routable(client, app, group, make_photo):
    photo = make_photo(group)
    root = Path(app.config["STORAGE_ROOT"])
    relative = (root / "photos" / photo.filename).relative_to(Path(app.root_path) / "static") if False else None
    # Only /media/<id>/<variant> serves bytes; storage paths are never under /static.
    assert client.get(f"/static/../storage/photos/{photo.filename}").status_code == 404
    assert client.get(f"/static/photos/{photo.filename}").status_code == 404
    assert relative is None
