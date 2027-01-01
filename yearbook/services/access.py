"""Authentication, session and group-permission rules.

Two independent access levels live in the signed Flask session:

* ``admin_id`` / ``admin_auth_at`` / ``admin_last_seen`` — the single master
  administrator.  Subject to both an idle timeout and an absolute timeout.
* ``group_access`` — a mapping of group id to expiry timestamp.  Each group is
  unlocked independently, so a session unlocked for one group can never read
  another group's memories.

The archive-wide ``access_mode`` setting decides whether group passwords are
enforced.  It defaults to ``open`` for the interim preview (no password page);
switching it to ``locked`` in the studio enables per-group password gates.
"""

from __future__ import annotations

import time
from functools import wraps

from flask import (
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    request,
    session,
    url_for,
)
from sqlalchemy import select

from ..extensions import db
from ..models import ACCESS_LOCKED, ACCESS_MODES, ACCESS_OPEN, Group, Setting

ADMIN_KEYS = ("admin_id", "admin_auth_at", "admin_last_seen")
ADMIN_ID = 1


# ---------------------------------------------------------------------------
# Administrator
# ---------------------------------------------------------------------------
def is_admin() -> bool:
    """Return True for a live administrator session, expiring it if stale."""
    if session.get("admin_id") != ADMIN_ID:
        return False
    now = time.time()
    try:
        auth_at = float(session.get("admin_auth_at", 0))
        last_seen = float(session.get("admin_last_seen", 0))
    except (TypeError, ValueError):
        auth_at = last_seen = 0.0

    cfg = current_app.config
    absolute = cfg["ADMIN_ABSOLUTE_TIMEOUT"].total_seconds()
    idle = cfg["ADMIN_IDLE_TIMEOUT"].total_seconds()
    expired = (
        auth_at <= 0
        or now - auth_at > absolute
        or now - last_seen > idle
    )
    if expired:
        for key in ADMIN_KEYS:
            session.pop(key, None)
        flash("Your studio session expired. Please sign in again.", "warning")
        return False

    session["admin_last_seen"] = now
    return True


def login_admin(admin) -> None:
    """Establish a fresh administrator session (prevents fixation)."""
    session.clear()
    now = time.time()
    session.permanent = True
    session["admin_id"] = admin.id
    session["admin_auth_at"] = now
    session["admin_last_seen"] = now


def admin_required(view):
    """Protect studio views and JSON endpoints."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if is_admin():
            return view(*args, **kwargs)
        if request.path.startswith("/admin/api/"):
            return jsonify({"ok": False, "error": "Authentication required."}), 401
        next_url = None
        if request.method == "GET" and request.path not in {url_for("auth.login")}:
            next_url = request.full_path.rstrip("?")
        return redirect(url_for("auth.login", next=next_url) if next_url else url_for("auth.login"))

    return wrapped


# ---------------------------------------------------------------------------
# Archive-wide access mode
# ---------------------------------------------------------------------------
def access_mode() -> str:
    cached = getattr(g, "_twl_access_mode", None)
    if cached in ACCESS_MODES:
        return cached
    value = Setting.get("access_mode", ACCESS_OPEN)
    value = value if value in ACCESS_MODES else ACCESS_OPEN
    g._twl_access_mode = value
    return value


def set_access_mode(mode: str) -> None:
    if mode not in ACCESS_MODES:
        raise ValueError("Invalid access mode")
    Setting.set("access_mode", mode)
    db.session.commit()
    g._twl_access_mode = mode


def group_passwords_enforced() -> bool:
    return access_mode() == ACCESS_LOCKED


# ---------------------------------------------------------------------------
# Group access
# ---------------------------------------------------------------------------
def _active_group_access() -> dict:
    raw = session.get("group_access")
    if not isinstance(raw, dict):
        return {}
    now = time.time()
    cleaned = {}
    for key, expiry in raw.items():
        try:
            if float(expiry) > now:
                cleaned[str(key)] = float(expiry)
        except (TypeError, ValueError):
            continue
    return cleaned


def group_is_unlocked(group: Group) -> bool:
    """Whether the current visitor may read this group's gallery and media."""
    if not group_passwords_enforced():
        return True
    if not group.password_hash:
        return True
    if is_admin():
        return True
    access = _active_group_access()
    return str(group.id) in access


def grant_group_access(group: Group) -> None:
    """Unlock exactly one group in this session."""
    now = time.time()
    lifetime = current_app.config["GROUP_UNLOCK_LIFETIME"].total_seconds()
    access = _active_group_access()
    access[str(group.id)] = now + lifetime
    session["group_access"] = access
    session.modified = True


def revoke_group_access(group_id: int) -> None:
    access = _active_group_access()
    access.pop(str(group_id), None)
    session["group_access"] = access
    session.modified = True


def load_visible_group(slug: str) -> Group:
    """Fetch an active group by slug, or 404.

    Inactive groups are invisible to everyone except the signed-in
    administrator (who may preview them).
    """
    group = db.session.scalar(select(Group).where(Group.slug == slug))
    if group is None:
        abort(404)
    if not group.is_active and not is_admin():
        abort(404)
    return group
