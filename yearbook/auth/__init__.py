"""Administrator sign-in and sign-out (no registration, one account)."""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ..extensions import db, limiter
from ..models import Admin
from ..services.access import is_admin, login_admin
from ..utils import is_safe_redirect

bp = Blueprint("auth", __name__)


@bp.route("/admin/login", methods=["GET", "POST"], endpoint="login")
@limiter.limit(lambda: current_app.config["ADMIN_LOGIN_LIMIT"], methods=["POST"])
def login():
    next_url = request.values.get("next") or ""
    if not is_safe_redirect(next_url):
        next_url = ""

    if request.method == "GET" and is_admin():
        return redirect(next_url or url_for("admin.dashboard"))

    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        admin = db.session.get(Admin, 1)
        if admin is not None and admin.check_password(password):
            login_admin(admin)
            flash("Welcome back. The studio is open.", "success")
            destination = next_url or url_for("admin.dashboard")
            if not is_safe_redirect(destination):
                destination = url_for("admin.dashboard")
            return redirect(destination)
        error = "That password doesn’t match the keeper’s key. Try again."

    return render_template("admin/login.html", next_url=next_url, error=error)


@bp.route("/admin/logout", methods=["POST"], endpoint="logout")
def logout():
    session.clear()
    flash("You have been signed out of the studio.", "success")
    return redirect(url_for("auth.login"))
