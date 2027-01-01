"""Administrator authentication, session expiry, CSRF and rate limiting."""

from __future__ import annotations

import re
import time

import pytest

from yearbook.extensions import db
from yearbook.models import Admin, Group
from yearbook.services.access import grant_group_access

from .conftest import ADMIN_PASSWORD, build_app


def test_all_studio_routes_require_login(client):
    for path in ("/admin/", "/admin/groups", "/admin/media", "/admin/upload", "/admin/settings"):
        response = client.get(path)
        assert response.status_code == 302, path
        assert "/admin/login" in response.headers["Location"], path


def test_admin_api_upload_requires_login_json_401(client):
    response = client.post("/admin/api/upload", data={})
    assert response.status_code == 401
    assert response.get_json()["ok"] is False


def test_login_rejects_wrong_password(client):
    response = client.post("/admin/login", data={"password": "wrong"})
    assert response.status_code == 200
    assert "doesn’t match" in response.get_data(as_text=True)
    assert client.get("/admin/").status_code == 302


def test_login_accepts_master_password_and_logout_clears_session(client):
    response = client.post("/admin/login", data={"password": ADMIN_PASSWORD})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/")

    cookie = response.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie

    dashboard = client.get("/admin/")
    assert dashboard.status_code == 200
    assert "Overview" in dashboard.get_data(as_text=True)

    logout = client.post("/admin/logout")
    assert logout.status_code == 302
    assert "/admin/login" in logout.headers["Location"]
    assert client.get("/admin/").status_code == 302
    assert client.post("/admin/logout").status_code == 302  # idempotent, still logged out


def test_login_does_not_allow_open_redirect(client):
    response = client.post(
        "/admin/login",
        data={"password": ADMIN_PASSWORD, "next": "//evil.example/steal"},
    )
    assert response.status_code == 302
    assert "evil.example" not in response.headers["Location"]
    assert response.headers["Location"].endswith("/admin/")

    response = client.post(
        "/admin/login",
        data={"password": ADMIN_PASSWORD, "next": "/admin/groups"},
    )
    assert response.headers["Location"].endswith("/admin/groups")


def test_login_replaces_existing_session(client, group, locked_mode):
    """Session fixation guard: signing in clears any earlier visitor session."""
    with client.session_transaction() as sess:
        sess["group_access"] = {str(group.id): time.time() + 3600}
        sess["planted"] = "attacker"
    assert client.get("/admin/login").status_code == 200
    response = client.post("/admin/login", data={"password": ADMIN_PASSWORD})
    assert response.status_code == 302
    with client.session_transaction() as sess:
        assert "planted" not in sess
        assert sess["admin_id"] == 1


def test_already_signed_in_login_get_redirects(admin_client):
    response = admin_client.get("/admin/login")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin/")


def test_admin_idle_timeout_expires_session(app, admin_client):
    with admin_client.session_transaction() as sess:
        sess["admin_last_seen"] = time.time() - app.config["ADMIN_IDLE_TIMEOUT"].total_seconds() - 5
    response = admin_client.get("/admin/")
    assert response.status_code == 302
    assert "/admin/login" in response.headers["Location"]
    with admin_client.session_transaction() as sess:
        assert "admin_id" not in sess


def test_admin_absolute_timeout_expires_session(app, admin_client):
    with admin_client.session_transaction() as sess:
        sess["admin_auth_at"] = time.time() - app.config["ADMIN_ABSOLUTE_TIMEOUT"].total_seconds() - 5
        sess["admin_last_seen"] = time.time()
    response = admin_client.get("/admin/")
    assert response.status_code == 302
    assert "/admin/login" in response.headers["Location"]


def test_session_syncs_password_change_from_environment(app, client):
    app.config["ADMIN_PASSWORD"] = "new-keeper-key-99"
    from yearbook import ensure_admin

    ensure_admin(app)
    assert Admin.query.get(1).check_password("new-keeper-key-99")
    assert client.post("/admin/login", data={"password": ADMIN_PASSWORD}).status_code == 200
    assert client.post("/admin/login", data={"password": "new-keeper-key-99"}).status_code == 302


def test_csrf_protects_login_and_upload(tmp_path, make_group):
    csrf_app = build_app(tmp_path / "csrf", WTF_CSRF_ENABLED=True)
    with csrf_app.app_context():
        db.create_all()
        from yearbook import ensure_admin

        ensure_admin(csrf_app)
        client = csrf_app.test_client()

        # POST without token is rejected with the custom 400 page.
        blocked = client.post("/admin/login", data={"password": ADMIN_PASSWORD})
        assert blocked.status_code == 400
        assert "security token" in blocked.get_data(as_text=True)

        token = re.search(r'name="csrf_token"\s+value="([^"]+)"', client.get("/admin/login").get_data(as_text=True)).group(1)
        ok = client.post("/admin/login", data={"password": ADMIN_PASSWORD, "csrf_token": token})
        assert ok.status_code == 302

        group = make_group()
        upload_page = client.get("/admin/upload").get_data(as_text=True)
        meta_token = re.search(r'<meta name="csrf-token" content="([^"]+)"', upload_page).group(1)
        assert meta_token

        from .conftest import photo_file

        # Missing header on the JSON upload endpoint.
        data = {"group_id": str(group.id), "files": [(photo_file().stream, "a.jpg")]}
        missing = client.post("/admin/api/upload", data=data, content_type="multipart/form-data")
        assert missing.status_code == 400
        assert missing.get_json()["ok"] is False

        # With the meta token echoed as X-CSRFToken the upload succeeds.
        data = {"group_id": str(group.id), "files": [(photo_file().stream, "a.jpg")]}
        allowed = client.post(
            "/admin/api/upload",
            data=data,
            content_type="multipart/form-data",
            headers={"X-CSRFToken": meta_token},
        )
        assert allowed.status_code == 200, allowed.get_data(as_text=True)
        assert allowed.get_json()["uploaded_count"] == 1
        db.session.remove()
        db.drop_all()


def test_login_rate_limit_returns_custom_429(tmp_path):
    limited_app = build_app(
        tmp_path / "limited",
        RATELIMIT_ENABLED=True,
        ADMIN_LOGIN_LIMIT="3 per minute",
    )
    with limited_app.app_context():
        db.create_all()
        client = limited_app.test_client()
        for _ in range(3):
            response = client.post("/admin/login", data={"password": "nope"})
            assert response.status_code == 200
        blocked = client.post("/admin/login", data={"password": "nope"})
        assert blocked.status_code == 429
        assert "Slow down for a moment." in blocked.get_data(as_text=True)
        # A correct password is also blocked while limited (brute-force guard).
        assert client.post("/admin/login", data={"password": ADMIN_PASSWORD}).status_code == 429
        # GET still shows the form.
        assert client.get("/admin/login").status_code == 200
        db.session.remove()
        db.drop_all()


def test_production_config_validation_refuses_defaults(tmp_path):
    from yearbook import create_app

    with pytest.raises(RuntimeError) as excinfo:
        create_app(
            {
                "APP_ENV": "production",
                "SECRET_KEY": "dev-only-change-me-please-0000000000000000",
                "ADMIN_PASSWORD": "2k26",
                "SESSION_COOKIE_SECURE": False,
                "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'p.db'}",
                "SYNC_ADMIN_ON_STARTUP": False,
            }
        )
    message = str(excinfo.value)
    assert "SECRET_KEY" in message
    assert "ADMIN_PASSWORD" in message
    assert "SESSION_COOKIE_SECURE" in message
