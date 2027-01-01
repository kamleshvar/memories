"""Studio (administration) blueprint — master administrator only."""

from __future__ import annotations

import json
import logging
import math
from datetime import date

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import case, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from ..extensions import db
from ..models import (
    ACCESS_LOCKED,
    ACCESS_MODES,
    ACCESS_OPEN,
    CATEGORY_CHOICES,
    CATEGORY_LABELS,
    DEFAULT_CATEGORY,
    FILTERS,
    Group,
    Media,
    utcnow,
)
from ..services import groups as group_service
from ..services import storage
from ..services.access import (
    access_mode,
    group_passwords_enforced,
    is_admin,
    set_access_mode,
)
from ..services.media import serialize_media
from ..services.storage import UploadError
from ..services.uploads import create_media_from_upload, validate_metadata
from ..utils import (
    clean_text,
    parse_date,
    parse_positive_int,
    format_date_short,
)

logger = logging.getLogger(__name__)

bp = Blueprint("admin", __name__)

MEDIA_PER_PAGE = 18


# ---------------------------------------------------------------------------
# Route guard
# ---------------------------------------------------------------------------
@bp.before_request
def require_administrator():
    if not is_admin():
        if request.path.startswith("/admin/api/"):
            return jsonify({"ok": False, "error": "Authentication required."}), 401
        next_url = request.full_path.rstrip("?") if request.method == "GET" else None
        return redirect(
            url_for("auth.login", next=next_url) if next_url else url_for("auth.login")
        )
    return None


def _admin_cover_url(group: Group) -> str | None:
    if not group.cover_image:
        return None
    stamp_source = group.updated_at or group.created_at
    return url_for(
        "media.cover",
        group_id=group.id,
        v=int(stamp_source.timestamp()) if stamp_source else 0,
    )


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@bp.get("/")
def dashboard():
    group_total, active_total = db.session.execute(
        select(
            func.count(Group.id),
            func.coalesce(func.sum(case((Group.is_active.is_(True), 1), else_=0)), 0),
        )
    ).one()
    photo_total, video_total, bytes_total = db.session.execute(
        select(
            func.coalesce(func.sum(case((Media.media_type == "photo", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Media.media_type == "video", 1), else_=0)), 0),
            func.coalesce(func.sum(Media.file_size), 0),
        )
    ).one()

    recent = list(
        db.session.scalars(
            select(Media)
            .options(selectinload(Media.group))
            .order_by(Media.created_at.desc(), Media.id.desc())
            .limit(6)
        ).all()
    )
    recent_items = []
    for media in recent:
        item = serialize_media(media)
        item["group"] = media.group
        recent_items.append(item)

    stats = {
        "groups": int(group_total or 0),
        "active_groups": int(active_total or 0),
        "photos": int(photo_total or 0),
        "videos": int(video_total or 0),
        "media_total": int(photo_total or 0) + int(video_total or 0),
        "bytes_total": int(bytes_total or 0),
        "storage_used": storage.storage_usage_bytes(),
        "disk_free": storage.disk_free_bytes(),
    }
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        recent_items=recent_items,
    )


# ---------------------------------------------------------------------------
# Groups
# ---------------------------------------------------------------------------
@bp.get("/groups")
def groups():
    items = group_service.list_groups(include_inactive=True)
    stats = group_service.group_stats([g.id for g in items])
    rows = [
        {
            "group": g,
            "stats": stats.get(g.id, {"photos": 0, "videos": 0, "total": 0}),
            "cover_url": _admin_cover_url(g),
        }
        for g in items
    ]
    return render_template("admin/groups.html", rows=rows)


def _group_form_state(group: Group | None = None, form: dict | None = None) -> dict:
    if form is not None:
        return form
    return {
        "name": group.name if group else "",
        "description": group.description if group else "",
        "is_active": group.is_active if group else True,
        "remove_password": False,
    }


@bp.route("/groups/new", methods=["GET", "POST"])
def group_new():
    if request.method == "POST":
        form_data = {
            "name": request.form.get("name", ""),
            "description": request.form.get("description", ""),
            "is_active": "is_active" in request.form,
            "remove_password": False,
        }
        try:
            group = group_service.create_group(
                name=form_data["name"],
                description=form_data["description"],
                password=request.form.get("password") or None,
                is_active=form_data["is_active"],
                cover_file=request.files.get("cover"),
            )
        except (group_service.GroupValidationError, UploadError) as exc:
            db.session.rollback()
            flash(str(exc), "error")
            return render_template(
                "admin/group_form.html",
                group=None,
                form=form_data,
                cover_url=None,
            )
        flash(f"“{group.name}” was created.", "success")
        return redirect(url_for("admin.groups"))

    return render_template(
        "admin/group_form.html",
        group=None,
        form=_group_form_state(),
        cover_url=None,
    )


@bp.route("/groups/<int:group_id>/edit", methods=["GET", "POST"])
def group_edit(group_id: int):
    group = db.session.get(Group, group_id)
    if group is None:
        abort(404)

    if request.method == "POST":
        form_data = {
            "name": request.form.get("name", ""),
            "description": request.form.get("description", ""),
            "is_active": "is_active" in request.form,
            "remove_password": "remove_password" in request.form,
        }
        try:
            group = group_service.update_group(
                group,
                name=form_data["name"],
                description=form_data["description"],
                password=request.form.get("password") or None,
                remove_password=form_data["remove_password"],
                is_active=form_data["is_active"],
                cover_file=request.files.get("cover"),
            )
        except (group_service.GroupValidationError, UploadError) as exc:
            db.session.rollback()
            db.session.refresh(group)
            flash(str(exc), "error")
            return render_template(
                "admin/group_form.html",
                group=group,
                form=form_data,
                cover_url=_admin_cover_url(group),
            )
        flash(f"“{group.name}” was updated.", "success")
        return redirect(url_for("admin.groups"))

    return render_template(
        "admin/group_form.html",
        group=group,
        form=_group_form_state(group),
        cover_url=_admin_cover_url(group),
    )


@bp.post("/groups/<int:group_id>/toggle")
def group_toggle(group_id: int):
    group = db.session.get(Group, group_id)
    if group is None:
        abort(404)
    active = group_service.toggle_group(group)
    flash(
        f"“{group.name}” is now {'visible' if active else 'hidden'} on the public archive.",
        "success",
    )
    return redirect(url_for("admin.groups"))


@bp.post("/groups/<int:group_id>/delete")
def group_delete(group_id: int):
    group = db.session.get(Group, group_id)
    if group is None:
        abort(404)
    name = group.name
    try:
        removed = group_service.delete_group(group)
    except group_service.GroupValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.groups"))
    flash(f"“{name}” and its {removed} memories were deleted.", "success")
    return redirect(url_for("admin.groups"))


# ---------------------------------------------------------------------------
# Media library
# ---------------------------------------------------------------------------
def _media_filters():
    group_raw = request.args.get("group")
    group_id = parse_positive_int(group_raw, 0, minimum=0) if group_raw else None
    type_filter = request.args.get("type", "all")
    if type_filter not in {"all", "photo", "video"}:
        type_filter = "all"
    category_filter = request.args.get("category", "all")
    if category_filter not in {"all", *CATEGORY_CHOICES}:
        category_filter = "all"
    return group_id or None, type_filter, category_filter


@bp.get("/media")
def media_library():
    group_id, type_filter, category_filter = _media_filters()
    page = parse_positive_int(request.args.get("page"), 1)

    conditions = []
    if group_id:
        conditions.append(Media.group_id == group_id)
    if type_filter != "all":
        conditions.append(Media.media_type == type_filter)
    if category_filter != "all":
        conditions.append(Media.category == category_filter)

    total = int(db.session.scalar(select(func.count(Media.id)).where(*conditions)) or 0)
    pages = math.ceil(total / MEDIA_PER_PAGE) if total else 0
    if pages and page > pages:
        page = pages
    rows = list(
        db.session.scalars(
            select(Media)
            .options(selectinload(Media.group))
            .where(*conditions)
            .order_by(Media.created_at.desc(), Media.id.desc())
            .limit(MEDIA_PER_PAGE)
            .offset((page - 1) * MEDIA_PER_PAGE)
        ).all()
    )
    items = []
    for media in rows:
        item = serialize_media(media)
        item["media"] = media
        item["group"] = media.group
        items.append(item)

    all_groups = group_service.list_groups(include_inactive=True)
    selected_group = db.session.get(Group, group_id) if group_id else None
    return render_template(
        "admin/media.html",
        items=items,
        groups=all_groups,
        selected_group=selected_group,
        type_filter=type_filter,
        category_filter=category_filter,
        category_labels=CATEGORY_LABELS,
        pagination={
            "page": page,
            "pages": pages,
            "total": total,
            "has_prev": page > 1,
            "has_next": page < pages,
            "prev_page": page - 1,
            "next_page": page + 1,
        },
    )


@bp.route("/media/<int:media_id>/edit", methods=["GET", "POST"])
def media_edit(media_id: int):
    media = db.session.get(Media, media_id)
    if media is None:
        abort(404)
    groups = group_service.list_groups(include_inactive=True)
    error = None
    form = {
        "caption": media.caption or "",
        "category": media.category,
        "captured_at": media.captured_at.isoformat() if media.captured_at else date.today().isoformat(),
        "group_id": media.group_id,
    }

    if request.method == "POST":
        form = {
            "caption": request.form.get("caption", ""),
            "category": request.form.get("category", DEFAULT_CATEGORY),
            "captured_at": request.form.get("captured_at", ""),
            "group_id": request.form.get("group_id", type=int),
        }
        try:
            caption, category, captured_at = validate_metadata(
                form["caption"], form["category"], form["captured_at"]
            )
            target_group = db.session.get(Group, form["group_id"]) if form["group_id"] else None
            if target_group is None:
                raise UploadError("Choose a group for this memory.")
            media.caption = caption
            media.category = category
            media.captured_at = captured_at
            media.group_id = target_group.id
            db.session.commit()
        except UploadError as exc:
            db.session.rollback()
            error = exc.message
            flash(error, "error")
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Could not update media %s", media_id)
            error = "The memory could not be updated. Please try again."
            flash(error, "error")
        else:
            flash("Memory details saved.", "success")
            return redirect(url_for("admin.media_library", group=media.group_id))

    preview = serialize_media(media)
    return render_template(
        "admin/media_edit.html",
        media=media,
        preview=preview,
        groups=groups,
        category_labels=CATEGORY_LABELS,
        form=form,
        error=error,
    )


@bp.post("/media/<int:media_id>/delete")
def media_delete(media_id: int):
    media = db.session.get(Media, media_id)
    if media is None:
        abort(404)
    group_id = media.group_id
    stored = {
        "filename": media.filename,
        "media_type": media.media_type,
        "thumbnail_filename": media.thumbnail_filename,
        "display_filename": media.display_filename,
    }
    try:
        db.session.delete(media)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Could not delete media %s", media_id)
        flash("The memory could not be deleted. Please try again.", "error")
        return redirect(url_for("admin.media_library", group=group_id))
    storage.delete_media_files(Media(**stored))
    flash("Memory deleted.", "success")
    return redirect(url_for("admin.media_library", group=group_id))


# ---------------------------------------------------------------------------
# Uploads
# ---------------------------------------------------------------------------
@bp.get("/upload")
def upload():
    groups = group_service.list_groups(include_inactive=True)
    selected_group = request.args.get("group", type=int) or 0
    return render_template(
        "admin/upload.html",
        groups=groups,
        selected_group=selected_group,
        selected_category=request.args.get("category", DEFAULT_CATEGORY),
        today=date.today().isoformat(),
        category_choices=CATEGORY_LABELS,
        limits={
            "photo_mb": current_app.config["MAX_PHOTO_SIZE"] // (1024 * 1024),
            "video_mb": current_app.config["MAX_VIDEO_SIZE"] // (1024 * 1024),
            "cover_mb": current_app.config["MAX_COVER_SIZE"] // (1024 * 1024),
            "max_files": current_app.config["MAX_FILES_PER_UPLOAD"],
            "total_mb": current_app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024),
        },
    )


@bp.post("/api/upload")
def upload_api():
    group_id = request.form.get("group_id", type=int)
    group = db.session.get(Group, group_id) if group_id else None
    if group is None:
        return jsonify({"ok": False, "error": "Choose a group for these memories."}), 400

    category = request.form.get("category", DEFAULT_CATEGORY)
    captured_at = request.form.get("captured_at") or date.today().isoformat()
    try:
        _, clean_category, clean_date = validate_metadata("", category, captured_at)
    except UploadError as exc:
        return jsonify({"ok": False, "error": exc.message, "code": exc.code}), 400

    files = [f for f in request.files.getlist("files") if f and f.filename]
    max_files = int(current_app.config["MAX_FILES_PER_UPLOAD"])
    if not files:
        return jsonify({"ok": False, "error": "Choose at least one photo or video to upload."}), 400
    if len(files) > max_files:
        return jsonify({"ok": False, "error": f"Upload at most {max_files} files at a time."}), 400

    try:
        raw_captions = json.loads(request.form.get("captions") or "[]")
        captions = raw_captions if isinstance(raw_captions, list) else []
    except (TypeError, ValueError):
        captions = []
    try:
        raw_ids = json.loads(request.form.get("client_ids") or "[]")
        client_ids = raw_ids if isinstance(raw_ids, list) else []
    except (TypeError, ValueError):
        client_ids = []
    default_caption = request.form.get("caption", "")

    uploaded = []
    errors = []
    for index, file_storage in enumerate(files):
        caption = captions[index] if index < len(captions) and isinstance(captions[index], str) else default_caption
        client_id = str(client_ids[index]) if index < len(client_ids) and client_ids[index] is not None else None
        try:
            media = create_media_from_upload(
                file_storage,
                group,
                caption=caption,
                category=clean_category,
                captured_at=clean_date,
            )
        except UploadError as exc:
            errors.append(
                {
                    "filename": file_storage.filename,
                    "error": exc.message,
                    "code": exc.code,
                    "client_id": client_id,
                }
            )
        except Exception:  # pragma: no cover - defensive catch-all per file
            db.session.rollback()
            logger.exception("Unexpected upload failure for %s", file_storage.filename)
            errors.append(
                {
                    "filename": file_storage.filename,
                    "error": "An unexpected error stopped this file. Please try again.",
                    "code": "unexpected",
                    "client_id": client_id,
                }
            )
        else:
            item = serialize_media(media)
            item["original_filename"] = media.original_filename
            item["client_id"] = client_id
            uploaded.append(item)

    payload = {
        "ok": bool(uploaded),
        "uploaded": uploaded,
        "errors": errors,
        "uploaded_count": len(uploaded),
        "error_count": len(errors),
        "group": {"id": group.id, "name": group.name},
    }
    status = 200 if uploaded else 422
    return jsonify(payload), status


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
@bp.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        mode = request.form.get("access_mode", "")
        if mode not in ACCESS_MODES:
            flash("Choose a valid access mode.", "error")
        else:
            set_access_mode(mode)
            if mode == ACCESS_LOCKED:
                flash(
                    "Group passwords are now enforced. Add passwords to any group that should be locked.",
                    "success",
                )
            else:
                flash("Open preview mode is on. Group passwords are saved but not required.", "success")
            return redirect(url_for("admin.settings"))

    locked_groups = int(
        db.session.scalar(select(func.count(Group.id)).where(Group.password_hash.is_not(None))) or 0
    )
    return render_template(
        "admin/settings.html",
        mode=access_mode(),
        locked_groups=locked_groups,
        enforced=group_passwords_enforced(),
    )
