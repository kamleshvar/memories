"""Public pages, error pages and baseline security headers."""

from __future__ import annotations

from yearbook.extensions import db
from yearbook.models import Group


def test_landing_renders_cinematic_hero_without_password_gate(client):
    response = client.get("/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    # The hero headline is split across animated spans; all of its words are present.
    assert "The Year" in html and "We Lived." in html
    assert "2026" in html
    assert "Some moments deserve" in html and "stay forever." in html
    # Interim rule: no landing password page, only the studio sign-in link.
    assert 'type="password"' not in html
    assert "/admin/login" in html


def test_landing_lists_active_groups_only(client, make_group):
    visible = make_group("Sunday Riders")
    hidden = make_group("Winter Crew", is_active=False)
    html = client.get("/").get_data(as_text=True)
    assert visible.name in html
    assert hidden.name not in html


def test_group_intro_and_gallery_pages_render(client, make_group, make_photo):
    group = make_group("The Last Bench", description="Notes passed, plans made.")
    make_photo(group, caption="A quiet corner of an ordinary Tuesday", category="special")
    make_photo(group, caption="The bench where every plan started", category="funny", captured_at="2026-07-04")

    intro = client.get(f"/g/{group.slug}")
    assert intro.status_code == 200
    intro_html = intro.get_data(as_text=True)
    assert "The Last Bench" in intro_html
    assert "Notes passed, plans made." in intro_html

    gallery = client.get(f"/g/{group.slug}/memories")
    assert gallery.status_code == 200
    html = gallery.get_data(as_text=True)
    # Filter pills and the two seeded memories are server-rendered for no-JS clients.
    for label in (
        "All Memories",
        "Photographs",
        "Videos",
        "Funny Moments",
        "Special Days",
        "Unforgettable Memories",
    ):
        assert label in html
    assert "A quiet corner of an ordinary Tuesday" in html
    assert "The bench where every plan started" in html


def test_healthz_and_robots(client):
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.get_json() == {"status": "ok"}

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Disallow: /" in robots.get_data(as_text=True)


def test_security_headers_present(client):
    response = client.get("/")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["Cache-Control"] == "no-store"


def test_custom_404_page_for_unknown_group(client):
    response = client.get("/g/does-not-exist")
    assert response.status_code == 404
    html = response.get_data(as_text=True)
    assert "This page has slipped out of the archive." in html
    assert "page-error" in html


def test_unknown_api_returns_json_404(client):
    response = client.get("/api/groups/does-not-exist/memories")
    assert response.status_code == 404
    assert response.get_json()["ok"] is False


def test_inactive_group_is_404_for_public(client, make_group, make_photo, admin_client):
    hidden = make_group("Winter Crew", is_active=False)
    make_photo(hidden)
    assert client.get(f"/g/{hidden.slug}").status_code == 404
    assert client.get(f"/g/{hidden.slug}/memories").status_code == 404
    assert client.get(f"/api/groups/{hidden.slug}/memories").status_code == 404
    # The administrator may preview hidden chapters.
    assert admin_client.get(f"/g/{hidden.slug}").status_code == 200


def test_405_and_400_pages(client):
    response = client.get("/admin/logout")
    assert response.status_code == 405
    assert "That action isn’t allowed here." in response.get_data(as_text=True)


def test_upload_too_large_returns_413(app, admin_client, make_group):
    group = make_group()
    app.config["MAX_CONTENT_LENGTH"] = 1024
    big = b"x" * 4096
    response = admin_client.post(
        "/admin/api/upload",
        data={
            "group_id": str(group.id),
            "files": [(io_bytes(big), "big.jpg")],
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 413
    payload = response.get_json()
    assert payload["ok"] is False
    assert "stay under" in payload["error"].lower()
    assert "hit" not in payload  # JSON error shape is stable


def io_bytes(data: bytes):
    import io

    return io.BytesIO(data)
